"""Runs the git commands of actions against temporary repositories. gh commands are left out."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from release_manager import actions
from release_manager.state import RepoState, Worktree


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def run_git_commands(action):
    for command in action.commands:
        if command.argv[:1] == ["gh"]:
            continue
        result = command.execute()
        if not result.ok:
            raise AssertionError(f"{command.display()} failed: {result.stderr}")


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(root / "data"), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        self.env.start()
        # shell.ENV is read at import: pass the identity through it as well
        from release_manager import shell
        self.shell_env = mock.patch.dict(shell.ENV, {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        self.shell_env.start()
        self.remote = root / "remote.git"
        git("init", "--bare", "-b", "main", str(self.remote), cwd=root)
        self.checkout = root / "Tactility"
        git("clone", str(self.remote), str(self.checkout), cwd=root)
        (self.checkout / "version.txt").write_text("0.8.0\n")
        git("add", ".", cwd=self.checkout)
        git("commit", "-m", "init", cwd=self.checkout)
        git("push", "origin", "main", cwd=self.checkout)
        git("push", "origin", "main:beta", cwd=self.checkout)
        git("fetch", "origin", cwd=self.checkout)
        self.repo = RepoState("tactility", "Tactility", str(self.checkout), slug="Org/Tactility")

    def tearDown(self):
        self.shell_env.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_bump_leaves_the_checkout_alone(self):
        action = actions.bump_pr(self.repo, "bump/version-0.9.0", "version.txt", "0.9.0", "Version 0.9.0", skip_ci=True)
        run_git_commands(action)
        self.assertEqual(git("show", "bump/version-0.9.0:version.txt", cwd=self.remote), "0.9.0\n")
        self.assertEqual(git("log", "-1", "--format=%s", "bump/version-0.9.0", cwd=self.remote).strip(), "Version 0.9.0 [no ci]")
        self.assertEqual((self.checkout / "version.txt").read_text(), "0.8.0\n")
        self.assertEqual(git("rev-parse", "--abbrev-ref", "HEAD", cwd=self.checkout).strip(), "main")

    def test_sdk_bump_keeps_other_properties(self):
        (self.checkout / "tactility.properties").write_text("# comment\nsdk.version=0.8.0\nother=1\n")
        git("add", ".", cwd=self.checkout)
        git("commit", "-m", "properties", cwd=self.checkout)
        git("push", "origin", "main", cwd=self.checkout)
        git("fetch", "origin", cwd=self.checkout)
        run_git_commands(actions.bump_pr(self.repo, "bump/sdk-0.9.0", "tactility.properties", "0.9.0", "SDK 0.9.0"))
        self.assertEqual(git("show", "bump/sdk-0.9.0:tactility.properties", cwd=self.remote), "# comment\nsdk.version=0.9.0\nother=1\n")

    def test_conflicting_merge_back_and_cleanup(self):
        git("checkout", "-q", "beta", cwd=self.checkout)
        (self.checkout / "a.txt").write_text("beta\n")
        git("add", ".", cwd=self.checkout)
        git("commit", "-m", "fix on beta", cwd=self.checkout)
        git("push", "origin", "beta", cwd=self.checkout)
        git("checkout", "-q", "main", cwd=self.checkout)
        (self.checkout / "a.txt").write_text("main\n")
        git("add", ".", cwd=self.checkout)
        git("commit", "-m", "change on main", cwd=self.checkout)
        git("push", "origin", "main", cwd=self.checkout)
        git("fetch", "origin", cwd=self.checkout)

        prepare = actions.prepare_merge_branch(self.repo, "beta", "main", ("a.txt",))
        run_git_commands(prepare)
        worktree_path = prepare.commands[0].argv[-2]
        self.assertIn("a.txt", git("diff", "--name-only", "--diff-filter=U", cwd=worktree_path))

        Path(worktree_path, "a.txt").write_text("both\n")
        git("add", "a.txt", cwd=worktree_path)
        worktree = Worktree(worktree_path, "merge/beta-into-main", True, ())
        run_git_commands(actions.finish_merge_branch(self.repo, worktree, commit=True))
        parents = git("rev-list", "--parents", "-n", "1", "merge/beta-into-main", cwd=self.remote).split()
        self.assertEqual(len(parents), 3, "the merge-back is a merge commit")

        run_git_commands(actions.cleanup(self.repo, "merge/beta-into-main", remote=True, local=True, worktree=worktree))
        self.assertFalse(Path(worktree_path).exists())
        self.assertEqual(git("branch", "--list", "merge/*", cwd=self.checkout).strip(), "")
        self.assertEqual(git("branch", "--list", "merge/*", cwd=self.remote).strip(), "")
        self.assertIn("beta", git("branch", "--list", cwd=self.remote))


if __name__ == "__main__":
    unittest.main()
