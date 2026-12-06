"""The pre-push lineage guard refuses a push whose commits reach a root other than the
public one. Each case runs in an isolated repository whose public root is its first
commit and whose private lineage is an unrelated orphan branch."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "lineage_guard.py"
ZERO = "0" * 40


class LineageGuard(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        home = base / "home"
        home.mkdir()
        # Built key by key: no inherited GIT_* variable or credential reaches the fixture.
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / "config"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        }
        self.repo = base / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.assertEqual(self.git("rev-parse", "--show-toplevel"), str(self.repo.resolve()))
        self.assertTrue(Path(self.git("rev-parse", "--absolute-git-dir")).is_relative_to(self.repo.resolve()))
        self.public_root = self.commit("public root")
        self.public_tip = self.commit("public work")
        self.git("checkout", "-q", "--orphan", "private")
        self.private_root = self.commit("private root")
        self.private_tip = self.commit("private work")
        self.git("checkout", "-q", "main")

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def guard(self, *lines, root=None):
        refs = "".join(f"{line}\n" for line in lines)
        return subprocess.run(["python3", str(GUARD), root or self.public_root], cwd=self.repo, env=self.env,
                              input=refs, capture_output=True, text=True, timeout=30)

    def test_a_push_on_the_public_lineage_passes(self):
        result = self.guard(f"refs/heads/main {self.public_tip} refs/heads/main {ZERO}")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_private_lineage_ref_is_refused_and_named(self):
        result = self.guard(f"refs/heads/main {self.public_tip} refs/heads/main {ZERO}",
                            f"refs/heads/private {self.private_tip} refs/heads/topic {ZERO}")
        self.assertEqual(result.returncode, 1)
        self.assertIn("refs/heads/private", result.stderr)
        self.assertIn(self.private_root, result.stderr)
        self.assertNotIn("refs/heads/main reaches", result.stderr)
        self.assertIn("git rebase --onto main", result.stderr)

    def test_a_merge_of_both_lineages_is_refused(self):
        self.git("merge", "-q", "--allow-unrelated-histories", "-m", "merge", "private")
        merged = self.git("rev-parse", "HEAD")
        result = self.guard(f"refs/heads/main {merged} refs/heads/main {self.public_tip}")
        self.assertEqual(result.returncode, 1)
        self.assertIn(self.private_root, result.stderr)

    def test_a_replace_graft_does_not_hide_the_private_root(self):
        # A push sends the original objects, so a graft that makes the private root look
        # descended from the public tip must not make the guard pass.
        self.git("replace", "--graft", self.private_root, self.public_tip)
        result = self.guard(f"refs/heads/private {self.private_tip} refs/heads/topic {ZERO}")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(self.private_root, result.stderr)

    def test_an_info_grafts_entry_does_not_hide_the_private_root(self):
        git_dir = Path(self.git("rev-parse", "--absolute-git-dir"))
        (git_dir / "info").mkdir(exist_ok=True)
        (git_dir / "info" / "grafts").write_text(f"{self.private_root} {self.public_tip}\n")
        result = self.guard(f"refs/heads/private {self.private_tip} refs/heads/topic {ZERO}")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(self.private_root, result.stderr)

    def test_a_ref_to_a_tree_is_an_error_not_a_pass(self):
        tree = self.git("rev-parse", "private^{tree}")
        result = self.guard(f"refs/tags/snapshot {tree} refs/tags/snapshot {ZERO}")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("refs/tags/snapshot", result.stderr)

    def test_a_deletion_passes(self):
        result = self.guard(f"(delete) {ZERO} refs/heads/topic {self.private_tip}")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_empty_push_passes(self):
        self.assertEqual(self.guard().returncode, 0)

    def test_a_malformed_line_is_refused(self):
        result = self.guard("refs/heads/main not-an-object refs/heads/main")
        self.assertEqual(result.returncode, 2)
        self.assertIn("malformed", result.stderr)

    def test_a_three_field_line_is_refused(self):
        result = self.guard(f"refs/heads/main {self.public_tip} refs/heads/main")
        self.assertEqual(result.returncode, 2)

    def test_an_unreadable_object_is_an_error_not_a_pass(self):
        result = self.guard(f"refs/heads/main {'e' * 40} refs/heads/main {ZERO}")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot list the roots", result.stderr)

    def test_a_root_other_than_the_configured_one_is_refused(self):
        result = self.guard(f"refs/heads/main {self.public_tip} refs/heads/main {ZERO}", root="f" * 40)
        self.assertEqual(result.returncode, 1)
        self.assertIn(self.public_root, result.stderr)

    def test_a_bad_public_root_argument_is_a_usage_error(self):
        result = subprocess.run(["python3", str(GUARD), "main"], cwd=self.repo, env=self.env,
                                input="", capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage", result.stderr)


if __name__ == "__main__":
    unittest.main()
