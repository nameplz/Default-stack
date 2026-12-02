from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_team_up_auto import AutoHostFixture
from test_team_up_resume import SCRIPT, THREAD

sys.path.insert(0, str(SCRIPT.parent))
import team_up
import team_up_codex
import team_up_db
import team_up_limits as limits
import team_up_resume
from team_up_host import host_terminal


FIXTURES = Path(__file__).with_name("fixtures") / "usage-limits"
MOCK = {row["name"]: row for row in map(json.loads, (FIXTURES / "mock.jsonl").read_text().splitlines())}
BASE = int(datetime.fromisoformat("2026-11-30T12:47:10+00:00").timestamp())


def epoch(iso):
    return int(datetime.fromisoformat(iso).timestamp())


def identity(worker="codex", *, account="first", model="fixture-model", bucket="fixture-bucket"):
    provider = {"codex": "openai-chatgpt", "claude": "anthropic-claude"}[worker]
    return limits.UsageIdentity(hashlib.sha256(account.encode()).hexdigest(), provider, model, bucket, "fixture-v1")


def app_reply(windows=(), *, bucket="fixture-bucket", action=None):
    def window(item):
        minutes, used, reset = item
        return {"windowDurationMins": minutes, "usedPercent": used, "resetsAt": reset}

    selected = {"limitId": bucket, "rateLimitReachedType": action,
                **{name: window(item) for name, item in zip(("primary", "secondary"), windows)}}
    return {"result": {"ordinaryUsageAllowed": action is None, "rateLimits": selected,
                       "rateLimitsByLimitId": {bucket: selected}}}


def fixture_main():
    settings_file = Path(os.environ["FIXTURE_LIMIT_CONFIG"])
    if sys.argv[3] == "worker-turn":
        os.environ["FIXTURE_THREAD"] = f"00000000-0000-4000-8000-{int(sys.argv[4]):012x}"

    def settings():
        return json.loads(settings_file.read_bytes())

    def clock():
        return settings()["now"]

    def timestamp():
        return datetime.fromtimestamp(clock(), timezone.utc).isoformat()

    def identify(dispatch, path, options):
        config = settings()
        return identity(config["worker"], account=config["account"], model=config.get("model", "fixture-model"),
                        bucket=config["buckets"].get(str(dispatch["id"]), "fixture-bucket"))

    def snapshot(source, dispatch, path, options, now):
        config = settings()
        observed = source
        mismatch = config.get("mismatch")
        if mismatch in ("account_key", "provider", "model", "bucket"):
            observed = replace(source, identity=replace(source.identity, **{
                mismatch: identity(account="different").account_key if mismatch == "account_key" else "different"
            }))
        elif mismatch in ("turn", "dispatch_id"):
            observed = replace(source, **{mismatch: getattr(source, mismatch) + 1})
        with settings_file.with_suffix(".jsonl").open("a") as stream:
            print(json.dumps({"dispatch": source.dispatch_id, "turn": source.turn, "at": now}), file=stream)
        if config["worker"] == "codex":
            blocked = config["blocked"].get(observed.identity.bucket, [])
            reply = app_reply(blocked or [(300, 1, now + 60)], bucket=source.identity.bucket,
                              action=config.get("action") or ("rate_limit_reached" if blocked else None))
            return limits.codex_app_server_snapshot(source, observed, now, reply)
        return limits.UsageSnapshot(observed, now, config.get("claude_state", "recheck-unavailable"))

    config = settings()
    if config["enabled"]:
        worker = config["worker"]
        adapter = limits.LimitAdapter(identify, None if config.get("absolute_only") else snapshot)
        signal = {"claude": "claude-rejected-window", "codex": "codex-exec-usage-limit"}[worker]
        limits.LIMIT_ADAPTERS[worker] = adapter
        approval = limits.NaturalLimitSignal(settings_file, config.get("absolute_only", False))

        def approved(assigned_worker, observed_identity, observed_signal):
            if (assigned_worker, observed_identity.version, observed_signal) == (worker, "fixture-v1", signal):
                return approval
            return None

        team_up_resume.automatic_signal = approved
    team_up_resume.time.time = clock
    team_up_resume.secrets.randbelow = lambda ceiling: 5
    for module in (team_up, team_up_codex, team_up_db, team_up_resume):
        module.timestamp = timestamp
    return team_up.main()


class LimitAdapterTest(unittest.TestCase):
    def classify(self, worker, fixture, zone=None, stderr=""):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            lines = (json.dumps(event).replace("SESSION", THREAD) for event in fixture["events"])
            (path / "stdout.jsonl").write_text("".join(line + "\n" for line in lines))
            (path / "stderr.log").write_text(stderr)
            session, terminal = host_terminal(path, worker, True)
            report = {"session": session, "terminal": terminal, "code": fixture["exit_code"],
                      "observed_at": fixture["observed_at"]}
            return limits.classify_usage_exit(path, worker, report, zone)

    def test_masked_captures(self):
        observed = {}
        for name, fixture in MOCK.items():
            with self.subTest(name=name):
                result = self.classify(fixture["worker"], fixture, fixture["zone"])
                observed[name] = result
                candidate = (
                    name.startswith("codex-") and name not in ("codex-api-quota", "codex-api-429", "codex-ok")
                    or name.startswith(("claude-five-hour-", "claude-seven-day-")) and "-oauth-" in name
                )
                self.assertEqual(result["kind"], "usage-limit-candidate" if candidate else
                                 "action-required" if name == "codex-api-quota" else "other")
        self.assertEqual(len(observed), 36)
        self.assertEqual(observed["claude-five-hour-oauth-stream-json"]["windows"], (("five_hour", 1796046457),))
        self.assertEqual(observed["claude-seven-day-oauth-stream-json"]["windows"], (("seven_day", 1796302069),))
        self.assertEqual(observed["claude-five-hour-oauth-stream-json-utc"]["windows"],
                         observed["claude-five-hour-oauth-stream-json"]["windows"])
        self.assertEqual(observed["claude-five-hour-oauth-json"]["action_reason"], "reset-missing")
        self.assertEqual(observed["codex-five-hour"]["advisory_reset_at"], observed["codex-five-hour-utc"]["advisory_reset_at"])
        self.assertNotIn("advisory_reset_at", observed["codex-no-reset"])
        normal = json.loads((FIXTURES / "normal-claude.json").read_bytes())
        result = self.classify("claude", {**normal, "events": normal["records"], "observed_at": normal["observed_at_utc"]})
        self.assertEqual(result["kind"], "other")
        for name in ("normal-agy.json", "historical-agy-bootstrap-429.jsonl", "historical-codex-windows.jsonl"):
            rows = [json.loads(line) for line in (FIXTURES / name).read_text().splitlines()] if name.endswith(
                "jsonl"
            ) else [json.loads((FIXTURES / name).read_bytes())]
            worker = "codex" if "codex" in name else "agy"
            self.assertEqual(self.classify(worker, {"events": rows, "exit_code": 1,
                                                  "observed_at": "2026-11-30T12:47:10+00:00"})["kind"], "other")

    def test_terminal_errors_only(self):
        candidate = MOCK["codex-five-hour"]
        stale = replace_events(candidate, {"type": "turn.completed"})
        self.assertEqual(self.classify("codex", stale)["kind"], "other")
        ordinary = replace_events(candidate, MOCK["codex-api-429"]["events"][-1])
        self.assertEqual(self.classify("codex", ordinary)["kind"], "other")
        embedded = {**candidate, "events": [
            *candidate["events"][:2], {"type": "item.completed", "item": candidate["events"][-1]}
        ]}
        self.assertEqual(self.classify("codex", embedded)["kind"], "other")
        claude = MOCK["claude-five-hour-oauth-stream-json"]
        generic = replace_events(claude, MOCK["claude-api-429-oauth-stream-json"]["events"][-1])
        self.assertEqual(self.classify("claude", generic)["kind"], "other")
        for message, code, expected in (
            ("Unauthorized", 401, "authentication-required"),
            ("Billing required", 402, "billing-required"),
            ("You're out of extra usage.", 429, "credits-required"),
        ):
            result = {**claude["events"][-1], "result": message, "api_error_status": code}
            self.assertEqual(self.classify("claude", replace_events(claude, result))["action_reason"], expected)
        self.assertEqual(self.classify("claude", claude, stderr="permission denied\n")["kind"], "approval-blocked")

    def test_advisory_clock_does_not_guess_dst(self):
        for hint, observed, zone, expected in (
            ("12:05 AM", "2026-11-30T14:58:00+00:00", "Asia/Seoul", "2026-11-30T15:05:00+00:00"),
            ("12:05 AM", "2026-11-30T23:58:00+00:00", "UTC", "2026-12-01T00:05:00+00:00"),
            ("Nov 1st, 2026 1:30 AM", "2026-10-31T23:00:00+00:00", "America/New_York", None),
            ("Mar 8th, 2026 2:30 AM", "2026-03-07T23:00:00+00:00", "America/New_York", None),
            ("Mar 8th, 2026 3:30 AM", "2026-03-07T23:00:00+00:00", "America/New_York", "2026-03-08T07:30:00+00:00"),
            ("Feb 30th, 2026 3:30 AM", "2026-02-28T00:00:00+00:00", "UTC", None),
        ):
            with self.subTest(hint=hint, zone=zone):
                actual = limits.local_hint_time(hint, epoch(observed), zone)
                self.assertEqual(actual, epoch(expected) if expected else None)

    def test_snapshot_binding_and_entitlements(self):
        source = limits.UsageTurn(identity(bucket="codex"), 1, 2)
        normal = json.loads((FIXTURES / "normal-codex.json").read_bytes())
        self.assertEqual(limits.codex_app_server_snapshot(source, source, BASE, normal["reply"]).state, "available")
        self.assertEqual(limits.codex_app_server_snapshot(
            source, source, BASE, app_reply(bucket="codex")
        ).state, "recheck-unavailable")
        reply = app_reply([(10080, 100, BASE + 400), (300, 100, BASE + 100)], bucket="codex",
                          action="rate_limit_reached")
        snapshot = limits.codex_app_server_snapshot(source, source, BASE, reply)
        self.assertEqual(snapshot.windows, (("five_hour", BASE + 100), ("seven_day", BASE + 400)))
        for observed in (
            replace(source, identity=identity(account="other", bucket="codex")),
            replace(source, identity=replace(source.identity, provider="different")),
            replace(source, identity=identity(bucket="other")),
            replace(source, turn=3),
            replace(source, dispatch_id=4),
        ):
            self.assertEqual(limits.codex_app_server_snapshot(source, observed, BASE, reply).state, "usage-context-changed")
        for action, expected in (("workspace_owner_credits_depleted", "credits-required"),
                                 ("workspace_member_usage_limit_reached", "billing-required"),
                                 (None, "recheck-unavailable")):
            changed = app_reply([(300, 100, BASE + 100)], action=action, bucket="codex")
            self.assertEqual(limits.codex_app_server_snapshot(source, source, BASE, changed).state, expected)
        snapshot = limits.codex_app_server_snapshot(source, source, BASE, {"error": {"code": -32600}})
        self.assertEqual(snapshot.state, "authentication-required")
        reply["result"]["rateLimits"] = {**reply["result"]["rateLimits"], "primary": None}
        self.assertEqual(limits.codex_app_server_snapshot(source, source, BASE, reply).state, "reset-conflict")

    def test_synthetic_fixture_never_enables_production_policy(self):
        self.assertEqual(limits.NATURAL_LIMIT_SIGNALS, {})
        key = ("codex", "fixture-v1", "codex-exec-usage-limit")
        with TemporaryDirectory() as directory:
            fixture = Path(directory) / "capture.json"
            with patch.dict(limits.NATURAL_LIMIT_SIGNALS, {key: limits.NaturalLimitSignal(fixture)}):
                self.assertIsNone(limits.automatic_signal(key[0], identity(), key[2]))
                data = {"source": "mock", "worker": key[0], "version": key[1], "signal": key[2],
                        "auth": "subscription", "exit_code": 1, "observed_at": "2026-11-30T12:47:10+00:00",
                        "events": MOCK["codex-five-hour"]["events"]}
                fixture.write_text(json.dumps(data))
                self.assertIsNone(limits.automatic_signal(key[0], identity(), key[2]))
                fixture.write_text(json.dumps({**data, "source": "natural-headless"}))
                self.assertIsNotNone(limits.automatic_signal(key[0], identity(), key[2]))
                self.assertIsNone(limits.automatic_signal(key[0], replace(identity(), version="different"), key[2]))


def replace_events(fixture, terminal):
    return {**fixture, "events": [*fixture["events"][:-1], terminal]}


class LimitJourneyTest(AutoHostFixture, unittest.TestCase):
    def start(self, worker="codex", *, enabled=True, auto=True, slots=3):
        self.config_path = None
        super().start(worker, auto=auto, slots=slots)
        self.config_path = self.root / "limit-config.json"
        self.output = self.root / "limit-output.json"
        self.config = {"now": BASE, "enabled": enabled, "worker": worker, "account": "first", "buckets": {},
                       "blocked": {"fixture-bucket": [[300, 100, BASE + 60]]}}
        self.setting()
        self.env.update(FIXTURE_LIMIT_CONFIG=str(self.config_path), FIXTURE_LIMIT_OUTPUT=str(self.output), TZ="UTC")
        self.output.write_text(json.dumps(
            MOCK["codex-five-hour"] if worker == "codex" else MOCK["claude-five-hour-oauth-stream-json"]
            if worker == "claude" else {"events": [], "stderr": "ActionRequiredError: You're out of usage.\n",
                                        "exit_code": 1}
        ))

    def command(self, *args, mode="normal"):
        command, kwargs = super().command(*args, mode=mode)
        if self.config_path is not None:
            command[1] = str(Path(__file__).resolve())
        return command, kwargs

    def setting(self, **values):
        self.config.update(values)
        self.config_path.write_text(json.dumps(self.config))

    def reserve_limit(self):
        self.first("limit")
        self.reconcile()
        return self.cli("status", 1)["resume_attempts"][-1]

    def test_all_production_workers_manual(self):
        evidence = {}
        for worker in ("codex", "claude"):
            with self.subTest(worker=worker):
                self.start(worker, enabled=False)
                self.first("limit")
                self.reconcile()
                self.reconcile()
                status = self.cli("status", 1)
                self.assertEqual(status["resume_attempts"], [])
                self.assertEqual(status["due_resumes"], [])
                self.assertEqual(status["worker_exits"][0]["usage_limit"]["kind"], "usage-limit-candidate")
                board = self.cli("board", 1, "--json")
                current = board["groups"][0]["tasks"][0]
                self.assertEqual(current["usage_limit"], status["worker_exits"][0]["usage_limit"])
                path = self.root / "board.html"
                self.cli("board", 1, "--html", path)
                self.assertIn("사용 한도", path.read_text())
                events = self.cli("wait", 1, "--timeout", 0.1)["events"]
                self.assertEqual([event["kind"] for event in events], ["usage-limit-action"])
                evidence[worker] = {"board": current, "reservations": status["resume_attempts"]}
        self.save("production-disabled", evidence)

    def test_grok_does_not_classify_legacy_cursor_usage_diagnostic(self):
        self.start("cursor", enabled=False)
        self.first("limit")
        self.assertEqual(self.reconcile()["outcome"], "failure")
        status = self.cli("status", 1)
        self.assertEqual(status["worker_exits"][0]["usage_limit"], {"kind": "other"})
        self.assertEqual(status["resume_attempts"], [])
        self.assertEqual(status["due_resumes"], [])

    def test_due_recheck_jitter_wake_ack_and_deadline(self):
        self.start()
        self.setting(blocked={"fixture-bucket": [[10080, 100, BASE + 150], [300, 100, BASE + 60]]})
        attempt = self.reserve_limit()
        self.assertEqual(attempt["resume_after"], BASE + 170)
        self.assertEqual(attempt["deadline"], BASE + 86400)
        self.assertEqual(self.cli("board", 1, "--json")["groups"][1]["tasks"][0]["fact"], "사용 한도 리셋 대기")
        self.assertIn("not due", self.claim(code=1))
        self.assertEqual(self.cli("wait", 1, "--timeout", 0.1)["due_resumes"], [])
        self.setting(now=BASE + 170, blocked={"fixture-bucket": [[300, 100, BASE + 200]]})
        wake = self.cli("wait", 1, "--timeout", 0.1)
        self.cli("ack", 1, wake["cursor"])
        self.assertEqual(self.cli("wait", 1, "--timeout", 0.1)["due_resumes"], wake["due_resumes"])
        self.assertIn("rescheduled", self.claim(code=1))
        moved = self.cli("status", 1)["resume_attempts"][0]
        self.assertEqual((moved["resume_after"], moved["deadline"], moved["authorized_at"]),
                         (BASE + 220, BASE + 86400, None))
        self.setting(now=BASE + 220, blocked={})
        token = self.claim()["token"]
        self.setting(now=BASE + 86400)
        self.cli("worker-turn", self.dispatch, "--turn", 2, "--host-approved", "--token", token, code=1)
        expired = self.cli("status", 1)["resume_attempts"][0]
        self.assertEqual((expired["state"], expired["action_reason"]), ("expired", "resume-window-expired"))
        self.assertEqual(len(self.calls()), 1)
        self.save("deadline-and-jitter", {"initial": attempt, "rescheduled": moved, "expired": expired})

    def test_cancel_and_host_approval_loss(self):
        self.start()
        self.reserve_limit()
        self.setting(now=BASE + 80, blocked={})
        token = self.claim()["token"]
        self.cli("worker-turn", self.dispatch, "--turn", 2, "--token", token, code=1)
        self.cli("resume-same", self.dispatch, "--turn", 1, "--release-token", token)
        deferred = self.cli("status", 1)
        self.assertEqual(deferred["due_resumes"], [])
        self.assertEqual(deferred["resume_attempts"][0]["action_reason"], "host-approval-required")
        self.assertEqual(self.cli("board", 1, "--json")["groups"][0]["tasks"][0]["fact"], "재개 호스트 승인 필요")
        new_token = self.claim()["token"]
        self.cli("stop", self.dispatch)
        self.cli("worker-turn", self.dispatch, "--turn", 2, "--host-approved", "--token", new_token, code=1)
        cancelled = self.cli("status", 1)["resume_attempts"][0]
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertIsNone(cancelled["authorized_at"])
        self.assertEqual(len(self.calls()), 1)
        self.save("cancel-and-approval", {"deferred": deferred["resume_attempts"][0], "cancelled": cancelled})

    def test_same_account_across_runs_and_recurrent_block(self):
        self.start()
        initial = self.reserve_limit()
        first = self.dispatch
        second_run = self.cli("run-create", "--goal", "합성 두 번째 실행", "--slots", 2, "--auto-continue")["id"]
        second = self.add_worker("codex", "second", run=second_run)
        self.setting(buckets={str(second): "second-bucket"}, blocked={
            "fixture-bucket": [[300, 100, BASE + 60]], "second-bucket": [[10080, 100, BASE + 60]]
        })
        self.dispatch = second
        self.first("limit")
        self.reconcile()
        third = self.add_worker("codex", "third")
        self.dispatch = third
        self.first("limit")
        self.reconcile()
        self.setting(now=BASE + 80, blocked={})
        with ThreadPoolExecutor(max_workers=2) as pool:
            commands = [self.command("resume-same", dispatch, "--turn", 1, "--claim", f"owner-{dispatch}",
                                     "--host-approved", "--confirmed-head", self.head, "--side-effects-checked")
                        for dispatch in (first, second)]
            results = list(pool.map(lambda item: subprocess.run(item[0], **item[1], timeout=15), commands))
        self.assertEqual(sorted(result.returncode for result in results), [0, 1],
                         [result.stderr for result in results])
        winner, loser = (first, second) if results[0].returncode == 0 else (second, first)
        winner_run, loser_run = (1, second_run) if winner == first else (second_run, 1)
        losing_claim = results[int(winner == first)]
        self.assertIn("account already has", losing_claim.stderr)
        self.assertEqual(self.cli("status", loser_run)["due_resumes"], [])
        self.assertEqual(self.cli("status", winner_run)["due_resumes"], [])
        self.dispatch = winner
        token = json.loads(results[int(winner != first)].stdout)["token"]
        self.host(2, "--token", token, mode="limit")
        self.assertEqual(self.cli("status", loser_run)["due_resumes"], [])
        self.setting(blocked={"fixture-bucket": [[300, 100, BASE + 240]],
                              "second-bucket": [[10080, 100, BASE + 360]]})
        self.reconcile(2)
        checks = [json.loads(line) for line in self.config_path.with_suffix(".jsonl").read_text().splitlines()]
        self.assertEqual({check["dispatch"] for check in checks if check["at"] == BASE + 80}, {first, second, third})
        loser_row = next(item for item in self.cli("status", loser_run)["resume_attempts"]
                         if item["dispatch_id"] == loser)
        self.assertEqual(loser_row["resume_after"], BASE + (380 if loser == second else 260))
        self.assertEqual(loser_row["deadline"], initial["deadline"])
        third_row = next(item for item in self.cli("status", 1)["resume_attempts"] if item["dispatch_id"] == third)
        self.assertEqual(third_row["resume_after"], BASE + 260)
        winner_rows = [item for item in self.cli("status", winner_run)["resume_attempts"] if item["dispatch_id"] == winner]
        self.assertEqual([item["state"] for item in winner_rows], ["exited", "pending"])
        self.assertEqual(winner_rows[-1]["deadline"], initial["deadline"])
        self.save("shared-account", {"initial": initial, "sibling": loser_row, "winner": winner_rows, "rechecks": checks})

    def test_invalid_snapshots_and_requirements_go_manual(self):
        evidence = {}
        for values, expected in (
            ({"blocked": {"fixture-bucket": [[300, 100, None]]}}, "reset-missing"),
            ({"blocked": {"fixture-bucket": [[300, 100, BASE - 1]]}}, "reset-past"),
            ({"blocked": {"fixture-bucket": [[300, 100, BASE + 86401]]}}, "reset-too-far"),
            ({"blocked": {"fixture-bucket": [[300, 100, BASE + 86399]]}}, "resume-window-expired"),
            ({"blocked": {"fixture-bucket": [[300, 100, BASE + 50], [300, 100, BASE + 60]]}}, "reset-conflict"),
            ({"action": "workspace_owner_credits_depleted"}, "credits-required"),
            ({"action": "workspace_member_usage_limit_reached"}, "billing-required"),
            *(({"mismatch": key}, "usage-context-changed") for key in ("account_key", "provider", "model", "bucket", "turn")),
        ):
            with self.subTest(values=values):
                self.start()
                self.setting(**values)
                self.first("limit")
                self.reconcile()
                status = self.cli("status", 1)
                self.assertEqual(status["resume_attempts"], [])
                action = status["worker_exits"][0]["usage_limit"]
                self.assertEqual(action["action_reason"], expected)
                evidence[json.dumps(values)] = action
        self.save("invalid-usage", evidence)

    def test_recheck_catches_account_model_provider_and_turn_change(self):
        for values in ({"account": "other"}, {"model": "other"}, {"buckets": {"1": "other"}},
                       {"mismatch": "provider"}, {"mismatch": "turn"}):
            with self.subTest(values=values):
                self.start()
                self.reserve_limit()
                self.setting(now=BASE + 80, blocked={})
                token = self.claim()["token"]
                self.setting(**values)
                self.cli("worker-turn", self.dispatch, "--turn", 2, "--host-approved", "--token", token, code=1)
                attempt = self.cli("status", 1)["resume_attempts"][0]
                self.assertEqual((attempt["state"], attempt["action_reason"], attempt["authorized_at"]),
                                 ("failed", "usage-context-changed", None))
                self.assertEqual(len(self.calls()), 1)

    def test_expired_claim_in_another_run_does_not_hold_account(self):
        self.start()
        first = self.dispatch
        first_attempt = self.reserve_limit()
        self.setting(now=BASE + 80, blocked={})
        first_token = self.claim()["token"]
        second_run = self.cli("run-create", "--goal", "합성 두 번째 실행", "--slots", 1, "--auto-continue")["id"]
        second = self.add_worker("codex", "second", run=second_run)
        self.setting(blocked={"fixture-bucket": [[300, 100, BASE + 120]]})
        self.dispatch = second
        self.first("limit")
        self.reconcile()
        self.assertEqual(self.cli("status", second_run)["due_resumes"], [])
        self.setting(now=first_attempt["deadline"], blocked={})
        self.assertEqual(self.cli("status", second_run)["due_resumes"][0]["dispatch_id"], second)
        self.claim()
        self.cli("worker-turn", first, "--turn", 2, "--host-approved", "--token", first_token, code=1)
        self.assertEqual(self.cli("status", 1)["resume_attempts"][0]["state"], "expired")

    def test_run_consent_and_authorization_budget(self):
        self.start(auto=False)
        self.first("limit")
        self.reconcile()
        status = self.cli("status", 1)
        self.assertEqual(status["resume_attempts"], [])
        self.assertEqual(status["codex_exits"][0]["usage_limit"]["action_reason"], "auto-continue-disabled")
        self.start()
        self.first()
        self.reconcile()
        for turn in (1, 2, 3):
            status = self.cli("status", 1)
            self.setting(now=status["resume_attempts"][-1]["resume_after"], blocked={})
            token = self.claim(turn=turn)["token"]
            self.host(turn + 1, "--token", token, mode="limit")
            self.setting(blocked={"fixture-bucket": [[300, 100, self.config["now"] + 60]]})
            self.reconcile(turn + 1)
        status = self.cli("status", 1)
        self.assertEqual([attempt["trigger"] for attempt in status["resume_attempts"]],
                         ["normal-incomplete", "usage-limit", "usage-limit"])
        self.assertEqual(status["due_resumes"], [])
        self.assertEqual(status["worker_exits"][-1]["usage_limit"]["action_reason"], "usage-start-limit")
        self.assertTrue(all(call["same_session"] for call in self.calls()[1:]))
        self.save("start-budget", status["resume_attempts"])

    def test_absolute_fallback_requires_explicit_policy_and_first_launch(self):
        self.start("claude")
        self.setting(absolute_only=True)
        attempt = self.reserve_limit()
        self.assertEqual(attempt["resume_after"], 1796046457 + 20)
        self.setting(now=attempt["resume_after"])
        token = self.claim()["token"]
        self.host(2, "--token", token, mode="limit")
        self.reconcile(2)
        status = self.cli("status", 1)
        self.assertEqual(len(status["resume_attempts"]), 1)
        self.assertEqual(status["resume_attempts"][0]["state"], "exited")
        self.assertEqual(status["worker_exits"][-1]["usage_limit"]["action_reason"], "recheck-unavailable")
        self.start("codex")
        self.setting(absolute_only=True)
        self.first("limit")
        self.reconcile()
        self.assertEqual(self.cli("status", 1)["resume_attempts"], [])


if __name__ == "__main__":
    if os.environ.get("FIXTURE_LIMIT_CONFIG"):
        sys.exit(fixture_main())
    unittest.main()
