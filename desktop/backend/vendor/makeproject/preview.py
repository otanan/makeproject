from pathlib import PurePosixPath
import unicodedata
"""Pure preview builder extracted from MakeProject; no Qt controller is bundled."""

from collections import OrderedDict
from dataclasses import dataclass

from . import library
from .constants import CacheLimits
from .template_engine import (
    build_file_tree, build_token_context, collect_template_references,
    parse_yaml, substitute_tokens, YAMLParseError,
)


@dataclass(frozen=True)
class PreviewRequest:
    revision: int
    yaml_text: str
    title: str
    extra_tokens: dict


@dataclass
class PreviewResult:
    request: PreviewRequest
    tree: object = None
    error: Exception | None = None
    warning: str | None = None
    warning_line: int | None = None


def missing_template_warnings(yaml_text, context):
    references = collect_template_references(yaml_text)
    if not references:
        return []
    def normalized(name):
        return unicodedata.normalize("NFC", PurePosixPath(name.replace("\\", "/")).as_posix()).casefold()
    projects = {normalized(name) for name in library.list_project_templates()}
    files = {normalized(name) for name in library.list_file_template_names()}
    folders = {normalized(name) for name in library.list_file_template_folders()}
    warnings = []
    for ref in references:
        raw_value = (ref.raw_value or "").strip()
        if not raw_value:
            continue
        try:
            name = substitute_tokens(raw_value, context).strip()
        except YAMLParseError:
            continue
        if not name:
            continue
        candidate = normalized(name)
        if ref.key == "project_template":
            if candidate.endswith((".yaml", ".yml")):
                candidate = str(PurePosixPath(candidate).with_suffix(""))
            missing = candidate not in projects
            kind = "project template"
        elif ref.key == "folder_template":
            path = library.get_file_template_path(name)
            missing = candidate not in folders and not (path is not None and path.is_dir())
            kind = "file template folder"
        else:
            path = library.get_file_template_path(name)
            missing = candidate not in files and candidate not in folders and not (path is not None and path.is_dir())
            kind = "file template or folder"
        if missing:
            message = f'Missing {kind} "{name}"'
            if ref.line:
                message += f" (line {ref.line})"
            warnings.append((message, ref.line))
    return warnings


class PreviewBuilder:
    """Cache YAML syntax only; token values and files are refreshed each time."""

    def __init__(self):
        self._cache = OrderedDict()

    def __call__(self, request):
        result = PreviewResult(request)
        try:
            if request.yaml_text not in self._cache:
                self._cache[request.yaml_text] = parse_yaml(request.yaml_text)
                if len(self._cache) > CacheLimits.YAML_PARSE_CACHE:
                    self._cache.popitem(last=False)
            self._cache.move_to_end(request.yaml_text)
            data, error = self._cache[request.yaml_text]
            if error:
                raise YAMLParseError(error)
            context = build_token_context(
                data, request.title, "", request.extra_tokens,
                resolve_extra_tokens=True,
            )
            warnings = missing_template_warnings(request.yaml_text, context)
            result.tree = build_file_tree(data, context, allow_missing_templates=True)
            if warnings:
                result.warning, result.warning_line = warnings[0]
        except Exception as exc:
            result.error = exc
        return result

