import unittest
from datetime import datetime, timedelta, timezone

from release_manager import planner
from release_manager.planner import BLOCKED, DONE, OPTIONAL, READY, WAITING
from release_manager.state import Checks, PullRequest, RepoState, Run, State, Worktree, parse_checks, parse_http_time, parse_merge_tree, parse_slug, parse_time, parse_worktrees

SHA_MAIN = "a" * 40
SHA_BETA = "b" * 40
SHA_STABLE = "c" * 40


def repo(key, name, versions, stable=False):
    state = RepoState(key, name, f"/repos/{name}", slug=f"Org/{name}")
    state.branches = {"main": SHA_MAIN, "beta": SHA_BETA}
    if stable:
        state.branches["stable"] = SHA_STABLE
    state.versions = dict(versions)
    state.labels = {"promotion"}
    state.contains = {("main", "beta"): False, ("beta", "stable"): False}
    state.ahead = {("main", "beta"): 0, ("beta", "stable"): 0}
    state.drift = {("beta", "main"): 0}
    state.runs = {"beta": Run(1, "completed", "success", SHA_BETA, "https://run/beta")}
    return state


def make_state(main="0.8.0", beta="0.8.0", apps_main="0.8.0", apps_beta="0.8.0", stable=False, apps_stable=False, cdn=()):
    state = State(
        tactility=repo("tactility", "Tactility", {"main": main, "beta": beta}, stable),
        apps=repo("apps", "TactilityApps", {"main": apps_main, "beta": apps_beta}, apps_stable),
    )
    state.cdn = {path: True for path in cdn}
    return state


def pr(number, head, base, state="OPEN", mergeable="MERGEABLE", merge_state="CLEAN", files=()):
    return PullRequest(number, f"PR {number}", head, base, state, f"https://pr/{number}", head_oid="d" * 40,
                       mergeable=mergeable, merge_state=merge_state, checks=Checks(passed=3), files=tuple(files))


def step(result, step_id):
    return next(item for item in result.steps if item.id == step_id)


def all_commands(result):
    actions = [action for item in result.steps for action in item.actions] + [action for finding in result.findings for action in finding.actions]
    return [command for action in actions for command in action.commands]


class ReleaseCycleTest(unittest.TestCase):
    def test_beta_with_main_on_same_version(self):
        state = make_state()
        state.tactility.ahead[("main", "beta")] = 5
        result = planner.plan(state)
        self.assertEqual(step(result, "t-promote").status, OPTIONAL)
        self.assertEqual(step(result, "t-bump").status, READY)
        self.assertEqual(step(result, "t-stable").status, BLOCKED)
        self.assertEqual(result.steps[result.current].id, "t-promote")
        bump = step(result, "t-bump")
        self.assertEqual(bump.title, "Move main to 0.9.0 or 1.0.0")
        self.assertEqual([action.button for action in bump.actions], ["Open pull request for 0.9.0", "Open pull request for 1.0.0"])

    def test_major_version_bump_from_one(self):
        state = make_state(main="1.2.0", beta="1.2.0", apps_main="1.2.0", apps_beta="1.2.0")
        bump = step(planner.plan(state), "t-bump")
        self.assertEqual([action.button for action in bump.actions], ["Open pull request for 1.3.0", "Open pull request for 2.0.0"])

    def test_tool_pull_request_for_the_major_version_is_found(self):
        state = make_state()
        state.tactility.open_prs = [PullRequest(901, "Version 1.0.0", "bump/version-1.0.0", "main", "OPEN", "https://pr/901")]
        bump = step(planner.plan(state), "t-bump")
        self.assertEqual(bump.pr.number, 901)

    def test_version_bump_from_another_pull_request(self):
        state = make_state()
        state.tactility.open_prs = [pr(829, "feature", "main", files=["version.txt", "x.cpp"])]
        bump = step(planner.plan(state), "t-bump")
        self.assertEqual(bump.status, WAITING)
        self.assertEqual(bump.pr.number, 829)
        self.assertEqual(bump.actions, [])

    def test_first_stable_release_creates_the_branch(self):
        state = make_state(main="0.9.0")
        result = planner.plan(state)
        release = step(result, "t-stable")
        self.assertEqual(release.status, READY)
        self.assertEqual(release.actions[0].commands[0].argv[:4], ["gh", "api", "-X", "POST"])
        self.assertIn(f"sha={SHA_BETA}", release.actions[0].commands[0].argv)
        self.assertEqual(step(result, "t-promote").status, DONE)

    def test_later_stable_release_opens_a_promotion_pull_request(self):
        state = make_state(main="0.9.0", stable=True)
        release = step(planner.plan(state), "t-stable")
        argv = release.actions[0].commands[0].argv
        self.assertEqual(argv[:3], ["gh", "pr", "create"])
        self.assertEqual(argv[argv.index("--base") + 1], "stable")
        self.assertEqual(argv[argv.index("--head") + 1], "beta")
        self.assertEqual(argv[argv.index("--label") + 1], "promotion")

    def test_promotion_pull_request_merges_with_a_merge_commit(self):
        state = make_state(main="0.9.0", stable=True)
        state.tactility.open_prs = [pr(831, "beta", "stable")]
        release = step(planner.plan(state), "t-stable")
        self.assertEqual(release.status, WAITING)
        argv = release.actions[0].commands[0].argv
        self.assertEqual(argv[:4], ["gh", "pr", "merge", "831"])
        self.assertIn("--merge", argv)

    def test_blocked_pull_request_can_not_be_merged(self):
        state = make_state(main="0.9.0", stable=True)
        state.tactility.open_prs = [pr(831, "beta", "stable", merge_state="BLOCKED")]
        self.assertEqual(step(planner.plan(state), "t-stable").actions, [])

    def test_waiting_for_the_tag(self):
        state = make_state(main="0.9.0", stable=True)
        state.tactility.contains[("beta", "stable")] = True
        self.assertEqual(step(planner.plan(state), "t-stable").status, WAITING)

    def test_apps_stable_after_the_tag(self):
        state = make_state(main="0.9.0", stable=True, cdn=["sdk/0.8.0/index.json"])
        state.tactility.tags = {"v0.8.0"}
        result = planner.plan(state)
        self.assertEqual(step(result, "t-stable").status, DONE)
        apps = step(result, "a-stable")
        self.assertEqual(apps.status, READY)
        self.assertEqual(apps.actions[0].repo.name, "TactilityApps")
        self.assertEqual(step(result, "t-approve").status, BLOCKED)
        self.assertEqual(step(result, "t-next").status, READY)

    def apps_stable_state(self, build_after_sdk):
        state = make_state(main="0.9.0", stable=True, apps_stable=True, cdn=["sdk/0.8.0/index.json", "sdk/0.8.0-beta.json"])
        state.tactility.tags = {"v0.8.0"}
        published = datetime(2026, 12, 11, 21, 53, tzinfo=timezone.utc)
        state.cdn_modified["sdk/0.8.0-beta.json"] = published
        started = published + timedelta(minutes=5 if build_after_sdk else -5)
        state.apps.runs["beta"] = Run(5, "completed", "success", SHA_BETA, "https://run/5", started)
        return state

    def test_apps_beta_built_before_the_newest_beta_sdk_is_re_run_first(self):
        apps = step(planner.plan(self.apps_stable_state(build_after_sdk=False)), "a-stable")
        self.assertEqual(apps.status, READY)
        self.assertEqual([action.commands[0].argv for action in apps.actions], [["gh", "run", "rerun", "5", "--repo", "Org/TactilityApps"]])
        self.assertIn(False, [ok for ok, _ in apps.checks])

    def test_apps_beta_built_after_the_newest_beta_sdk_can_be_promoted(self):
        apps = step(planner.plan(self.apps_stable_state(build_after_sdk=True)), "a-stable")
        self.assertEqual(apps.status, READY)
        self.assertEqual(apps.actions[0].commands[0].argv[:3], ["gh", "pr", "create"])
        self.assertIn((True, "Build of apps beta passed against the newest 0.8.0 beta SDK"), apps.checks)

    def test_open_apps_promotion_offers_the_re_run_before_the_merge(self):
        state = self.apps_stable_state(build_after_sdk=False)
        state.apps.open_prs = [pr(77, "beta", "stable")]
        apps = step(planner.plan(state), "a-stable")
        self.assertEqual([action.commands[0].argv[:3] for action in apps.actions], [["gh", "run", "rerun"], ["gh", "pr", "merge"]])

    def test_apps_beta_build_running(self):
        state = self.apps_stable_state(build_after_sdk=True)
        state.apps.runs["beta"].status = "in_progress"
        apps = step(planner.plan(state), "a-stable")
        self.assertEqual(apps.status, WAITING)
        self.assertEqual(apps.actions, [])

    def test_approve_once_the_catalog_exists(self):
        state = make_state(main="0.9.0", stable=True, apps_stable=True, cdn=["sdk/0.8.0/index.json", "apps/stable/0.8/apps.json"])
        state.tactility.tags = {"v0.8.0"}
        state.apps.contains[("beta", "stable")] = True
        state.stable_run = Run(7, "waiting", "", SHA_STABLE, "https://run/7")
        state.pending_environments = [(42, "stable")]
        result = planner.plan(state)
        self.assertEqual(step(result, "a-stable").status, DONE)
        approve = step(result, "t-approve")
        self.assertEqual(approve.status, READY)
        self.assertIn("environment_ids[]=42", approve.actions[0].commands[0].argv)

    def test_after_the_release(self):
        state = make_state(main="0.9.0", stable=True, apps_stable=True, cdn=["sdk/0.8.0/index.json", "apps/stable/0.8/apps.json", "sdk/0.9.0-dev/index.json"])
        state.tactility.tags = {"v0.8.0"}
        state.releases = {"v0.8.0": True}
        state.apps.contains[("beta", "stable")] = True
        result = planner.plan(state)
        self.assertEqual(step(result, "t-approve").status, DONE)
        sdk = step(result, "a-sdk")
        self.assertEqual(sdk.status, READY)
        self.assertEqual(sdk.actions[0].commands[0].argv[-1], "origin/main")
        self.assertEqual(result.stage, "0.8.0 released")
        self.assertEqual(step(result, "docs").status, READY)
        self.assertEqual(result.steps[result.current].id, "a-sdk")

    def test_squash_merge_of_version_bump_sets_the_subject(self):
        state = make_state()
        state.tactility.open_prs = [PullRequest(850, "Version 0.9.0", "bump/version-0.9.0", "main", "OPEN", "https://pr/850",
                                                mergeable="MERGEABLE", merge_state="CLEAN")]
        argv = step(planner.plan(state), "t-bump").actions[0].commands[0].argv
        self.assertEqual(argv[argv.index("--squash") + 1:], ["--subject", "Version 0.9.0 (#850)"])

    def test_main_commit_that_skips_ci_is_an_error(self):
        state = make_state(main="0.9.0")
        state.tactility.subjects = {"main": "Version 0.9.0 [no ci] (#850)"}
        state.tactility.runs["main"] = Run(2, "completed", "success", "e" * 40, "https://run/main")
        texts = [finding.text for finding in planner.plan(state).findings if finding.level == "error"]
        self.assertTrue(any("Tactility main" in text and "skips CI" in text for text in texts))
        state.tactility.runs["main"] = Run(3, "completed", "success", SHA_MAIN, "https://run/main")
        texts = [finding.text for finding in planner.plan(state).findings]
        self.assertFalse(any("skips CI" in text for text in texts))

    def test_apps_main_on_an_unpublished_sdk_is_an_error(self):
        state = make_state(main="0.9.0", apps_main="0.9.0", stable=True, apps_stable=True, cdn=["sdk/0.8.0/index.json", "apps/stable/0.8/apps.json"])
        state.tactility.tags = {"v0.8.0"}
        result = planner.plan(state)
        self.assertEqual(step(result, "a-sdk").status, BLOCKED)
        self.assertTrue(any("0.9.0-dev SDK isn't on the CDN" in finding.text for finding in result.findings))
        state.cdn["sdk/0.9.0-dev/index.json"] = True
        result = planner.plan(state)
        self.assertEqual(step(result, "a-sdk").status, DONE)
        self.assertFalse(any("0.9.0-dev SDK" in finding.text for finding in result.findings))

    def test_apps_main_moves_to_the_next_sdk_before_the_release(self):
        state = make_state(main="0.9.0", stable=True, cdn=["sdk/0.9.0-dev/index.json"])
        result = planner.plan(state)
        ids = [item.id for item in result.steps]
        self.assertEqual(ids[ids.index("t-bump"):ids.index("t-stable") + 1], ["t-bump", "a-sdk", "a-develop", "t-stable"])
        self.assertEqual(step(result, "a-sdk").status, READY)
        self.assertEqual(step(result, "a-develop").status, BLOCKED)

    def develop_state(self, catalog, build_after_sdk, conclusion="success"):
        sdk = "sdk/0.9.0-dev/index.json"
        state = make_state(main="0.9.0", apps_main="0.9.0", stable=True, cdn=[sdk] + (["apps/develop/0.9/apps.json"] if catalog else []))
        published = datetime(2026, 12, 11, 21, 53, tzinfo=timezone.utc)
        state.cdn_modified[sdk] = published
        started = published + timedelta(minutes=5 if build_after_sdk else -5)
        state.apps.runs["main"] = Run(6, "completed", conclusion, SHA_MAIN, "https://run/6", started)
        return state

    def test_develop_catalog_is_published(self):
        result = planner.plan(self.develop_state(catalog=True, build_after_sdk=True))
        self.assertEqual(step(result, "a-develop").status, DONE)
        self.assertFalse(any("apps main" in finding.text for finding in result.findings))

    def test_develop_catalog_older_than_the_dev_sdk_offers_a_re_run(self):
        result = planner.plan(self.develop_state(catalog=True, build_after_sdk=False))
        self.assertEqual(step(result, "a-develop").status, DONE)
        finding = next(item for item in result.findings if "apps main" in item.text)
        self.assertEqual(finding.level, "warning")
        self.assertEqual(finding.actions[0].commands[0].argv, ["gh", "run", "rerun", "6", "--repo", "Org/TactilityApps"])

    def test_missing_develop_catalog_offers_a_re_run_of_a_failed_build(self):
        develop = step(planner.plan(self.develop_state(catalog=False, build_after_sdk=True, conclusion="failure")), "a-develop")
        self.assertEqual(develop.status, READY)
        self.assertEqual(develop.actions[0].commands[0].argv[:4], ["gh", "run", "rerun", "6"])

    def test_missing_develop_catalog_waits_for_a_running_build(self):
        state = self.develop_state(catalog=False, build_after_sdk=True)
        state.apps.runs["main"].status = "in_progress"
        develop = step(planner.plan(state), "a-develop")
        self.assertEqual(develop.status, WAITING)
        self.assertEqual(develop.actions, [])

    def test_promoting_apps_main_on_the_next_sdk_into_beta_is_an_error(self):
        state = make_state(main="0.9.0", apps_main="0.9.0")
        state.apps.open_prs = [pr(901, "main", "beta")]
        result = planner.plan(state)
        self.assertTrue(any(finding.level == "error" and "#901" in finding.text for finding in result.findings))
        self.assertEqual(step(result, "a-promote").status, DONE)
        self.assertEqual(step(result, "a-promote").actions, [])

    def test_docs_wait_for_the_tag_and_are_done_once_available(self):
        state = make_state(main="0.9.0")
        self.assertEqual(step(planner.plan(state), "docs").status, BLOCKED)
        state.tactility.tags = {"v0.8.0"}
        state.docs = {"v0.8.0": True}
        self.assertEqual(step(planner.plan(state), "docs").status, DONE)

    def test_released_without_bump_is_an_error(self):
        state = make_state()
        state.tactility.tags = {"v0.8.0"}
        result = planner.plan(state)
        self.assertTrue(any(finding.level == "error" and "every build" in finding.text for finding in result.findings))

    def test_promoting_the_next_version_into_beta_too_early_is_an_error(self):
        state = make_state(main="0.9.0")
        state.tactility.open_prs = [pr(900, "main", "beta")]
        result = planner.plan(state)
        self.assertTrue(any(finding.level == "error" and "#900" in finding.text for finding in result.findings))
        self.assertEqual(step(result, "t-promote").actions, [])


class DriftTest(unittest.TestCase):
    def test_merge_back_without_conflicts(self):
        state = make_state(main="0.9.0")
        state.tactility.drift[("beta", "main")] = 2
        state.tactility.conflicts[("beta", "main")] = ()
        finding = next(item for item in planner.plan(state).findings if "beta has 2 commits" in item.text)
        argv = finding.actions[0].commands[0].argv
        self.assertEqual(argv[argv.index("--head") + 1], "beta")
        self.assertEqual(argv[argv.index("--base") + 1], "main")

    def test_merge_back_with_conflicts_prepares_a_worktree(self):
        state = make_state(main="0.9.0")
        state.tactility.drift[("beta", "main")] = 2
        state.tactility.conflicts[("beta", "main")] = ("version.txt",)
        finding = next(item for item in planner.plan(state).findings if "beta has 2 commits" in item.text)
        commands = finding.actions[0].commands
        self.assertIn("worktree", commands[0].argv)
        self.assertIn("merge/beta-into-main", commands[0].argv)
        self.assertEqual(commands[1].ok_codes, (0, 1))

    def test_unresolved_conflicts(self):
        state = make_state(main="0.9.0")
        state.tactility.drift[("beta", "main")] = 2
        state.tactility.worktrees = [Worktree("/wt", "merge/beta-into-main", True, ("a.c",))]
        state.tactility.local_branches = {"merge/beta-into-main": "e" * 40}
        finding = next(item for item in planner.plan(state).findings if "beta has 2 commits" in item.text)
        self.assertEqual(finding.actions, [])
        self.assertIn("a.c", finding.text)

    def test_resolved_conflicts_commit_and_push(self):
        state = make_state(main="0.9.0")
        state.tactility.drift[("beta", "main")] = 2
        state.tactility.worktrees = [Worktree("/wt", "merge/beta-into-main", True, ())]
        state.tactility.local_branches = {"merge/beta-into-main": "e" * 40}
        finding = next(item for item in planner.plan(state).findings if "beta has 2 commits" in item.text)
        self.assertEqual([command.argv[3] for command in finding.actions[0].commands], ["commit", "push"])

    def test_open_merge_back_pull_request(self):
        state = make_state(main="0.9.0")
        state.tactility.drift[("beta", "main")] = 2
        state.tactility.open_prs = [pr(830, "merge/beta-into-main", "main")]
        finding = next(item for item in planner.plan(state).findings if "#830" in item.text)
        self.assertIn("--merge", finding.actions[0].commands[0].argv)

    def test_cleanup_after_merge(self):
        state = make_state(main="0.9.0")
        branch = "merge/beta-into-main"
        state.tactility.branches[branch] = "e" * 40
        state.tactility.local_branches = {branch: "e" * 40}
        state.tactility.worktrees = [Worktree("/wt", branch)]
        state.tactility.recent_prs = [pr(827, branch, "main", state="MERGED")]
        finding = next(item for item in planner.plan(state).findings if item.level == "cleanup")
        commands = [command.argv for command in finding.actions[0].commands]
        self.assertIn(["git", "-C", "/repos/Tactility", "push", "origin", "--delete", branch], commands)
        self.assertIn(["git", "-C", "/repos/Tactility", "worktree", "remove", "/wt"], commands)
        self.assertIn(["git", "-C", "/repos/Tactility", "branch", "-D", branch], commands)

    def test_no_cleanup_while_the_pull_request_is_open(self):
        state = make_state(main="0.9.0")
        branch = "merge/beta-into-main"
        state.tactility.branches[branch] = "e" * 40
        state.tactility.recent_prs = [pr(827, branch, "main", state="MERGED")]
        state.tactility.open_prs = [pr(830, branch, "main")]
        self.assertFalse(any(item.level == "cleanup" for item in planner.plan(state).findings))

    def test_squashed_promotion_is_reported(self):
        state = make_state()
        merged = pr(816, "main", "beta", state="MERGED")
        merged.head_in_base = False
        state.tactility.recent_prs = [merged]
        self.assertTrue(any("#816" in item.text and "merge commit" in item.text for item in planner.plan(state).findings))

    def test_missing_label_and_auto_delete(self):
        state = make_state()
        state.apps.labels = {"bug"}
        state.apps.delete_branch_on_merge = True
        texts = [item.text for item in planner.plan(state).findings]
        self.assertTrue(any("no promotion label" in value for value in texts))
        self.assertTrue(any("deletes head branches" in value for value in texts))


class SafetyTest(unittest.TestCase):
    def test_no_action_deletes_a_long_lived_branch_or_uses_delete_branch(self):
        state = make_state(main="0.9.0", stable=True)
        for name in ("merge/beta-into-main", "bump/version-0.9.0"):
            state.tactility.branches[name] = "e" * 40
            state.tactility.recent_prs.append(pr(1, name, "main", state="CLOSED"))
        state.tactility.open_prs = [pr(831, "beta", "stable")]
        state.tactility.drift[("beta", "main")] = 1
        state.tactility.conflicts[("beta", "main")] = ()
        for command in all_commands(planner.plan(state)):
            self.assertNotIn("--delete-branch", command.argv)
            if "--delete" in command.argv or "-D" in command.argv:
                self.assertFalse(set(command.argv) & {"main", "beta", "stable"}, command.argv)


class ParseTest(unittest.TestCase):
    def test_times(self):
        self.assertEqual(parse_time("2026-12-11T21:53:20Z"), datetime(2026, 12, 11, 21, 53, 20, tzinfo=timezone.utc))
        self.assertEqual(parse_http_time("Fri, 11 Dec 2026 21:53:20 GMT"), datetime(2026, 12, 11, 21, 53, 20, tzinfo=timezone.utc))
        self.assertIsNone(parse_time(""))
        self.assertIsNone(parse_http_time("nonsense"))

    def test_slug(self):
        self.assertEqual(parse_slug("git@github.com:TactilityProject/Tactility.git\n"), "TactilityProject/Tactility")
        self.assertEqual(parse_slug("https://github.com/TactilityProject/TactilityApps"), "TactilityProject/TactilityApps")

    def test_checks(self):
        checks = parse_checks([
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": ""},
            {"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"},
            {"__typename": "StatusContext", "state": "PENDING"},
        ])
        self.assertEqual((checks.passed, checks.pending, checks.failed), (1, 2, 1))

    def test_worktrees(self):
        output = "worktree /repo\nHEAD 1\nbranch refs/heads/main\n\nworktree /wt\nHEAD 2\nbranch refs/heads/merge/beta-into-main\n"
        worktrees = parse_worktrees(output)
        self.assertEqual([(item.path, item.branch) for item in worktrees], [("/repo", "main"), ("/wt", "merge/beta-into-main")])

    def test_merge_tree(self):
        self.assertEqual(parse_merge_tree("abc123\nversion.txt\nsrc/a.c\n"), ("version.txt", "src/a.c"))


class VersionErrorTest(unittest.TestCase):
    def test_missing_remote_branch_explains_with_help(self):
        state = make_state()
        del state.tactility.branches["beta"]
        state.tactility.versions.pop("beta")
        result = planner.plan(state)
        self.assertEqual(result.steps, [])
        finding = result.findings[0]
        self.assertEqual(finding.level, "error")
        self.assertIn("Org/Tactility has no beta branch", finding.text)
        self.assertIn("git remote set-branches origin '*'", finding.help)

    def test_missing_both_branches_uses_plural(self):
        state = make_state()
        state.tactility.branches = {}
        state.tactility.versions = {}
        self.assertIn("has no main and beta branches", planner.plan(state).findings[0].text)

    def test_unreadable_version_with_branches_present(self):
        state = make_state(beta="")
        finding = planner.plan(state).findings[0]
        self.assertIn("Can't read version.txt", finding.text)
        self.assertIn("git show origin/beta:version.txt", finding.help)


if __name__ == "__main__":
    unittest.main()
