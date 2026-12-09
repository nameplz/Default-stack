from concurrent.futures import ThreadPoolExecutor
from functools import partial
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import time
import tokenize
import unittest


TESTS = "tests/team-up"
SANDBOX = ".claude/skills/verify/scripts/sandbox.py"
MANIFESTS = ("plugin/plugin.json", "plugin/.claude-plugin/plugin.json", "plugin/.cursor-plugin/plugin.json")
BASE_REFS = ("origin/main", "main")
DIRECTIVE = re.compile(r"#\s*(noqa|type:|pragma|pylint:|fmt:|SPDX-License-Identifier)")
LINK = re.compile(r"\]\(([^)\s]+)\)")
HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@")
NO_COMMENT = "remove the comment and move the reason into a name, type, test or commit message"


def git(*args):
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout


ROOT = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                           text=True, check=True).stdout.strip())


def files():
    names = git("ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
    return sorted({name for name in names if name and (ROOT / name).is_file()
                   and not (ROOT / name).is_symlink()})


def untracked():
    return [name for name in git("ls-files", "-z", "--others", "--exclude-standard").split("\0")
            if name and (ROOT / name).is_file() and not (ROOT / name).is_symlink()]


def merge_base():
    override = os.environ.get("VERIFY_BASE")
    if override:
        return git("rev-parse", "--verify", override + "^{commit}").strip()
    for ref in BASE_REFS:
        found = subprocess.run(["git", "rev-parse", "--verify", "-q", ref + "^{commit}"], cwd=ROOT,
                               capture_output=True, text=True)
        if found.returncode == 0:
            return git("merge-base", "HEAD", ref).strip()
    raise SystemExit(f"verify: none of {', '.join(BASE_REFS)} exists; set VERIFY_BASE to the branch point")


def changed_lines(base):
    changed = {name: None for name in untracked()}
    current = None
    for line in git("diff", "-U0", "-M", "--no-color", "--diff-filter=AMR", base, "--").splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
            if current is not None:
                changed.setdefault(current, set())
        elif current is not None and changed[current] is not None:
            hunk = HUNK.match(line)
            if hunk:
                start, count = int(hunk.group(1)), int(hunk.group(2) or 1)
                changed[current].update(range(start, start + count))
    return changed


def language(name):
    path = ROOT / name
    if path.suffix == ".py":
        return "python"
    if path.suffix == ".sh":
        return "shell"
    with path.open("rb") as file:
        first = file.readline()
    if first.startswith(b"#!"):
        return "python" if b"python" in first else "shell" if b"sh" in first else None
    return None


def comment_lines(name, kind):
    text = (ROOT / name).read_text()
    if kind == "python":
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        found = [(token.start[0], token.string) for token in tokens if token.type == tokenize.COMMENT]
    else:
        found = [(number, line.strip()) for number, line in enumerate(text.splitlines(), 1)
                 if line.lstrip().startswith("#")]
    return [(number, comment) for number, comment in found
            if not (number == 1 and comment.startswith("#!")) and not DIRECTIVE.match(comment)]


def check_compile(base):
    errors = []
    for name in files():
        if name.endswith(".py"):
            try:
                compile((ROOT / name).read_text(), name, "exec")
            except SyntaxError as error:
                errors.append(f"{name}:{error.lineno}: {error.msg}; fix the syntax error")
    return errors


def check_json(base):
    errors = []
    for name in files():
        if name.endswith(".json"):
            try:
                json.loads((ROOT / name).read_text())
            except ValueError as error:
                errors.append(f"{name}: {error}; fix the JSON")
    return errors


def manifest(name):
    return json.loads((ROOT / name).read_text())


def version_tuple(version):
    return tuple(int(part) for part in version.split("."))


def check_manifests(base):
    values = {name: (manifest(name)["name"], manifest(name)["version"]) for name in MANIFESTS}
    if len(set(values.values())) > 1:
        listed = ", ".join(f"{name}={value[0]}@{value[1]}" for name, value in values.items())
        return [f"plugin manifests disagree ({listed}); set the same name and version in all of them"]
    return []


def check_version_bump(base):
    changed = sorted(set(git("diff", "--name-only", "-z", base, "--", "plugin").split("\0"))
                     | {name for name in untracked() if name.startswith("plugin/")})
    changed = [name for name in changed if name]
    if not changed:
        return []
    old = json.loads(git("show", f"{base}:{MANIFESTS[0]}"))["version"]
    new = manifest(MANIFESTS[0])["version"]
    if version_tuple(new) > version_tuple(old):
        return []
    return [f"{len(changed)} file(s) under plugin/ changed since {base[:7]} (first: {changed[0]}) "
            f"but the plugin version is still {new}; bump \"version\" above {old} in "
            f"{', '.join(MANIFESTS)} so existing installs receive the change"]


def check_plugin_links(base):
    plugin = (ROOT / "plugin").resolve()
    errors = []
    for name in files():
        if not (name.startswith("plugin/") and name.endswith(".md")):
            continue
        path = ROOT / name
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for target in LINK.findall(line):
                if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                    continue
                resolved = (path.parent / target.split("#")[0]).resolve()
                if plugin not in resolved.parents and resolved != plugin:
                    errors.append(f"{name}:{number}: links to {target} outside plugin/, which installs do "
                                  "not ship; move the target into plugin/ or link to its GitHub URL")
                elif not resolved.exists():
                    errors.append(f"{name}:{number}: links to missing {target}; fix the path")
    return errors


def check_comments(base):
    errors = []
    for name, lines in sorted(changed_lines(base).items()):
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            continue
        kind = language(name)
        if kind is None:
            continue
        for number, comment in comment_lines(name, kind):
            if lines is None or number in lines:
                errors.append(f"{name}:{number}: {comment}; {NO_COMMENT}")
    return errors


RAN_TESTS = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
UNITTEST_NOISE = re.compile(r"^(?:[.EFsxu]+|-{70}|Ran \d+ tests? in .*|OK(?:\s+\(.*\))?)$")
SHARD_RUNNER = (
    "import sys, unittest; "
    "tests_dir, index, expected_shards = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]); "
    "shards = list(unittest.TestLoader().discover(start_dir=tests_dir, top_level_dir=tests_dir)); "
    "assert len(shards) == expected_shards, f'shard count {len(shards)} != {expected_shards}'; "
    "result = unittest.TextTestRunner(verbosity=0).run(shards[index]); "
    "sys.exit(0 if result.wasSuccessful() else 1)"
)


def discover_test_shards():
    tests_dir = str((ROOT / TESTS).resolve())
    suite = unittest.TestLoader().discover(start_dir=tests_dir, top_level_dir=tests_dir)
    shards = list(suite)
    return tests_dir, len(shards), suite.countTestCases()


def run_test_shard(tests_dir, shard_count, index):
    return index, subprocess.run(
        [sys.executable, "-c", SHARD_RUNNER, tests_dir, str(index), str(shard_count)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def extra_stderr(text):
    lines = [line for line in text.splitlines() if line.strip() and not UNITTEST_NOISE.match(line)]
    return "\n".join(lines) + "\n" if lines else ""


def check_tests(base):
    tests_dir, shard_count, expected_count = discover_test_shards()
    if shard_count == 0:
        result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", TESTS], cwd=ROOT)
        return [] if result.returncode == 0 else [f"unittest exited {result.returncode}; fix the failing tests above"]
    started = time.monotonic()
    workers = min(shard_count, max(os.cpu_count() or 1, 2))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(partial(run_test_shard, tests_dir, shard_count), range(shard_count)))
    elapsed = time.monotonic() - started
    total = 0
    failed = []
    for index, result in results:
        if result.stdout:
            sys.stdout.write(result.stdout)
        match = RAN_TESTS.search(result.stderr)
        if match:
            total += int(match.group(1))
        if result.returncode != 0:
            if result.stderr:
                sys.stderr.write(result.stderr)
            failed.append(f"shard {index} exited {result.returncode}")
        else:
            remaining = extra_stderr(result.stderr)
            if remaining:
                sys.stderr.write(remaining)
    sys.stdout.flush()
    sys.stderr.flush()
    if failed:
        return [f"unittest failed ({', '.join(failed)}); fix the failing tests above"]
    if total != expected_count:
        return [f"unittest ran {total} tests, expected {expected_count} from discovery"]
    noun = "test" if total == 1 else "tests"
    print(f"----------------------------------------------------------------------\nRan {total} {noun} in {elapsed:.3f}s\n\nOK",
          flush=True)
    return []


def sandbox_command(action, *args):
    result = subprocess.run([sys.executable, SANDBOX, action, *args], cwd=ROOT,
                            env=dict(os.environ, VERIFY_TEAM_UP_PYTHON=sys.executable),
                            capture_output=True, text=True)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"sandbox {action} exited {result.returncode}: {detail}")
    return result.stdout.strip()


def check_journey(name, evidence, base):
    try:
        evidence.mkdir()
        sandbox = sandbox_command("launch", evidence)
        try:
            sandbox_command("doctor", sandbox)
            sandbox_command("drive", sandbox, name)
            report = json.loads((evidence / "verdict.json").read_text())
            if not isinstance(report, dict) or report.get("journey") != name or report.get("verdict") != "PASS":
                return [f"expected a PASS verdict for {name} in {evidence / 'verdict.json'}"]
        finally:
            sandbox_command("cleanup", sandbox)
    except (OSError, RuntimeError, ValueError) as error:
        return [f"{error} (evidence: {evidence})"]
    return []


CHECKS = (
    ("compile", check_compile),
    ("json", check_json),
    ("manifests", check_manifests),
    ("version-bump", check_version_bump),
    ("plugin-links", check_plugin_links),
    ("no-comments", check_comments),
    ("unittest", check_tests),
)


def main():
    base = merge_base()
    print(f"verify: base {base[:12]}", flush=True)
    journeys = runpy.run_path(str(ROOT / SANDBOX))["JOURNEYS"]
    evidence = Path(tempfile.mkdtemp(prefix="verify-team-up-evidence.", dir="/tmp")).resolve()
    print(f"verify: journey evidence {evidence}", flush=True)
    checks = CHECKS + tuple((name, partial(check_journey, name, evidence / name)) for name in journeys)
    failed = []
    for name, check in checks:
        errors = check(base)
        print(f"{'FAIL' if errors else 'ok  '} {name}", flush=True)
        for error in errors:
            print(f"  {error}", flush=True)
        if errors:
            failed.append(name)
    if failed:
        print(f"verify: FAILED ({', '.join(failed)})")
        return 1
    print("verify: passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
