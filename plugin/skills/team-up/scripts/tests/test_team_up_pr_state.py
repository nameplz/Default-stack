import json
from pathlib import Path
import os
import subprocess
import sys
import unittest

from test_team_up import SCRIPT, TeamUpTest

sys.path.insert(0, str(SCRIPT.parent))
previous_dont_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    from team_up_pr import path_matches
finally:
    sys.dont_write_bytecode = previous_dont_write_bytecode


class PathMatchesTest(unittest.TestCase):
    def test_directory_and_rooted_patterns_match_nested_files(self):
        for pattern in ("plugin/", "/plugin/**", "./plugin/**", "/plugin/", "./plugin/"):
            with self.subTest(pattern=pattern):
                self.assertTrue(path_matches("plugin/a/b.py", pattern))
                self.assertFalse(path_matches("pluginx/a/b.py", pattern))

    def test_standard_globs_keep_their_semantics(self):
        self.assertTrue(path_matches("protected/direct.py", "protected/**/*.py"))
        self.assertTrue(path_matches("config/live/subdir/settings.yml", "config/**/live/**/settings.yml"))
        self.assertFalse(path_matches("protected/direct.txt", "protected/**/*.py"))
        self.assertFalse(path_matches("src/plugin/a.py", "plugin/**"))
        self.assertTrue(path_matches("README.md", "*.md"))
        self.assertFalse(path_matches("docs/README.md", "*.md"))


class PrStateTest(TeamUpTest):
    def task_state(self, run, task):
        return next(item for item in self.invoke("status", run)["tasks"] if item["id"] == task)

    def test_follow_up_is_refused_while_auto_merge_is_armed_with_passing_checks(self):
        run, task, dispatch = self.delivered_pr_dispatch()
        self.pr_fixture()
        self.invoke("pr-open", dispatch, "--number", 42)
        self.approve_pr(run, task)
        self.pr_fixture(statusCheckRollup=[{"state": "SUCCESS"}], autoMergeRequest={"enabledAt": "now"})
        self.assertEqual(self.invoke("pr-sync", run)["pull_requests"][0]["auto_merge"], 1)
        self.invoke("instruct", dispatch, "Polish the docs")
        refused = self.invoke("begin", dispatch, expected=1)
        self.assertIn("disable auto-merge on PR #42 and run pr-sync before starting a follow-up", refused.stderr)
        self.assertIsNotNone(self.task_state(run, task)["completed_at"])
        self.invoke("pr-policy", task, "hold")
        self.assertEqual(self.begin(dispatch), 2)
        self.assertEqual(self.invoke("status", run)["pull_requests"][0]["fix_rounds"], 0)

    def armed_pr(self):
        run, task, dispatch = self.delivered_pr_dispatch()
        self.pr_fixture(autoMergeRequest={"enabledAt": "now"})
        self.invoke("pr-open", dispatch, "--number", 42)
        self.approve_pr(run, task)
        self.invoke("pr-arm", task)
        stored = self.invoke("status", run)["pull_requests"][0]
        self.assertEqual((stored["policy"], stored["auto_merge"]), ("auto", 1))
        return run, task

    def arm_github_fixture(self):
        fixture = self.db.parent / "pr.json"
        state = json.loads(fixture.read_text())
        state["autoMergeRequest"] = {"enabledAt": "now"}
        fixture.write_text(json.dumps(state))
        return fixture

    def test_hold_disarms_and_commits_when_view_fails(self):
        run, task = self.armed_pr()
        fixture = self.arm_github_fixture()
        (self.db.parent / "fail-view").touch()
        result = subprocess.run(
            [*self.command, "pr-policy", str(task), "hold"],
            cwd=self.cwd, env={**os.environ, "TEAM_UP_GH": str(self.fake_gh)},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        saved = json.loads(result.stdout)
        self.assertEqual((saved["policy"], saved["auto_merge"]), ("hold", 0))
        stored = self.invoke("status", run)["pull_requests"][0]
        self.assertEqual((stored["policy"], stored["auto_merge"]), ("hold", 0))
        self.assertIn(["pr", "merge", "42", "--disable-auto"], self.gh_writes())
        self.assertIn("gh pr merge 42 --disable-auto", result.stderr)
        self.assertIn("temporary GitHub failure", result.stderr)
        self.assertIsNone(json.loads(fixture.read_text())["autoMergeRequest"])

    def test_hold_leaves_policy_unchanged_when_disarm_fails(self):
        run, task = self.armed_pr()
        fixture = self.arm_github_fixture()
        (self.db.parent / "fail-view").touch()
        refused = self.invoke(
            "pr-policy", task, "hold", expected=1, env={"TEAM_UP_TEST_GH_FAIL_DISABLE": "1"},
        )
        self.assertIn("temporary disarm failure", refused.stderr)
        stored = self.invoke("status", run)["pull_requests"][0]
        self.assertEqual((stored["policy"], stored["auto_merge"]), ("auto", 1))
        self.assertEqual(json.loads(fixture.read_text())["autoMergeRequest"], {"enabledAt": "now"})

    def test_merged_validates_against_the_database_repository_from_another_directory(self):
        self.linked_worktree()
        checkout = self.cwd
        base = subprocess.check_output(["git", "symbolic-ref", "HEAD"], cwd=checkout, text=True, timeout=30).strip()
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True, timeout=30).strip()
        run = self.run_create(1, "--base", base)
        task = self.task(run, "Land from elsewhere")
        dispatch, turn = self.start(run, task)
        self.report(dispatch, turn)
        self.exit_worker(dispatch, turn)
        other = self.db.parent / "other repo"
        other.mkdir()
        subprocess.run(["git", "init", "--quiet", str(other)], check=True, capture_output=True, timeout=30)
        subprocess.run(
            ["git", "-C", str(other), "-c", "user.name=t", "-c", "user.email=t@example.com",
             "commit", "--quiet", "--allow-empty", "-m", "unrelated"],
            check=True, capture_output=True, timeout=30,
        )
        foreign = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=other, text=True, timeout=30).strip()
        self.cwd = other
        self.invoke("merged", task, "--base", base, "--commit", foreign, expected=1)
        merged = self.invoke("merged", task, "--base", base, "--commit", "HEAD")
        self.assertEqual((merged["merged_base"], merged["merged_commit"]), (base, sha))
        self.cwd = Path(self.db.parent)
        self.assertEqual(self.invoke("merged", task, "--base", base, "--commit", sha)["merged_commit"], sha)

    def test_abandon_after_successful_report_clears_completion_and_blocks_merge(self):
        self.linked_worktree()
        base = subprocess.check_output(["git", "symbolic-ref", "HEAD"], cwd=self.cwd, text=True, timeout=30).strip()
        run = self.run_create(2, "--base", base)
        task = self.task(run, "Abandoned after done")
        dependent = self.task(run, "Needs it finished", "--after", task)
        dispatch, turn = self.start(run, task)
        self.report(dispatch, turn)
        self.assertIsNotNone(self.task_state(run, task)["completed_at"])
        self.invoke("abandon", dispatch, "--reason", "Wrong approach")
        self.invoke("merged", task, "--base", base, "--commit", "HEAD", expected=1)
        exited = self.exit_worker(dispatch, turn)
        self.assertEqual(exited["outcome"], "abandoned")
        self.assertIsNone(self.task_state(run, task)["completed_at"])
        refused = self.invoke("merged", task, "--base", base, "--commit", "HEAD", expected=1)
        self.assertIn("successful completion report", refused.stderr)
        self.assertIsNone(self.invoke("reserve", run, "--task", dependent))

    def test_successful_report_exit_and_merge_still_record_the_merge(self):
        self.linked_worktree()
        base = subprocess.check_output(["git", "symbolic-ref", "HEAD"], cwd=self.cwd, text=True, timeout=30).strip()
        run = self.run_create(1, "--base", base)
        task = self.task(run, "Normal path")
        dispatch, turn = self.start(run, task)
        self.report(dispatch, turn)
        self.assertEqual(self.exit_worker(dispatch, turn)["outcome"], "success")
        self.assertIsNotNone(self.task_state(run, task)["completed_at"])
        self.invoke("abandon", dispatch, "--reason", "Closed after success")
        self.assertIsNotNone(self.task_state(run, task)["completed_at"])
        self.assertIsNotNone(self.invoke("merged", task, "--base", base, "--commit", "HEAD")["merged_commit"])


def load_tests(loader, standard_tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(PathMatchesTest))
    suite.addTests(PrStateTest(name) for name in vars(PrStateTest) if name.startswith("test_"))
    return suite


if __name__ == "__main__":
    unittest.main()
