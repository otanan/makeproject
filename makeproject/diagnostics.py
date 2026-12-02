"""Structured editor destinations for diagnostics; never external URLs."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class SourceLocation:
    kind: Literal["project_yaml", "file_template", "project_template"]
    name: str | None
    line: int
