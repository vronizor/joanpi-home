import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import joanpi_deploy as jd


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class FakeRepo(jd.Repo):
    def __init__(self, *a, broken: set[str] = frozenset(), **kw):
        super().__init__(*a, **kw)
        self.broken = broken
        self.ups: list[str] = []

    def compose_up(self):
        self.ups.append(self.head())

    def verify(self):
        if (self.dir / "VERSION").read_text().strip() in self.broken:
            raise jd.DeployError("container app exited (1)")


class DeployTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "src"
        self.src.mkdir()
        git(self.src, "init", "-q", "-b", "main")
        git(self.src, "config", "user.email", "t@t")
        git(self.src, "config", "user.name", "t")
        self.commit("1", tag="v1.0")
        git(self.tmp, "clone", "-q", str(self.src), "home/app")
        self.state: dict = {}
        self.lines: list[str] = []

    def commit(self, ver: str, tag: str | None = None, files: dict | None = None):
        (self.src / "VERSION").write_text(ver + "\n")
        for name, text in (files or {}).items():
            path = self.src / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", ver)
        if tag:
            git(self.src, "tag", tag)

    def repo(self, **kw) -> FakeRepo:
        conf = {"dir": "app", "hold": kw.pop("hold", [])}
        if "track" in kw:
            conf["track"] = kw.pop("track")
        return FakeRepo("app", conf, home=self.tmp / "home", **kw)

    def running(self, repo) -> str:
        return (repo.dir / "VERSION").read_text().strip()

    def check(self, repo):
        jd.check(repo, self.state, self.lines.append)

    def test_versions(self):
        self.assertEqual(jd.newest_tag(["v1.9", "v1.10", "v2", "v3-rc1", "latest"]), "v2")
        self.assertEqual(jd.newest_tag(["v1.9", "v1.10"]), "v1.10")
        self.assertIsNone(jd.newest_tag(["nightly"]))

    def test_env_keys(self):
        text = "A=1\n# B=2\nexport C=3\n  D = 4\nnot a key\n"
        self.assertEqual(jd.env_keys(text), {"A", "C", "D"})

    def test_first_check_adopts_without_deploying(self):
        self.commit("2")
        repo = self.repo()
        git(repo.dir, "pull", "-q")
        self.check(repo)
        self.assertEqual(repo.ups, [])
        self.assertEqual(self.state["seen"], "v1.0")
        self.assertTrue(self.state["ref"].startswith("main@"))
        self.check(repo)
        self.assertEqual(repo.ups, [])

    def test_new_tag_deploys_untagged_push_does_not(self):
        repo = self.repo()
        self.check(repo)
        self.commit("2")
        self.check(repo)
        self.assertEqual(self.running(repo), "1")
        self.commit("3", tag="v1.1")
        self.check(repo)
        self.assertEqual(self.running(repo), "3")
        self.assertEqual(self.state["ref"], "v1.1")
        self.assertEqual(self.state["last"]["result"], "ok")
        self.assertFalse(jd.needs_attention(self.state))

    def test_untagged_commits_on_main_are_counted_until_tagged(self):
        repo = self.repo()
        self.check(repo)
        self.assertEqual(jd.untagged_count(self.state), 0)
        self.commit("2")
        self.commit("3")
        self.check(repo)
        self.assertEqual(jd.untagged_count(self.state), 2)
        self.assertEqual(self.state["untagged"]["tag"], "v1.0")
        self.assertEqual(self.state["untagged"]["subject"], "3")
        self.assertIn("2 commits since v1.0", jd.untagged_text(self.state))
        git(self.src, "tag", "-a", "v1.1", "-m", "release")
        self.check(repo)
        self.assertEqual(jd.untagged_count(self.state), 0)
        self.assertNotIn("untagged", self.state)

    def test_repo_with_no_tag_counts_every_commit(self):
        git(self.src, "tag", "-d", "v1.0")
        self.commit("2")
        repo = self.repo()
        self.check(repo)
        self.assertEqual(jd.untagged_count(self.state), 2)
        self.assertIn("no v* tag yet", jd.untagged_text(self.state))

    def test_github_name_from_remote(self):
        repo = self.repo()
        for url, want in [
            ("https://github.com/vronizor/telex", "vronizor/telex"),
            ("https://github.com/vronizor/telex.git", "vronizor/telex"),
            ("git@github.com:vronizor/lux-archive.git", "vronizor/lux-archive"),
            ("git@github-econ:vronizor/regularity-conditions.git", "vronizor/regularity-conditions"),
        ]:
            git(repo.dir, "remote", "set-url", "origin", url)
            self.assertEqual(repo.github(), want)

    def test_failed_release_rolls_back_and_is_not_retried(self):
        repo = self.repo(broken={"2"})
        self.check(repo)
        self.commit("2", tag="v1.1")
        self.check(repo)
        self.assertEqual(self.running(repo), "1")
        self.assertEqual(self.state["last"]["result"], "rolled-back")
        self.assertEqual(self.state["ref"], "v1.0")
        self.assertTrue(jd.needs_attention(self.state))
        ups = len(repo.ups)
        self.check(repo)
        self.assertEqual(len(repo.ups), ups)
        self.commit("3", tag="v1.2")
        self.check(repo)
        self.assertEqual(self.running(repo), "3")
        self.assertFalse(jd.needs_attention(self.state))

    def test_rollback_failure_is_down(self):
        repo = self.repo(broken={"1", "2"})
        self.check(repo)
        self.commit("2", tag="v1.1")
        self.check(repo)
        self.assertEqual(self.state["last"]["result"], "down")

    def test_hold_paths_wait_for_a_manual_deploy(self):
        repo = self.repo(hold=["migrations/"])
        self.check(repo)
        self.commit("2", tag="v1.1", files={"migrations/0002.py": "x"})
        self.check(repo)
        self.assertEqual(self.running(repo), "1")
        self.assertEqual(self.state["last"]["result"], "held")
        self.assertTrue(jd.needs_attention(self.state))
        jd.deploy(repo, self.state, "v1.1", force=True, log=self.lines.append)
        self.assertEqual(self.running(repo), "2")
        self.assertFalse(jd.needs_attention(self.state))

    def test_new_env_key_blocks(self):
        self.commit("1b", tag="v1.0.1", files={".env.example": "A=\n"})
        repo = self.repo()
        git(repo.dir, "pull", "-q")
        (repo.dir / ".env").write_text("A=1\n")
        self.check(repo)
        self.commit("2", tag="v1.1", files={".env.example": "A=\nNEW_KEY=\n# OPTIONAL=\n"})
        self.check(repo)
        self.assertEqual(self.state["last"]["result"], "blocked")
        self.assertIn("NEW_KEY", self.state["last"]["message"])
        self.assertNotIn("OPTIONAL", self.state["last"]["message"])
        (repo.dir / ".env").write_text("A=1\nNEW_KEY=2\n")
        jd.deploy(repo, self.state, "v1.1", force=True, log=self.lines.append)
        self.assertEqual(self.running(repo), "2")

    def test_local_edits_block(self):
        repo = self.repo()
        self.check(repo)
        (repo.dir / "VERSION").write_text("hand edit\n")
        self.commit("2", tag="v1.1")
        self.check(repo)
        self.assertEqual(self.state["last"]["result"], "blocked")
        self.assertEqual((repo.dir / "VERSION").read_text(), "hand edit\n")

    def test_manual_main_and_rollback_to_tag(self):
        repo = self.repo()
        self.check(repo)
        self.commit("2")
        jd.deploy(repo, self.state, "main", force=True, log=self.lines.append)
        self.assertEqual(self.running(repo), "2")
        self.assertTrue(self.state["ref"].startswith("main@"))
        jd.deploy(repo, self.state, "v1.0", force=True, log=self.lines.append)
        self.assertEqual(self.running(repo), "1")
        self.assertEqual(self.state["ref"], "v1.0")

    def test_track_main_deploys_every_push(self):
        repo = self.repo()
        self.check(repo)
        self.commit("2")
        jd.set_track(repo, self.state, "main", self.lines.append)
        self.assertEqual(self.running(repo), "2")
        self.assertEqual(self.state["track"], "main")
        self.assertEqual(self.state["following"], "main")
        self.commit("3")
        self.check(repo)
        self.assertEqual(self.running(repo), "3")
        self.assertTrue(self.state["ref"].startswith("main@"))
        self.assertNotIn("untagged", self.state)
        ups = len(repo.ups)
        self.check(repo)
        self.assertEqual(len(repo.ups), ups)

    def test_track_main_tries_a_broken_commit_once(self):
        repo = self.repo(broken={"2"})
        self.check(repo)
        jd.set_track(repo, self.state, "main", self.lines.append)
        self.commit("2")
        self.check(repo)
        self.assertEqual(self.running(repo), "1")
        self.assertEqual(self.state["last"]["result"], "rolled-back")
        self.assertTrue(jd.needs_attention(self.state, "main"))
        ups = len(repo.ups)
        self.check(repo)
        self.assertEqual(len(repo.ups), ups)
        self.commit("3")
        self.check(repo)
        self.assertEqual(self.running(repo), "3")
        self.assertFalse(jd.needs_attention(self.state, "main"))

    def test_track_main_respects_hold(self):
        repo = self.repo(hold=["migrations/"])
        self.check(repo)
        jd.set_track(repo, self.state, "main", self.lines.append)
        self.commit("2", files={"migrations/0002.py": "x"})
        self.check(repo)
        self.assertEqual(self.running(repo), "1")
        self.assertEqual(self.state["last"]["result"], "held")

    def test_back_to_tags_keeps_running_until_next_tag(self):
        repo = self.repo()
        self.check(repo)
        jd.set_track(repo, self.state, "main", self.lines.append)
        self.commit("2")
        self.check(repo)
        jd.set_track(repo, self.state, "tags", self.lines.append)
        self.assertNotIn("track", self.state)
        self.assertNotIn("following", self.state)
        self.commit("3")
        self.check(repo)
        self.assertEqual(self.running(repo), "2")
        self.assertEqual(jd.untagged_count(self.state), 2)
        git(self.src, "tag", "v1.1")
        self.check(repo)
        self.assertEqual(self.running(repo), "3")
        self.assertEqual(self.state["ref"], "v1.1")

    def test_track_in_config(self):
        repo = self.repo(track="main")
        self.check(repo)
        self.commit("2")
        self.check(repo)
        self.assertEqual(self.running(repo), "2")
        jd.set_track(repo, self.state, "tags", self.lines.append)
        self.assertEqual(self.state["track"], "tags")
        self.commit("3")
        self.check(repo)
        self.assertEqual(self.running(repo), "2")


if __name__ == "__main__":
    unittest.main()


class VerboseTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, jd, "VERBOSE", jd.VERBOSE)
        jd.VERBOSE = True
        self.cwd = Path(tempfile.mkdtemp())

    def capture(self, fn):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = fn()
        return result, buf.getvalue()

    def test_streamed_output_is_shown_and_returned(self):
        out, shown = self.capture(lambda: jd.run(["sh", "-c", "echo step one; echo step two >&2"], self.cwd, stream=True))
        self.assertIn("step one", out)
        self.assertIn("| step two", shown)
        self.assertIn("$ sh -c", shown)

    def test_streamed_failure_keeps_the_reason(self):
        with self.assertRaisesRegex(jd.DeployError, "error: image broke"):
            self.capture(lambda: jd.run(["sh", "-c", "echo building; echo 'error: image broke'; echo bye; exit 3"],
                                        self.cwd, stream=True))

    def test_streamed_timeout(self):
        with self.assertRaisesRegex(jd.DeployError, "timed out after 1s"):
            self.capture(lambda: jd.run(["sleep", "5"], self.cwd, timeout=1, stream=True))

    def test_quiet_by_default(self):
        jd.VERBOSE = False
        _, shown = self.capture(lambda: jd.run(["sh", "-c", "echo hi"], self.cwd, stream=True))
        self.assertEqual(shown, "")

    def test_flag_anywhere_in_argv(self):
        _, shown = self.capture(lambda: jd.main(["--help", "-v"]))
        self.assertTrue(jd.VERBOSE)
        self.assertIn("--verbose", shown)
