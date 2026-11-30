"""Context-aware MakeProject completions, independent of Qt and the filesystem.

Replacement spans use Python character offsets within the current line. The UI
converts them to QTextCursor's UTF-16 offsets and supplies a library snapshot.
"""

from dataclasses import dataclass
import json
from pathlib import PurePosixPath
import re


@dataclass(frozen=True)
class CompletionItem:
    label: str
    insert_text: str
    detail: str = ""
    cursor_offset: int | None = None


@dataclass(frozen=True)
class CompletionResult:
    start: int
    end: int
    items: tuple[CompletionItem, ...]
    kind: str = ""


_KEY_DETAILS = {
    "file": "Output filename",
    "folder": "Output folder",
    "file_template": "Create a file from a saved file template",
    "folder_template": "Insert all files from a template folder",
    "project_template": "Include a saved project template",
    "python": "Python that produces project items",
    "template": "Saved template to use for this file or folder",
    "content": "Inline file content",
    "contents": "Nested files and folders",
    "title": "Project title override",
    "description": "Project description override",
    "files": "Project file list",
}
_ITEM_KEYS = ("file", "folder", "file_template", "folder_template", "project_template", "python")
_TOKEN_DETAILS = {
    "title": "Project title",
    "description": "Project description",
    "filename": "Output filename; file content only",
    "file_stem": "Output filename without extension; file content only",
    "file_ext": "Output extension; file content only",
}
_MAPPING = re.compile(r"^(?P<indent>[ \t]*)(?P<sequence>-[ \t]+)?(?P<key>[A-Za-z_][\w-]*)[ \t]*:[ \t]*")
_PARTIAL_KEY = re.compile(r"^(?P<indent>[ \t]*)(?P<sequence>-[ \t]+)?(?P<prefix>[A-Za-z_][\w-]*|)$")
_SCALAR_END = re.compile(r"(?:[|>](?:[1-9][+-]?|[+-][1-9]?)?)[ \t]*$")
_PLAIN_NAME = re.compile(r"[A-Za-z_./][A-Za-z0-9_./-]*\Z")
_RESERVED_NAMES = {"null", "true", "false", "yes", "no", "on", "off", "~", ".nan", ".inf"}


def _names(values):
    """Keep casing for insertion, while avoiding case-insensitive duplicates."""
    result = {}
    for value in values:
        if isinstance(value, str) and value:
            result.setdefault(value.casefold(), value)
    return tuple(result.values())


def _comment_start(text):
    quote = None
    index = 0
    while index < len(text):
        char = text[index]
        if quote == '"' and char == "\\":
            index += 2
            continue
        if quote == "'" and char == "'" and text[index:index + 2] == "''":
            index += 2
            continue
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'" and (index == 0 or text[index - 1].isspace() or text[index - 1] in ":[{,"):
            quote = char
        elif char == "#" and (index == 0 or text[index - 1].isspace()):
            return index
        index += 1
    return len(text)


def _indent(text):
    return len(text) - len(text.lstrip(" \t"))


def is_scalar_content(line: str, scalar_indent: int | None) -> bool:
    """Whether this line continues the block scalar active before the line."""
    return scalar_indent is not None and (not line.strip() or _indent(line) > scalar_indent)


def scalar_state_after_line(line: str, scalar_indent: int | None) -> int | None:
    """Advance a lightweight YAML scalar state without parsing incomplete YAML.

    The returned indentation is the scalar mapping key's column. For example,
    in ``- content: |``, a following property at column two is a sibling;
    scalar content is indented further. ``None`` means no scalar is active.
    """
    if is_scalar_content(line, scalar_indent):
        return scalar_indent
    code = line[:_comment_start(line)].rstrip()
    mapping = _MAPPING.match(code)
    if mapping and _SCALAR_END.fullmatch(code[mapping.end():]):
        return mapping.start("key")
    if re.fullmatch(r"[ \t]*-[ \t]+[|>](?:[1-9][+-]?|[+-][1-9]?)?", code):
        return _indent(line)
    return None


def _in_scalar(preceding_lines, line):
    scalar_indent = None
    for previous in preceding_lines:
        scalar_indent = scalar_state_after_line(previous, scalar_indent)
    return is_scalar_content(line, scalar_indent)


def _decode_scalar(text, quote=None):
    if quote == "'":
        return text.replace("''", "'")
    if quote == '"':
        try:
            return json.loads('"' + text + '"')
        except ValueError:
            return text.replace('\\"', '"').replace("\\\\", "\\")
    return text


def _scalar_value(text):
    value = text[:_comment_start(text)].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return _decode_scalar(value[1:-1], value[0])
    return value


def _sibling_owner(preceding_lines, key_column):
    """Locate the file/folder/include owning a property, without crossing items."""
    for previous in reversed(preceding_lines):
        code = previous[:_comment_start(previous)].rstrip()
        if not code.strip():
            continue
        mapping = _MAPPING.match(code)
        if mapping:
            column = mapping.start("key")
            if column < key_column:
                break
            if column > key_column:
                continue
            key = mapping.group("key")
            if key in ("file", "folder", "project_template"):
                return key, _scalar_value(code[mapping.end():])
            if mapping.group("sequence"):
                break
        else:
            indentation = _indent(code)
            if indentation < key_column or (code.lstrip().startswith("- ") and indentation + 2 <= key_column):
                break
    return None, ""


def _matching_rank(name, prefix):
    if not prefix:
        return 0
    name, prefix = name.casefold(), prefix.casefold()
    if name.startswith(prefix):
        return 0
    if PurePosixPath(name).name.startswith(prefix):
        return 1
    if prefix in name:
        return 2
    return None


def _quote_name(name, quote=None):
    if quote == "'":
        return "'" + name.replace("'", "''") + "'"
    if (quote == '"' or not _PLAIN_NAME.fullmatch(name)
            or name.casefold() in _RESERVED_NAMES or re.match(r"\.[0-9]", name)):
        return json.dumps(name, ensure_ascii=False)
    return name


def _value_span(line, column, value_start):
    """Return (start, end, prefix, quote) for a YAML scalar at the caret."""
    if column < value_start:
        if line[column:value_start].strip():
            return None
        value_start = column
    quote = line[value_start:value_start + 1]
    if quote in ("'", '"'):
        end = value_start + 1
        while end < len(line):
            if quote == '"' and line[end] == "\\":
                end += 2
                continue
            if line[end] == quote:
                if quote == "'" and line[end:end + 2] == "''":
                    end += 2
                    continue
                break
            end += 1
        closing = end < len(line)
        if column < value_start + 1 or column > end:
            return None
        prefix = _decode_scalar(line[value_start + 1:column], quote)
        return value_start, min(len(line), end + int(closing)), prefix, quote
    end = _comment_start(line)
    if column > end:
        return None
    end = len(line[:end].rstrip())
    end = max(value_start, end)
    if column > end and line[value_start:column].strip():
        return None
    return value_start, max(end, column), line[value_start:column], None


def _token_completions(line, column, tokens, manual):
    before = line[:column]
    values = _names((*_TOKEN_DETAILS, *tokens))
    token = re.search(r"\{\s*mp\s*:\s*(?P<prefix>[^{}]*)$", before, re.IGNORECASE)
    if token:
        prefix = token.group("prefix").strip()
        # Consume the remaining token name/brace, not a containing quote/bracket.
        tail = re.match(r"[\w .\t-]*\}?", line[column:]).group()
        padding = re.search(r"[ \t]*\}$", tail)
        ending = padding.group() if padding else "}"
        candidates = [(name, 0) for name in values if name.casefold().startswith(prefix.casefold())]
        items = tuple(
            CompletionItem(name, name + ending, _TOKEN_DETAILS.get(name.casefold(), "Custom token"))
            for name, rank in sorted(
                ((name, rank) for name, rank in candidates if rank is not None),
                key=lambda candidate: (candidate[1], candidate[0].casefold()),
            )
        )
        if items:
            return CompletionResult(token.start("prefix"), column + len(tail), items, "token")
        return None
    marker = re.search(r"\{\s*(?P<prefix>m(?:p(?:\.p?y?)?)?|)[ \t]*$", before, re.IGNORECASE)
    if not marker or (not marker.group("prefix") and not manual):
        return None
    prefix = marker.group("prefix").casefold()
    tail = re.match(r"[A-Za-z.]*[ \t]*\}?", line[column:]).group()
    items = [
        CompletionItem("{mp:" + name + "}", "mp:" + name + "}",
                       _TOKEN_DETAILS.get(name.casefold(), "Custom token"))
        for name in values if ("mp:" + name.casefold()).startswith(prefix)
    ]
    if "mp.py".startswith(prefix):
        items.append(CompletionItem("{mp.py: …}", "mp.py: }", "Inline Python expression", len("mp.py: ")))
        indentation = line[:_indent(line)]
        body = "mp.py}\n" + indentation + "    "
        items.append(CompletionItem("{mp.py} … {/mp.py}", body + "\n" + indentation + "{/mp.py}",
                                    "Python block", len(body)))
    return CompletionResult(marker.start("prefix"), column + len(tail), tuple(items), "token") if items else None


def get_completions(line: str, column: int, *, yaml_mode: bool = False,
                    preceding_lines=(), file_templates=(), folders=(),
                    project_templates=(), tokens=(), manual: bool = False) -> CompletionResult | None:
    """Suggest only values relevant to the current template syntax.

    ``preceding_lines`` is chronological and excludes the current line. No
    library content is opened or executed here; only supplied names are used.
    """
    column = max(0, min(column, len(line)))
    token_result = _token_completions(line, column, tokens, manual)
    if token_result is not None:
        return token_result
    if not yaml_mode:
        return None
    preceding_lines = tuple(preceding_lines)
    if _in_scalar(preceding_lines, line) or column > _comment_start(line) or line.lstrip().startswith("#"):
        return None
    mapping = _MAPPING.match(line)
    if mapping and column >= mapping.start("key") + len(mapping.group("key")) + 1:
        key = mapping.group("key")
        if key not in ("template", "file_template", "folder_template", "project_template"):
            return None
        span = _value_span(line, column, mapping.end())
        if span is None:
            return None
        start, end, prefix, quote = span
        owner, owner_name = _sibling_owner(preceding_lines, mapping.start("key")) if not mapping.group("sequence") else (None, "")
        if key == "project_template":
            candidates = [(name, "Project template") for name in _names(project_templates)]
        elif key == "folder_template" or key == "template" and owner == "folder":
            candidates = [(name, "Template folder") for name in _names(folders)]
        elif key == "template" and owner is None:
            candidates = [(name, "File template") for name in _names(file_templates)]
            candidates += [(name, "Template folder") for name in _names(folders) if name not in file_templates]
        else:
            candidates = [(name, "File template") for name in _names(file_templates)]
        ranked = []
        target = PurePosixPath(owner_name.casefold())
        for name, detail in candidates:
            rank = _matching_rank(name, prefix)
            if rank is None:
                continue
            affinity = 4
            candidate = PurePosixPath(name.casefold())
            if owner == "file" and owner_name:
                if candidate == target:
                    affinity = 0
                elif candidate.name == target.name:
                    affinity = 1
                elif candidate.stem == target.stem:
                    affinity = 2
                elif candidate.suffix and candidate.suffix == target.suffix:
                    affinity = 3
            ranked.append((affinity, rank, name.casefold(), name, detail))
        gap = " " if start and line[start - 1] == ":" else ""
        comment_gap = " " if line[end:end + 1] == "#" else ""
        items = tuple(CompletionItem(name, gap + _quote_name(name, quote) + comment_gap, detail)
                      for _, _, _, name, detail in sorted(ranked))
        return CompletionResult(start, end, items, "template") if items else None
    match = _PARTIAL_KEY.fullmatch(line[:column])
    if match is None:
        return None
    prefix = match.group("prefix")
    if not prefix and not manual and not match.group("sequence"):
        return None
    owner, _ = _sibling_owner(preceding_lines, match.start("prefix")) if not match.group("sequence") else (None, "")
    keys = {
        "file": ("template", "content"),
        "folder": ("template", "contents"),
        "project_template": ("title", "description"),
    }.get(owner, _ITEM_KEYS if match.group("sequence") else tuple(_KEY_DETAILS))
    tail = re.match(r"[\w-]*", line[column:]).group()
    end = column + len(tail)
    colon_exists = bool(re.match(r"[ \t]*:", line[end:]))
    items = tuple(CompletionItem(key, key if colon_exists else key + ": ", _KEY_DETAILS[key])
                  for key in keys if key.casefold().startswith(prefix.casefold()))
    return CompletionResult(match.start("prefix"), end, items, "keyword") if items else None
