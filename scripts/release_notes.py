#!/usr/bin/env python3
"""Validate the changelog or prepare a GitHub release body without publishing."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP_VERSION = json.loads((ROOT / "desktop/package.json").read_text())["version"]
from makeproject.changelog import parse_changelog, release_for_version


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=APP_VERSION, help="Release version (defaults to the app version)")
    parser.add_argument("--changelog", type=Path, default=ROOT / "CHANGELOG.md", help="Changelog source")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="Only validate history and the requested release")
    action.add_argument("--output", type=Path, help="Write release notes to this file instead of standard output")
    args = parser.parse_args(argv)
    try:
        entries = parse_changelog(args.changelog.read_text(encoding="utf-8"))
        release = release_for_version(args.version, entries)
        if args.check:
            print(f"Changelog valid for MakeProject {release.version} ({len(entries)} releases).")
        elif args.output:
            if args.output.resolve() == args.changelog.resolve():
                raise ValueError("The output file must not replace the changelog source.")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(release.as_markdown(), encoding="utf-8")
        else:
            print(release.as_markdown(), end="")
    except (OSError, ValueError) as exc:
        print(f"Release notes: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
