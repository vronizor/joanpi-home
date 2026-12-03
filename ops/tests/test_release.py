import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import joanpi_release as jr

ZERO = "0" * 40


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class BumpTest(unittest.TestCase):
    def test_release_bumps_last_part_keeping_length(self):
        self.assertEqual(jr.next_tag("v1.4", "release"), "v1.5")
        self.assertEqual(jr.next_tag("v1.4.1", "release"), "v1.4.2")
        self.assertEqual(jr.next_tag("v2", "release"), "v3")
        self.assertEqual(jr.next_tag("v1.9", "release"), "v1.10")

    def test_minor_bumps_second_and_resets_rest(self):
        self.assertEqual(jr.next_tag("v1.4", "minor"), "v1.5")
        self.assertEqual(jr.next_tag("v1.4.1", "minor"), "v1.5.0")
        self.assertEqual(jr.next_tag("v2", "minor"), "v2.1")

    def test_major_bumps_first_and_resets_rest(self):
        self.assertEqual(jr.next_tag("v1.4", "major"), "v2.0")
        self.assertEqual(jr.next_tag("v1.4.1", "major"), "v2.0.0")
        self.assertEqual(jr.next_tag("v2", "major"), "v3")

    def test_no_tag_yet(self):
        for level in jr.LEVELS:
            self.assertEqual(jr.next_tag(None, level), "v0.1.0")

    def test_unknown_level(self):
        with self.assertRaises(ValueError):
            jr.next_tag("v1", "patch")

    def test_newest_is_numeric_and_ignores_other_tags(self):
        self.assertEqual(jr.newest_tag(["v1.9", "v1.10", "v1.5-rc1", "latest"]), "v1.10")
        self.assertEqual(jr.newest_tag(["v2", "v1.99"]), "v2")
        self.assertIsNone(jr.newest_tag(["nightly"]))


class MarkerTest(unittest.TestCase):
    def test_markers(self):
        self.assertEqual(jr.marker("Fix the chart [release]"), "release")
        self.assertEqual(jr.marker("New page [release minor]"), "minor")
        self.assertEqual(jr.marker("Rewrite\n\nBody text [Release Major]"), "major")
        self.assertIsNone(jr.marker("Fix the chart"))
        self.assertIsNone(jr.marker("[released] and [release patch] and [release-minor]"))

    def test_strongest_wins(self):
        self.assertEqual(jr.strongest(["release", None, "minor"]), "minor")
        self.assertEqual(jr.strongest([None, "major", "release"]), "major")
        self.assertIsNone(jr.strongest([None, None]))

    def test_marker_stripped_from_notes(self):
        self.assertEqual(jr.strip_marker("Fix the chart [release]"), "Fix the chart")
        self.assertEqual(jr.strip_marker("[release minor] New page"), "New page")


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        git(self.dir, "init", "-q", "-b", "main")
        git(self.dir, "config", "user.email", "t@t")
        git(self.dir, "config", "user.name", "t")

    def commit(self, message: str, tag: str | None = None) -> str:
        n = len(list(self.dir.glob("f*")))
        (self.dir / f"f{n}").write_text(message)
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-q", "-m", message)
        if tag:
            git(self.dir, "tag", tag)
        return git(self.dir, "rev-parse", "HEAD")

    def plan(self, after, before=None, bump=None):
        return jr.plan(after, before, bump, self.dir)

    def test_no_marker_does_nothing(self):
        before = self.commit("one", tag="v1.4")
        after = self.commit("two")
        result = self.plan(after, before)
        self.assertEqual(result["tag"], "")
        self.assertIn("no [release] marker", result["reason"])

    def test_marker_in_any_pushed_commit(self):
        before = self.commit("one", tag="v1.4")
        self.commit("two [release minor]")
        self.commit("three [release]")
        after = self.commit("four")
        result = self.plan(after, before)
        self.assertEqual((result["tag"], result["previous"], result["sha"]), ("v1.5", "v1.4", after))

    def test_marker_before_the_push_is_not_reused(self):
        self.commit("one", tag="v1.4")
        before = self.commit("two [release]")
        after = self.commit("three")
        self.assertEqual(self.plan(after, before)["tag"], "")

    def test_unknown_before_scans_only_the_head(self):
        self.commit("one [release]", tag="v1.4")
        self.commit("two [release]")
        after = self.commit("three")
        self.assertEqual(self.plan(after, ZERO)["tag"], "")
        self.assertEqual(self.plan(after, "f" * 40)["tag"], "")
        head = self.commit("four [release major]")
        self.assertEqual(self.plan(head, ZERO)["tag"], "v2.0")

    def test_first_release(self):
        before = self.commit("one")
        after = self.commit("two [release]")
        self.assertEqual(self.plan(after, before)["tag"], "v0.1.0")

    def test_head_already_tagged_is_skipped(self):
        before = self.commit("one", tag="v1.4")
        after = self.commit("two [release]", tag="v1.5")
        result = self.plan(after, before)
        self.assertEqual(result["tag"], "")
        self.assertIn("already tagged v1.5", result["reason"])

    def test_bump_from_newest_not_nearest(self):
        before = self.commit("one", tag="v1.9")
        git(self.dir, "tag", "v1.10")
        git(self.dir, "tag", "v1.11-rc1")
        after = self.commit("two [release]")
        self.assertEqual(self.plan(after, before)["tag"], "v1.11")

    def test_dry_run_bump_ignores_markers(self):
        self.commit("one", tag="v1.4.1")
        after = self.commit("two")
        self.assertEqual(self.plan(after, bump="release")["tag"], "v1.4.2")
        self.assertEqual(self.plan(after, bump="minor")["tag"], "v1.5.0")

    def test_dry_run_on_tagged_head_still_plans_and_says_so(self):
        after = self.commit("one", tag="v1.4")
        result = self.plan(after, bump="release")
        self.assertEqual(result["tag"], "v1.5")
        self.assertIn("a real push would skip", result["reason"])

    def test_notes_list_subjects_since_previous_tag(self):
        self.commit("old", tag="v1.4")
        self.commit("Fix the chart")
        after = self.commit("New page [release]")
        text = jr.notes("v1.4", after, self.dir)
        self.assertTrue(text.startswith("Changes since v1.4:"))
        self.assertIn("- New page (", text)
        self.assertIn("- Fix the chart (", text)
        self.assertNotIn("old", text)
        self.assertNotIn("[release]", text)

    def test_main_writes_outputs_and_notes(self):
        before = self.commit("one", tag="v1.4")
        after = self.commit("two [release]")
        out = self.dir / "out"
        notes = self.dir / "notes.md"
        os.environ["GITHUB_OUTPUT"] = str(out)
        self.addCleanup(os.environ.pop, "GITHUB_OUTPUT")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = jr.main(["plan", "--after", after, "--before", before, "--notes", str(notes), "--repo", str(self.dir)])
        self.assertEqual(code, 0)
        self.assertIn("release v1.5", buf.getvalue())
        self.assertEqual(out.read_text(), f"tag=v1.5\nprevious=v1.4\nsha={after}\n")
        self.assertIn("- two (", notes.read_text())


if __name__ == "__main__":
    unittest.main()
