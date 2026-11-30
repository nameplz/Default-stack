from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import time
from typing import Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


WINDOW_SECONDS = 24 * 60 * 60
WINDOW_NAMES = {300: "five_hour", 10080: "seven_day"}
SUBSCRIPTION_SIGNALS = {
    "claude": ("anthropic-claude", "claude-rejected-window"),
    "codex": ("openai-chatgpt", "codex-exec-usage-limit"),
}
NATURAL_LIMIT_SIGNALS = {}
LIMIT_ADAPTERS = {}
SNAPSHOT_STATES = {
    "available", "blocked", "usage-context-changed", "recheck-unavailable", "reset-conflict",
    "authentication-required", "billing-required", "credits-required",
}

CODEX_LIMIT = re.compile(r"^You(?:['’]ve| have) hit your usage limit(?:\.| for )", re.I)
CLAUDE_LIMIT = re.compile(r"^You(?:['’]ve| have) hit your (?:5-hour|weekly|7-day|usage) limit\b", re.I)
CURSOR_LIMIT = re.compile(r"^(?:ActionRequiredError: )?You(?:['’]re| are) out of usage\.?$", re.I)
AUTH = re.compile(r"^(?:invalid api key|authentication (?:failed|required)|unauthorized|not logged in)\b", re.I)
BILLING = re.compile(
    r"^(?:quota exceeded|insufficient[_ ]quota|billing (?:error|required)|"
    r"you hit your spend cap|your (?:api \w+|workspace) has reached its spend limit)\b", re.I,
)
CREDITS = re.compile(r"^(?:your workspace is out of credits|you(?:['’]re| are) out of extra usage)\b", re.I)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
LOCAL_HINT = re.compile(
    r"(?:(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) (\d{1,2})(?:st|nd|rd|th), (\d{4}) )?"
    r"(1[0-2]|[1-9]):([0-5][0-9]) (AM|PM)"
)


@dataclass(frozen=True)
class UsageIdentity:
    account_key: str
    provider: str
    model: str
    bucket: str
    version: str

    def __post_init__(self):
        if not re.fullmatch(r"[0-9a-f]{64}", self.account_key):
            raise ValueError("the usage account key must be an opaque digest")
        for value in (self.provider, self.model, self.bucket, self.version):
            if not re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", value):
                raise ValueError("the usage provider, model, bucket, and version must be stable identifiers")


@dataclass(frozen=True)
class UsageTurn:
    identity: UsageIdentity
    dispatch_id: int
    turn: int


@dataclass(frozen=True)
class UsageSnapshot:
    source: UsageTurn
    observed_at: int
    state: str
    windows: tuple = ()


@dataclass(frozen=True)
class LimitAdapter:
    identify: Callable
    snapshot: Optional[Callable] = None


@dataclass(frozen=True)
class NaturalLimitSignal:
    fixture: Path
    allow_absolute_only: bool = False


def action_required(message):
    for pattern, reason in ((AUTH, "authentication-required"), (BILLING, "billing-required"),
                            (CREDITS, "credits-required")):
        if pattern.match(message):
            return {"kind": "action-required", "action_reason": reason}
    return None


def local_hint_time(hint, observed_at, zone):
    match = LOCAL_HINT.fullmatch(hint)
    if not match:
        return None
    month, day, year, hour, minute, period = match.groups()
    try:
        tz = ZoneInfo(zone)
        observed = datetime.fromtimestamp(observed_at, tz)
        date = observed.date() if month is None else datetime(int(year), MONTHS.index(month) + 1, int(day)).date()
        local = datetime(date.year, date.month, date.day, int(hour) % 12 + 12 * (period == "PM"), int(minute))
        if month is None and local < observed.replace(tzinfo=None, second=0, microsecond=0):
            local += timedelta(days=1)
        candidates = set()
        for fold in (0, 1):
            instant = local.replace(tzinfo=tz, fold=fold).astimezone(timezone.utc)
            if instant.astimezone(tz).replace(tzinfo=None) == local:
                candidates.add(int(instant.timestamp()))
        return candidates.pop() if len(candidates) == 1 else None
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        return None


def codex_signal(events, report, zone):
    if report["terminal"] != "turn.failed" or report["code"] != 1:
        return None
    for event in events:
        if event.get("type") != "turn.failed":
            continue
        message = event.get("error", {}).get("message", "")
        if not CODEX_LIMIT.match(message):
            return action_required(message)
        result = {"kind": "usage-limit-candidate", "signal": "codex-exec-usage-limit"}
        hint = re.search(r"\btry again at ([^.]+)\.$", message, re.I)
        if hint and LOCAL_HINT.fullmatch(hint[1]):
            result["local_reset_hint"] = hint[1]
            if zone:
                observed_at = datetime.fromisoformat(report["observed_at"]).timestamp()
                result["advisory_reset_at"] = local_hint_time(hint[1], observed_at, zone)
        return result
    return None


def claude_windows(rejected):
    resets = {}
    for event in rejected:
        window = event["rateLimitType"]
        unified = event.get("unifiedWindows") or {}
        windows = {key: value["resetsAt"] if "resetsAt" in value else None
                   for key, value in unified.items() if key in WINDOW_NAMES.values() and value.get("status") == "rejected"}
        windows[window] = event.get("resetsAt")
        if window in unified:
            nested = unified[window]
            if (nested.get("status", "rejected") != "rejected"
                    or "resetsAt" in nested and nested["resetsAt"] != windows[window]):
                return (), "reset-conflict"
        for key, reset in windows.items():
            if reset is not None and type(reset) is not int:
                return (), "reset-conflict"
            if key in resets and resets[key] != reset:
                return (), "reset-conflict"
            resets[key] = reset
    return tuple(sorted(resets.items())), None


def claude_signal(events, report):
    rejected = []
    result = None
    for event in events:
        kind = event.get("type")
        if kind == "rate_limit_event":
            info = event["rate_limit_info"]
            if info["status"] == "rejected" and info.get("rateLimitType") in WINDOW_NAMES.values():
                if event.get("session_id", report["session"]) != report["session"]:
                    return None
                rejected.append(info)
        if kind == "result":
            if result is not None:
                return None
            result = event
    if (result is None or result.get("is_error") is not True
            or report["code"] not in (0, 1)
            or report["session"] and result.get("session_id") != report["session"]):
        return None
    message = result.get("result", "")
    code = result.get("api_error_status")
    if action := action_required(message):
        return action
    if code in (401, 403):
        return {"kind": "action-required", "action_reason": "authentication-required"}
    if code == 402:
        return {"kind": "action-required", "action_reason": "billing-required"}
    if code != 429:
        return None
    if not CLAUDE_LIMIT.match(message):
        return None
    if rejected and report["terminal"] == "worker-error" and report["session"] and result.get("terminal_reason") == "api_error":
        if any(info.get("isUsingOverage") is not False for info in rejected):
            return {"kind": "action-required", "action_reason": "billing-required"}
        windows, reason = claude_windows(rejected)
        return {"kind": "usage-limit-candidate", "signal": "claude-rejected-window", "windows": windows,
                **({"action_reason": reason} if reason else {})}
    return {"kind": "usage-limit-candidate", "signal": "claude-limit-text", "action_reason": "reset-missing"}


def classify_usage_exit(path, worker, report, zone=None):
    terminal = report["terminal"]
    if terminal == "approval-blocked":
        return {"kind": "approval-blocked"}
    try:
        if worker in SUBSCRIPTION_SIGNALS:
            with (path / "stdout.jsonl").open(encoding="utf-8") as stream:
                events = map(json.loads, stream)
                match = codex_signal(events, report, zone) if worker == "codex" else claude_signal(events, report)
                if match:
                    return match
        if worker == "cursor" and report["code"] > 0 and terminal != "result.success":
            with (path / "stderr.log").open(encoding="utf-8", errors="replace") as stream:
                for line in stream:
                    if CURSOR_LIMIT.fullmatch(line.strip()):
                        return {"kind": "usage-limit-candidate", "signal": "cursor-usage-limit",
                                "action_reason": "reset-missing"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return {"kind": "other"}


def automatic_signal(worker, identity, signal):
    if SUBSCRIPTION_SIGNALS.get(worker) != (identity.provider, signal):
        return None
    approval = NATURAL_LIMIT_SIGNALS.get((worker, identity.version, signal))
    if approval is None:
        return None
    try:
        record = json.loads(approval.fixture.read_bytes())
        if (record.get("source") == "natural-headless" and record.get("worker") == worker
                and record.get("version") == identity.version and record.get("signal") == signal
                and record.get("auth") == "subscription" and type(record.get("exit_code")) is int
                and record["exit_code"] in ((0, 1) if worker == "claude" else (1,))
                and isinstance(record.get("events"), list) and record["events"]
                and datetime.fromisoformat(record["observed_at"]).tzinfo is not None):
            return approval
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


def identify_usage(worker, dispatch, path, options):
    if worker not in SUBSCRIPTION_SIGNALS or worker not in LIMIT_ADAPTERS:
        return None
    try:
        identity = LIMIT_ADAPTERS[worker].identify(dispatch, path, options)
        return identity if isinstance(identity, UsageIdentity) else None
    except (OSError, ValueError):
        return None


def checked_snapshot(worker, source, dispatch, path, options, now):
    if identify_usage(worker, dispatch, path, options) != source.identity:
        return UsageSnapshot(source, now, "usage-context-changed")
    reader = LIMIT_ADAPTERS[worker].snapshot
    if reader is None:
        return UsageSnapshot(source, now, "recheck-unavailable")
    try:
        snapshot = reader(source, dispatch, path, options, now)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        snapshot = None
    if (not isinstance(snapshot, UsageSnapshot) or not now <= snapshot.observed_at <= int(time.time())
            or snapshot.state not in SNAPSHOT_STATES):
        return UsageSnapshot(source, now, "recheck-unavailable")
    if snapshot.source != source:
        return UsageSnapshot(source, now, "usage-context-changed")
    if snapshot.state == "available" and snapshot.windows:
        return UsageSnapshot(source, now, "reset-conflict")
    return snapshot


def codex_app_server_snapshot(source, observed, now, reply):
    if observed != source:
        return UsageSnapshot(source, now, "usage-context-changed")
    if source.identity.provider != "openai-chatgpt":
        return UsageSnapshot(source, now, "authentication-required")
    if "error" in reply:
        error = reply["error"]
        reason = "authentication-required" if isinstance(error, dict) and error.get("code") == -32600 else "recheck-unavailable"
        return UsageSnapshot(source, now, reason)
    result = reply.get("result", {})
    by_id = result.get("rateLimitsByLimitId")
    fallback = result.get("rateLimits")
    bucket = source.identity.bucket
    if by_id is None:
        selected = fallback
    else:
        selected = by_id.get(bucket)
        if fallback and fallback.get("limitId") == bucket and fallback != selected:
            return UsageSnapshot(source, now, "reset-conflict")
    if not selected or selected.get("limitId") != bucket:
        return UsageSnapshot(source, now, "usage-context-changed")
    reason = selected.get("rateLimitReachedType")
    allowed = result.get("ordinaryUsageAllowed")
    try:
        windows, observed_windows = codex_windows(selected)
    except (TypeError, ValueError, AttributeError):
        return UsageSnapshot(source, now, "reset-conflict")
    if reason in ("workspace_owner_credits_depleted", "workspace_member_credits_depleted"):
        return UsageSnapshot(source, now, "credits-required")
    if reason in ("workspace_owner_usage_limit_reached", "workspace_member_usage_limit_reached"):
        return UsageSnapshot(source, now, "billing-required")
    if allowed is True and reason is None and observed_windows and not windows:
        return UsageSnapshot(source, now, "available")
    if allowed is False and reason == "rate_limit_reached" and windows:
        return UsageSnapshot(source, now, "blocked", windows)
    return UsageSnapshot(source, now, "recheck-unavailable")


def codex_windows(selected):
    known = set()
    blocked = []
    for name in ("primary", "secondary"):
        window = selected.get(name)
        if window is None:
            continue
        duration, used = window.get("windowDurationMins"), window.get("usedPercent")
        if type(used) is not int or not 0 <= used <= 100 or duration not in WINDOW_NAMES or duration in known:
            raise ValueError("invalid Codex usage window")
        known.add(duration)
        if used == 100:
            blocked.append((WINDOW_NAMES[duration], window.get("resetsAt")))
    return tuple(sorted(blocked)), known


def latest_reset(windows, now):
    if not windows:
        return None, "reset-missing"
    seen = {}
    for window, reset in windows:
        if window not in WINDOW_NAMES.values() or window in seen and seen[window] != reset:
            return None, "reset-conflict"
        if type(reset) is not int:
            return None, "reset-missing"
        if reset <= now:
            return None, "reset-past"
        if reset > now + WINDOW_SECONDS:
            return None, "reset-too-far"
        seen[window] = reset
    return max(seen.values()), None
