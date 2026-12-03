#!/usr/bin/env python3
"""Work out the next release tag for a push, for .github/workflows/release.yml.

  joanpi_release.py plan --after SHA [--before SHA] [--bump release|minor|major] [--notes FILE]

Push (no --bump): commits before..after are scanned for [release], [release minor]
or [release major]; without one there is nothing to release.
With --bump (the dry-run button): that bump is planned whatever the messages say.

Prints what it decided and writes tag, previous and sha to $GITHUB_OUTPUT; tag is
empty when there is nothing to release. Standard library only.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

TAG_RE = re.compile(r"^v(\d+(?:\.\d+)*)$")
MARKER_RE = re.compile(r"\[release(?:[ \t]+(minor|major))?\]", re.I)
LEVELS = ("release", "minor", "major")
FIRST_TAG = "v0.1.0"
NOTES_MAX = 100


def version(tag: str | None) -> tuple[int, ...] | None:
    m = TAG_RE.match(tag or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newest_tag(names) -> str | None:
    return max((t for t in names if version(t)), key=version, default=None)


def marker(message: str) -> str | None:
    found = [(m.group(1) or "release").lower() for m in MARKER_RE.finditer(message)]
    return strongest(found)


def strongest(levels) -> str | None:
    return max((l for l in levels if l), key=LEVELS.index, default=None)


def next_tag(newest: str | None, level: str) -> str:
    if level not in LEVELS:
        raise ValueError(f"unknown bump {level!r}; use one of {', '.join(LEVELS)}")
    current = version(newest)
    if current is None:
        return FIRST_TAG
    parts = list(current)
    if level == "release":
        parts[-1] += 1
    elif level == "minor":
        parts += [0] * (2 - len(parts))
        parts[1:] = [parts[1] + 1] + [0] * (len(parts) - 2)
    else:
        parts = [parts[0] + 1] + [0] * (len(parts) - 1)
    return "v" + ".".join(map(str, parts))


def strip_marker(subject: str) -> str:
    return re.sub(r"\s{2,}", " ", MARKER_RE.sub("", subject)).strip() or subject.strip()


def git(*args: str, cwd: Path) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout


def is_commit(sha: str | None, cwd: Path) -> bool:
    if not sha or set(sha) == {"0"}:
        return False
    try:
        git("cat-file", "-e", f"{sha}^{{commit}}", cwd=cwd)
        return True
    except RuntimeError:
        return False


def pushed_messages(before: str | None, after: str, cwd: Path) -> list[str]:
    """Every commit in the push; just the head when before is unknown (new branch, force push)."""
    span = [f"{before}..{after}"] if is_commit(before, cwd) else ["-1", after]
    out = git("log", "--format=%B%x1e", *span, cwd=cwd)
    return [m.strip() for m in out.split("\x1e") if m.strip()]


def version_tags(cwd: Path, points_at: str | None = None) -> list[str]:
    args = ["tag", "-l", "v*"] + (["--points-at", points_at] if points_at else [])
    return [t for t in git(*args, cwd=cwd).split() if version(t)]


def notes(previous: str | None, after: str, cwd: Path) -> str:
    span = f"{previous}..{after}" if previous else after
    subjects = git("log", "--no-merges", "--format=%h%x09%s", span, cwd=cwd).splitlines()
    lines = [f"- {strip_marker(s)} ({h})" for h, _, s in (l.partition("\t") for l in subjects[:NOTES_MAX])]
    if len(subjects) > NOTES_MAX:
        lines.append(f"- … and {len(subjects) - NOTES_MAX} earlier commits")
    head = f"Changes since {previous}:" if previous else "First release."
    return head + "\n\n" + ("\n".join(lines) or "- (no new commits)") + "\n"


def plan(after: str, before: str | None, bump: str | None, cwd: Path) -> dict:
    after = git("rev-parse", "--verify", f"{after}^{{commit}}", cwd=cwd).strip()
    result = {"tag": "", "previous": "", "sha": after, "reason": ""}
    if bump:
        level = bump
    else:
        messages = pushed_messages(before, after, cwd)
        level = strongest(marker(m) for m in messages)
        if not level:
            n = len(messages)
            result["reason"] = f"no [release] marker in the {n} pushed commit{'s' if n != 1 else ''}"
            return result
    already = f"{after[:7]} is already tagged {newest_tag(tagged)}" if (tagged := version_tags(cwd, points_at=after)) else ""
    if already and not bump:
        result["reason"] = already
        return result
    previous = newest_tag(version_tags(cwd))
    tag = next_tag(previous, level)
    if tag in version_tags(cwd):
        raise RuntimeError(f"{tag} already exists but isn't the newest tag; tag by hand")
    reason = f"[{level}] bumps {previous or 'no tag yet'} to {tag}"
    if already:
        reason += f" ({already}: a real push would skip it)"
    result.update(tag=tag, previous=previous or "", level=level, reason=reason)
    return result


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--after", required=True)
    pl.add_argument("--before")
    pl.add_argument("--bump", choices=LEVELS)
    pl.add_argument("--notes", type=Path)
    pl.add_argument("--repo", type=Path, default=Path.cwd())
    args = p.parse_args(argv)
    try:
        result = plan(args.after, args.before, args.bump, args.repo)
        if result["tag"] and args.notes:
            args.notes.write_text(notes(result["previous"] or None, result["sha"], args.repo))
    except (RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"{'release ' + result['tag'] if result['tag'] else 'nothing to release'}: {result['reason']}")
    if out := os.environ.get("GITHUB_OUTPUT"):
        with open(out, "a") as f:
            for key in ("tag", "previous", "sha"):
                f.write(f"{key}={result[key]}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
