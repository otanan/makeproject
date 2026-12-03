"""Read the same versioned release notes used by the app and release builds."""

from dataclasses import dataclass
from datetime import date as calendar_date
from pathlib import Path
import re

from packaging.version import InvalidVersion, Version


_RELEASE_HEADING = re.compile(r"^## \[([^\]]+)\] - (\d{4}-\d{2}-\d{2})$")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class ReleaseNotes:
    version: str
    date: str
    markdown: str

    def as_markdown(self) -> str:
        """Return a standalone release section for GitHub's release body."""
        return f"## [{self.version}] - {self.date}\n\n{self.markdown}\n"


def _version(value: str) -> Version:
    try:
        return Version(value.lstrip("vV"))
    except (InvalidVersion, AttributeError) as exc:
        raise ValueError(f"Invalid release version: {value!r}") from exc


def parse_changelog(text: str) -> list[ReleaseNotes]:
    """Parse dated release sections, rejecting incomplete or ambiguous history.

    Release headings are ``## [2.7.6] - 2026-12-02``. Introductory prose and
    third-level feature headings are preserved; headings inside fenced code do
    not create releases. Versions must be unique and ordered newest first.
    """
    entries = []
    seen = set()
    current = None
    body = []
    fence = None

    def finish():
        if current is None:
            return
        markdown = "\n".join(body).strip()
        if not any(line.strip() and not line.lstrip().startswith("#") for line in body):
            raise ValueError(f"Release {current[0]} has no release notes.")
        entries.append(ReleaseNotes(current[0], current[1], markdown))

    for number, line in enumerate(text.splitlines(), start=1):
        marker = _FENCE.match(line)
        if marker:
            sequence = marker.group(1)
            if fence is None:
                fence = sequence
            elif sequence[0] == fence[0] and len(sequence) >= len(fence) and not line.strip()[len(sequence):].strip():
                fence = None
            if current is not None:
                body.append(line)
            continue
        if fence is None and line.startswith("## "):
            match = _RELEASE_HEADING.fullmatch(line.rstrip())
            if match is None:
                raise ValueError(f"Line {number}: use a release heading such as ## [2.7.6] - 2026-12-02.")
            release_version, release_date = match.groups()
            parsed = _version(release_version)
            try:
                calendar_date.fromisoformat(release_date)
            except ValueError as exc:
                raise ValueError(f"Line {number}: invalid release date {release_date!r}.") from exc
            if parsed in seen:
                raise ValueError(f"Duplicate release version: {release_version}.")
            if current is not None and parsed >= _version(current[0]):
                raise ValueError("Changelog releases must be ordered newest first.")
            finish()
            seen.add(parsed)
            current = (release_version, release_date)
            body = []
        elif current is not None:
            body.append(line)
    if fence is not None:
        raise ValueError("Changelog contains an unclosed code fence.")
    finish()
    if not entries:
        raise ValueError("Changelog contains no dated releases.")
    return entries


def load_changelog() -> list[ReleaseNotes]:
    """Load the bundled history, or the canonical source file in a checkout."""
    packaged = Path(__file__).with_name("CHANGELOG.md")
    path = packaged if packaged.is_file() else Path(__file__).resolve().parent.parent / "CHANGELOG.md"
    return parse_changelog(path.read_text(encoding="utf-8"))


def release_for_version(version: str, entries=None) -> ReleaseNotes:
    """Require a nonempty changelog entry for the exact requested version."""
    expected = _version(version)
    for entry in load_changelog() if entries is None else entries:
        if _version(entry.version) == expected:
            return entry
    raise ValueError(f"CHANGELOG.md has no entry for version {version}.")


def changes_since(installed_version: str, *, through_version=None, entries=None) -> list[ReleaseNotes]:
    """Return each intervening release when users skip one or more versions."""
    installed = _version(installed_version)
    through = _version(through_version) if through_version is not None else None
    return [entry for entry in (load_changelog() if entries is None else entries)
            if _version(entry.version) > installed
            and (through is None or _version(entry.version) <= through)]
