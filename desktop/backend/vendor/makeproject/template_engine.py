"""
Template engine for MakeProject.
Handles YAML parsing, token substitution, and file tree generation.
"""

import ast
import builtins
import os
import re
import shutil
import io
import json
import subprocess
import sys
import textwrap
import tokenize
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple, Callable
from dataclasses import dataclass, field
import yaml

from . import library


# Binary file extensions that should be copied without token substitution
BINARY_EXTENSIONS = {
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.ico', '.svg',  # Images
    '.svgz', '.webp', '.tif', '.tiff', '.heic', '.heif', '.jp2', '.jfif',
    '.icns', '.cur', '.tga', '.wbmp', '.pbm', '.pgm', '.ppm', '.xbm', '.xpm',
    '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',  # Documents
    '.zip', '.tar', '.gz', '.bz2', '.7z', '.rar',  # Archives
    '.mp3', '.mp4', '.avi', '.mov', '.wav', '.flac',  # Media
    '.exe', '.dll', '.so', '.dylib',  # Binaries
    '.ttf', '.otf', '.woff', '.woff2',  # Fonts
    '.db', '.sqlite', '.sqlite3',  # Databases
}


@dataclass
class FileNode:
    """Represents a file in the project tree."""
    name: str
    content: str | bytes = ""
    is_folder: bool = False
    children: List['FileNode'] = field(default_factory=list)
    source_template: str | None = None
    is_binary: bool = False
    
    def file_count(self) -> int:
        """Count total files (not folders) in this subtree."""
        if not self.is_folder:
            return 1
        return sum(child.file_count() for child in self.children)


class TokenContext(dict):
    """Dictionary wrapper that carries python token definitions."""

    def __init__(self, *args, python_tokens=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.python_tokens = python_tokens or {}

    def copy(self):
        return TokenContext(self, python_tokens=self.python_tokens.copy())


class YAMLParseError(Exception):
    """Exception for YAML parsing errors with line numbers."""
    def __init__(
        self,
        message: str,
        line: int = None,
        template_name: str | None = None,
        template_line: int | None = None,
        template_kind: str | None = None,
    ):
        self.line = line
        self.template_name = template_name
        self.template_line = template_line
        self.template_kind = template_kind
        self.message = message
        if template_name and template_line:
            super().__init__(
                f'{message} (template "{template_name}", line {template_line})'
            )
        elif line:
            super().__init__(f"{message} (line {line})")
        else:
            super().__init__(message)


@dataclass(frozen=True)
class TemplateReference:
    key: str
    raw_value: str
    line: int | None = None


@dataclass(frozen=True)
class TemplateField:
    token: str
    label: str
    placeholder: str = ""
    field_type: str = "text"
    default: str = ""


@dataclass(frozen=True)
class TemplateMetadata:
    name: str | None = None
    description: str | None = None
    fields: List[TemplateField] = field(default_factory=list)


_METADATA_MARKER = re.compile(r'^\s*#\s*---\s*$')


def _load_metadata_yaml(block: str) -> Any:
    return yaml.load(block, Loader=yaml.BaseLoader)


def _extract_metadata_block_with_start(text: str) -> tuple[str | None, int | None]:
    lines = text.splitlines()
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines) or not _METADATA_MARKER.match(lines[index]):
        return None, None
    index += 1
    block_start_line = index + 1
    block_lines: List[str] = []
    while index < len(lines):
        line = lines[index]
        if _METADATA_MARKER.match(line):
            return "\n".join(block_lines).strip("\n"), block_start_line
        if not line.lstrip().startswith("#"):
            if not line.strip():
                block_lines.append("")
                index += 1
                continue
            return None, None
        stripped = line.lstrip()[1:]
        if stripped.startswith(" "):
            stripped = stripped[1:]
        block_lines.append(stripped)
        index += 1
    return None, None


def _extract_metadata_block(text: str) -> str | None:
    block, _ = _extract_metadata_block_with_start(text)
    return block


def _normalize_meta_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _build_template_metadata(data: Dict[str, Any]) -> TemplateMetadata:
    name = _normalize_meta_value(data.get("name"))
    description = _normalize_meta_value(data.get("description"))
    fields_data = data.get("fields", [])
    fields: List[TemplateField] = []
    if isinstance(fields_data, list):
        seen = set()
        for item in fields_data:
            if not isinstance(item, dict):
                continue
            token = _normalize_meta_value(item.get("token")) or ""
            if not token:
                continue
            token_key = token.lower()
            if token_key in seen:
                continue
            seen.add(token_key)
            label = _normalize_meta_value(item.get("label")) or token
            placeholder = _normalize_meta_value(item.get("placeholder")) or ""
            field_type = _normalize_meta_value(item.get("type")) or "text"
            default = _normalize_meta_value(item.get("default")) or ""
            fields.append(TemplateField(
                token=token,
                label=label,
                placeholder=placeholder,
                field_type=field_type.lower(),
                default=default,
            ))
    return TemplateMetadata(name=name, description=description, fields=fields)


def parse_template_metadata(text: str) -> TemplateMetadata | None:
    block = _extract_metadata_block(text)
    if not block:
        return None
    try:
        data = _load_metadata_yaml(block)
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    return _build_template_metadata(data)


def parse_template_metadata_with_error(
    text: str,
) -> tuple[TemplateMetadata | None, str | None, int | None]:
    block, block_start_line = _extract_metadata_block_with_start(text)
    if not block:
        return None, None, None
    try:
        data = _load_metadata_yaml(block)
    except yaml.YAMLError as exc:
        line = None
        if hasattr(exc, "problem_mark") and exc.problem_mark:
            line = exc.problem_mark.line + 1
        if line and block_start_line:
            original_line = block_start_line + line - 1
            return None, f"Invalid metadata YAML on line {original_line}", original_line
        return None, "Invalid metadata YAML", block_start_line
    if not isinstance(data, dict):
        return None, "Metadata preamble must be a mapping.", block_start_line
    return _build_template_metadata(data), None, None


def _normalize_implicit_token_keys(text: str) -> str:
    """Quote implicit folder keys that are token placeholders (e.g., - {mp:title}:)."""
    lines = []
    token_line = re.compile(
        r'^(\s*-\s*)\{\s*([mM][pP]\s*:[^}]+)\}(\s*:\s*)(.*)$'
    )
    for line in text.splitlines():
        match = token_line.match(line)
        if match:
            prefix, token, sep, rest = match.groups()
            lines.append(f'{prefix}"{{{token.strip()}}}"{sep}{rest}')
        else:
            lines.append(line)
    return "\n".join(lines)


def _normalize_implicit_token_items(text: str) -> str:
    """Quote implicit file items that start with a token placeholder."""
    lines = []
    token_item = re.compile(
        r'^(\s*-\s*)(\{\s*[mM][pP]\s*:[^}]+\}[^#]*?)(\s*(?:#.*)?)$'
    )
    token_key = re.compile(
        r'^\s*-\s*\{\s*[mM][pP]\s*:[^}]+\}\s*:\s*(#.*)?$'
    )
    for line in text.splitlines():
        if token_key.match(line):
            lines.append(line)
            continue
        match = token_item.match(line)
        if match:
            prefix, value, suffix = match.groups()
            stripped = value.strip()
            if stripped.startswith(('"', "'")):
                lines.append(line)
                continue
            escaped = stripped.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'{prefix}"{escaped}"{suffix}')
        else:
            lines.append(line)
    return "\n".join(lines)


def preprocess_yaml(text: str) -> str:
    """Normalize structure without changing literal file/Python contents."""
    lines = []
    scalar_indent = None
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        indentation = len(body) - len(body.lstrip(" \t"))
        if scalar_indent is not None:
            if not body.strip() or indentation > scalar_indent:
                lines.append(line)
                continue
            scalar_indent = None
        prefix = body[:indentation].replace("\t", "  ")
        body = prefix + body[indentation:]
        if re.search(r'[:\-]\s*[|>](?:[1-9][+-]?|[+-][1-9]?)?\s*(?:#.*)?$', body):
            scalar_indent = len(prefix)
        body = _normalize_implicit_token_items(_normalize_implicit_token_keys(body))
        lines.append(body + ending)
    return "".join(lines)


class _SourceText(str):
    """A YAML string retaining its location for errors raised while rendering."""

    def __new__(cls, value, source_line, source_text=""):
        instance = super().__new__(cls, value)
        instance.source_line = source_line
        instance.source_text = source_text
        return instance

    def line_at(self, offset: int) -> int:
        # Folded/quoted YAML can collapse newlines or decode escapes. Locate the
        # corresponding token in the original scalar rather than counting the
        # decoded string's lines in those cases.
        token_index = sum(1 for _ in _TOKEN_PREFIX.finditer(self, 0, offset))
        if _TOKEN_PREFIX.match(self, offset):
            source_tokens = list(_TOKEN_PREFIX.finditer(self.source_text))
            if token_index < len(source_tokens):
                return self.source_line + self.source_text.count("\n", 0, source_tokens[token_index].start())
        return self.source_line + self.count("\n", 0, offset)


class _SourceMapping(dict):
    source_line: int
    key_lines: dict
    value_lines: dict


class _SourceLoader(yaml.SafeLoader):
    """Keep SafeLoader's value semantics, adding source positions to text/maps."""

    def construct_source_string(self, node):
        value = self.construct_scalar(node)
        source = node.start_mark.buffer[node.start_mark.index:node.end_mark.index]
        return _SourceText(value, node.start_mark.line + 1, source)

    def construct_source_mapping(self, node):
        result = _SourceMapping()
        result.source_line = node.start_mark.line + 1
        result.key_lines = {}
        result.value_lines = {}
        yield result
        result.update(self.construct_mapping(node))
        result.key_lines = {
            key.value: key.start_mark.line + 1
            for key, _value in node.value
            if isinstance(key, yaml.ScalarNode)
        }
        result.value_lines = {
            key.value: value.start_mark.line + 1
            for key, value in node.value
            if isinstance(key, yaml.ScalarNode)
        }


_SourceLoader.add_constructor("tag:yaml.org,2002:str", _SourceLoader.construct_source_string)
_SourceLoader.add_constructor("tag:yaml.org,2002:map", _SourceLoader.construct_source_mapping)


def parse_yaml(text: str) -> Tuple[Optional[Dict], Optional[str]]:
    """
    Parse YAML text with tab preprocessing.
    Returns (data, None) on success or (None, error_message) on failure.
    """
    try:
        processed = preprocess_yaml(text)
        data = yaml.load(processed, Loader=_SourceLoader)
        return data, None
    except yaml.YAMLError as e:
        # Extract line number from YAML error
        line = None
        if hasattr(e, 'problem_mark') and e.problem_mark:
            line = e.problem_mark.line + 1
        
        if line:
            return None, f"Invalid YAML on line {line}"
        return None, f"Invalid YAML: {str(e)}"


def collect_template_references(text: str) -> List[TemplateReference]:
    if not re.search(
        r'(?m)^\s*-?\s*(project_template|file_template|folder_template|template)\s*:',
        text,
    ):
        return []
    refs: List[TemplateReference] = []
    pattern = re.compile(
        r'^\s*-?\s*(project_template|file_template|folder_template|template)\s*:\s*(.*?)\s*(?:#.*)?$'
    )
    for index, line in enumerate(text.splitlines(), start=1):
        match = pattern.match(line)
        if not match:
            continue
        key = match.group(1)
        raw_value = match.group(2).strip()
        if not raw_value or raw_value in ("|", ">"):
            continue
        if (
            len(raw_value) >= 2
            and raw_value[0] == raw_value[-1]
            and raw_value[0] in ('"', "'")
        ):
            raw_value = raw_value[1:-1]
        refs.append(TemplateReference(key=key, raw_value=raw_value, line=index))
    return refs


def _extract_error_line(message: str) -> int | None:
    match = re.search(r'line\s+(\d+)', message, re.IGNORECASE)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def _find_token_line_in_text(text: str, token_name: str) -> int | None:
    if not token_name:
        return None
    token_re = re.compile(
        r'\{\s*[mM][pP]\s*:\s*[^}]*\b' + re.escape(token_name) + r'\b',
        re.IGNORECASE,
    )
    alt_re = re.compile(
        r'\bmp\s*:\s*' + re.escape(token_name) + r'\b',
        re.IGNORECASE,
    )
    for index, line in enumerate(text.splitlines(), start=1):
        if token_re.search(line) or alt_re.search(line):
            return index
    return None


def _find_key_line_in_text(text: str, key: str) -> int | None:
    if not key:
        return None
    token_match = re.search(r'[mM][pP]\s*:\s*([^\}\s]+)', key)
    if token_match:
        token_line = _find_token_line_in_text(text, token_match.group(1))
        if token_line:
            return token_line
    for index, line in enumerate(text.splitlines(), start=1):
        if key in line:
            return index
    return None


def _decorate_template_error(
    exc: Exception,
    template_name: str,
    template_text: str,
    template_kind: str,
) -> YAMLParseError:
    if not isinstance(exc, YAMLParseError):
        return YAMLParseError(
            str(exc),
            template_name=template_name,
            template_line=None,
            template_kind=template_kind.replace(" ", "_"),
        )
    if exc.template_name:
        return exc

    message = exc.message
    template_line = exc.line

    token_match = re.search(r'Unknown token "([^"]+)"', message)
    keyword_match = re.search(r'Unknown keyword "([^"]+)"', message)
    if token_match:
        token_name = token_match.group(1)
        if template_line is None:
            template_line = _find_token_line_in_text(template_text, token_name)
        message = f'Unknown token "{token_name}" in {template_kind} "{template_name}".'
    elif keyword_match:
        if template_line is None:
            template_line = _find_key_line_in_text(template_text, keyword_match.group(1))
        message += f' In {template_kind} "{template_name}".'
    else:
        shorthand_match = re.search(
            r'Invalid shorthand folder for "([^"]+)"',
            message,
        )
        if shorthand_match:
            key = shorthand_match.group(1)
            if template_line is None:
                template_line = _find_key_line_in_text(template_text, key)
            message = f'Invalid shorthand folder for "{key}" in {template_kind} "{template_name}".'

    return YAMLParseError(
        message,
        template_name=template_name,
        template_line=template_line,
        template_kind=template_kind.replace(" ", "_"),
    )


def build_token_context(
    yaml_data: Optional[Any],
    title: str = "",
    description: str = "",
    extra_tokens: Optional[Dict[str, str]] = None,
    resolve_extra_tokens: bool = False,
) -> TokenContext:
    """
    Build the token substitution context from YAML data and user input.
    Includes lowercase aliases for case-insensitive matching.
    """
    context = TokenContext()
    
    # Add user-provided values
    context['title'] = title
    context['description'] = description
    
    # Add custom tokens from library
    custom_tokens = library.load_custom_tokens()
    python_tokens = {}
    for name, token in custom_tokens.items():
        token_type = token.get("type", "text")
        token_value = token.get("value", "")
        context[name] = token_value
        if token_type == "python":
            python_tokens[name.lower()] = token_value
    context.python_tokens = python_tokens

    # Add template-scoped tokens (override global tokens when provided)
    normalized_extra = {}
    if extra_tokens:
        for key, value in extra_tokens.items():
            if not key:
                continue
            token_value = "" if value is None else str(value)
            normalized_extra[key] = token_value
        for key in normalized_extra:
            python_tokens.pop(key.lower(), None)
        for key, value in normalized_extra.items():
            context[key] = value

    # Add lowercase aliases for case-insensitive matching
    lowercase_aliases = {}
    for key, value in context.items():
        lowercase_aliases[key.lower()] = value
    context.update(lowercase_aliases)

    if resolve_extra_tokens and normalized_extra:
        for key, value in normalized_extra.items():
            if not isinstance(value, str) or not value:
                continue
            resolved = substitute_tokens(value, context)
            context[key] = resolved
            context[key.lower()] = resolved
    
    return context


def _with_context_overrides(context: Dict[str, str], overrides: Dict[str, str]) -> TokenContext:
    python_tokens = getattr(context, "python_tokens", {})
    new_context = TokenContext(context, python_tokens=python_tokens.copy())
    for key, value in overrides.items():
        new_context[key] = value
        new_context[key.lower()] = value
        new_context.python_tokens.pop(key.lower(), None)
    return new_context


_TOKEN_PREFIX = re.compile(r"\{\s*mp(?:\.py)?\s*[:}]", re.IGNORECASE)
_PYTHON_START = re.compile(r"\{\s*mp\.py\s*([}:])", re.IGNORECASE)
_PYTHON_END = re.compile(r"\{\s*/mp\.py\s*\}", re.IGNORECASE)
_TOKEN = re.compile(r"\{\s*mp\s*:\s*([^}]+)\}", re.IGNORECASE)

# This runner is intentionally stdlib-only: a selected Python environment does
# not need MakeProject, PyQt, or PyYAML installed, including for a frozen app.
_EXTERNAL_PYTHON_RUNNER = r'''
import ast
import contextlib
import io
import json
import sys
import textwrap

payload = json.load(sys.stdin)
namespace = {"context": payload["context"]}
output = io.StringIO()
try:
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            exec(compile(payload["preamble"], "<MakeProject preamble>", "exec"), namespace, namespace)
        except Exception as exc:
            raise RuntimeError("Python preamble error: " + str(exc)) from exc
    namespace.pop("result", None)
    code = payload["code"]
    try:
        compiled = compile(code, "<MakeProject snippet>", "eval")
        expression = True
    except SyntaxError:
        tree = ast.parse(code, filename="<MakeProject snippet>", mode="exec")
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            expression_node = tree.body[-1]
            tree.body[-1] = ast.copy_location(ast.Assign(
                targets=[ast.Name(id="__makeproject_value__", ctx=ast.Store())],
                value=expression_node.value,
            ), expression_node)
        ast.fix_missing_locations(tree)
        try:
            compiled = compile(tree, "<MakeProject snippet>", "exec")
        except SyntaxError as exc:
            if "'return' outside function" not in str(exc):
                raise
            wrapped = "def __makeproject_block__():\n" + textwrap.indent(code, "    ")
            wrapped += "\n__makeproject_value__ = __makeproject_block__()"
            compiled = compile(wrapped, "<MakeProject snippet>", "exec")
        expression = False
    with contextlib.redirect_stdout(output):
        if expression:
            value = eval(compiled, namespace, namespace)
        else:
            exec(compiled, namespace, namespace)
            value = namespace.get("result", namespace.get("__makeproject_value__"))
    if value is None and output.tell():
        value = output.getvalue().rstrip("\n")
    response = {"value": value}
except BaseException as exc:
    response = {"error": type(exc).__name__ + ": " + str(exc)}
sys.stdout.write(json.dumps(response, default=str))
'''


def _execute_external_python(code: str, context: Dict[str, str], interpreter: Path):
    payload = json.dumps({
        "code": code,
        "context": dict(context),
        "preamble": library.get_python_preamble(),
    })
    try:
        completed = subprocess.run(
            [str(interpreter), "-c", _EXTERNAL_PYTHON_RUNNER],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Python snippet exceeded the 10-second execution limit.") from exc
    except OSError as exc:
        raise RuntimeError(f'Cannot run Python interpreter "{interpreter}": {exc}') from exc
    if completed.returncode:
        detail = completed.stderr.strip() or f"exit code {completed.returncode}"
        raise RuntimeError(f"Python interpreter failed: {detail}")
    try:
        response = json.loads(completed.stdout)
    except ValueError as exc:
        raise RuntimeError("Python interpreter returned invalid output.") from exc
    if "error" in response:
        raise RuntimeError(response["error"])
    return response.get("value")


@lru_cache(maxsize=256)
def _compile_python(code: str):
    """Compile once; blocks may end with an expression or set ``result``."""
    try:
        return compile(code, "<MakeProject snippet>", "eval"), True
    except SyntaxError:
        tree = ast.parse(code, filename="<MakeProject snippet>", mode="exec")
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            expression = tree.body[-1]
            tree.body[-1] = ast.copy_location(ast.Assign(
                targets=[ast.Name(id="__makeproject_value__", ctx=ast.Store())],
                value=expression.value,
            ), expression)
        ast.fix_missing_locations(tree)
        try:
            return compile(tree, "<MakeProject snippet>", "exec"), False
        except SyntaxError as exc:
            if "'return' outside function" not in str(exc):
                raise
            # Documented block syntax also accepts an explicit return.
            wrapped = "def __makeproject_block__():\n" + textwrap.indent(code, "    ")
            wrapped += "\n__makeproject_value__ = __makeproject_block__()"
            return compile(wrapped, "<MakeProject snippet>", "exec"), False


def _execute_python(code: str, context: Dict[str, str]):
    code = textwrap.dedent(code).strip()
    interpreter = library.get_python_interpreter_path()
    # sys.executable points to MakeProject.app in a PyInstaller bundle; never
    # launch it as if it were a Python interpreter. Keep distinct venv paths
    # distinct: their executable symlinks may resolve to the same system binary.
    current_interpreter = Path(sys.executable)
    use_current = interpreter.absolute() == current_interpreter.absolute()
    if getattr(sys, "frozen", False):
        use_current = use_current or interpreter.resolve() == current_interpreter.resolve()
    if not use_current:
        return _execute_external_python(code, context, interpreter)
    compiled, expression = _compile_python(code)
    output = io.StringIO()

    def capture_print(*args, **kwargs):
        if kwargs.get("file") is None or kwargs.get("file") is sys.stdout:
            kwargs["file"] = output
        return builtins.print(*args, **kwargs)

    # redirect_stdout changes process-wide state and corrupts simultaneous previews.
    # A private builtins mapping captures this snippet's print calls and helpers.
    python_builtins = vars(builtins).copy()
    python_builtins["print"] = capture_print
    namespace = {"__builtins__": python_builtins, "context": context}
    preamble = library.get_python_preamble()
    if isinstance(preamble, str) and preamble.strip():
        try:
            exec(compile(preamble, "<MakeProject preamble>", "exec"), namespace, namespace)
        except (Exception, SystemExit) as exc:
            raise RuntimeError(f"Python preamble error: {exc}") from exc
        output.seek(0)
        output.truncate(0)
    # A preamble's result variable is not the result of every subsequent snippet.
    namespace.pop("result", None)
    try:
        if expression:
            value = eval(compiled, namespace, namespace)
        else:
            exec(compiled, namespace, namespace)
            value = namespace.get("result", namespace.get("__makeproject_value__"))
    except SystemExit as exc:
        raise RuntimeError(f"Python snippet requested exit: {exc}") from exc
    if value is None and output.tell():
        return output.getvalue().rstrip("\n")
    return value


def _python_expression_end(text: str, start: int) -> int:
    """Find the closing brace using Python's lexer, respecting strings/f-strings."""
    # Feed only lines reached by this token, not a copy/scan of the entire tail.
    offsets = [start]

    def readline():
        position = offsets[-1]
        if position >= len(text):
            return ""
        newline = text.find("\n", position)
        end = len(text) if newline < 0 else newline + 1
        offsets.append(end)
        return text[position:end]

    depth = 0
    try:
        for token in tokenize.generate_tokens(readline):
            if token.type != tokenize.OP:
                continue
            if token.string == "{":
                depth += 1
            elif token.string == "}":
                if depth == 0:
                    return offsets[token.start[0] - 1] + token.start[1]
                depth -= 1
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        raise YAMLParseError(f"Invalid or unclosed Python token: {exc}") from exc
    raise YAMLParseError("Unclosed Python token; expected '}'.")


def _format_python_value(value, *, expression=False) -> str:
    if value is None:
        return ""
    if not expression and isinstance(value, (list, dict)):
        return yaml.dump(value, default_flow_style=False, allow_unicode=True).rstrip("\n")
    return str(value)


def substitute_tokens(text: str, context: Dict[str, str]) -> str:
    """Render text tokens and Python expressions/blocks in a file or YAML value."""
    if not text or not _TOKEN_PREFIX.search(text):
        return text

    pieces = []
    source_segments = []
    rendered_length = 0

    def append_piece(value, source_start, generated=False):
        nonlocal rendered_length
        source_segments.append((rendered_length, len(value), source_start, generated))
        pieces.append(value)
        rendered_length += len(value)

    def source_line(offset):
        if isinstance(text, _SourceText):
            return text.line_at(offset)
        return text.count("\n", 0, offset) + 1

    def original_offset(rendered_offset):
        for begin, length, source_start, generated in source_segments:
            if begin <= rendered_offset < begin + length:
                return source_start if generated else source_start + rendered_offset - begin
        return 0

    cursor = 0
    token_start = _PYTHON_START.search(text, cursor)
    while token_start:
        append_piece(text[cursor:token_start.start()], cursor)
        start = token_start.end()
        try:
            if token_start.group(1) == "}":
                end_match = _PYTHON_END.search(text, start)
                if end_match is None:
                    raise YAMLParseError("Unclosed Python block; expected '{/mp.py}'.")
                code = text[start:end_match.start()]
                cursor = end_match.end()
                expression = False
            else:
                end = _python_expression_end(text, start)
                code = text[start:end]
                cursor = end + 1
                expression = "\n" not in code.strip()
            value = _execute_python(code, context)
            append_piece(_format_python_value(value, expression=expression), token_start.start(), generated=True)
        except Exception as exc:
            message = exc.message if isinstance(exc, YAMLParseError) else f"Python token error: {exc}"
            raise YAMLParseError(message, line=source_line(token_start.start())) from exc
        token_start = _PYTHON_START.search(text, cursor)
    append_piece(text[cursor:], cursor)
    rendered = "".join(pieces)

    def replace_token(match):
        token_name = match.group(1).strip()
        lookup = token_name.lower()
        python_tokens = getattr(context, "python_tokens", {})
        if lookup in python_tokens:
            code = python_tokens[lookup]
            try:
                if not code.strip():
                    return ""
                value = _execute_python(code, context)
                expression = "\n" not in code.strip() and _compile_python(code.strip())[1]
                return _format_python_value(value, expression=expression)
            except Exception as exc:
                line = source_line(original_offset(match.start()))
                raise YAMLParseError(f'Python token "{token_name}" error: {exc}', line=line) from exc
        if lookup in context:
            value = context[lookup]
            return "" if value is None else str(value)
        line = source_line(original_offset(match.start()))
        raise YAMLParseError(f'Unknown token "{token_name}".', line=line)

    return _TOKEN.sub(replace_token, rendered)


def sanitize_filename(name: str) -> str:
    """Sanitize a string for use as a filename/folder name."""
    # Remove or replace invalid characters
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        name = name.replace(char, '_')
    
    # Remove leading/trailing whitespace and trailing dots
    name = name.strip()
    name = name.rstrip('.')
    
    # Ensure non-empty
    if not name or name in (".", ".."):
        name = "Untitled"
    
    return name


def get_file_template_content(template_name: str) -> str:
    """Read only the requested text template, rather than the whole library."""
    content = library.get_file_template(template_name)
    if content is None:
        raise YAMLParseError(f'File template "{template_name}" not found or unreadable.')
    if isinstance(content, bytes):
        raise YAMLParseError(f'File template "{template_name}" contains binary data.')
    return content


def _file_template_node(
    template_name: str,
    filename: str,
    context: Dict[str, str],
    source_template: str | None,
    allow_missing_templates: bool,
) -> FileNode:
    template_path = library.get_file_template_path(template_name)
    is_binary = Path(template_name).suffix.lower() in BINARY_EXTENSIONS
    if template_path is None or not template_path.is_file():
        if not allow_missing_templates:
            raise YAMLParseError(f'File template "{template_name}" not found.')
        content = b"" if is_binary else ""
    else:
        try:
            raw_content = template_path.read_bytes()
        except OSError as exc:
            raise YAMLParseError(f'Cannot read file template "{template_name}": {exc}') from exc
        if is_binary:
            content = raw_content
        else:
            try:
                template_content = raw_content.decode("utf-8")
            except UnicodeDecodeError:
                content = raw_content
                is_binary = True
            else:
                try:
                    content = substitute_tokens(template_content, _with_file_context(context, filename))
                except Exception as exc:
                    raise _decorate_template_error(exc, template_name, template_content, "file template") from exc
    return FileNode(
        name=filename,
        content=content,
        source_template=source_template,
        is_binary=is_binary,
    )


def _folder_template_nodes(
    folder_name: str,
    context: Dict[str, str],
    source_template: str | None,
    allow_missing_templates: bool,
) -> List[FileNode]:
    folder_name = folder_name.replace("\\", "/")
    folder_path = library.get_file_template_path(folder_name)
    if folder_path is None or not folder_path.is_dir():
        if allow_missing_templates:
            return []
        raise YAMLParseError(f'Folder template "{folder_name}" not found.')
    nodes = []
    folders = {(): nodes}
    for template_name in library.get_file_templates_in_folder(folder_name):
        relative = Path(template_name).relative_to(Path(folder_name)).parts
        parent = nodes
        for index, part in enumerate(relative[:-1], start=1):
            key = relative[:index]
            if key not in folders:
                folder = FileNode(name=sanitize_filename(part), is_folder=True, source_template=source_template)
                parent.append(folder)
                folders[key] = folder.children
            parent = folders[key]
        parent.append(_file_template_node(
            template_name, sanitize_filename(relative[-1]), context,
            source_template, allow_missing_templates,
        ))
    return nodes


def _extract_file_items(yaml_data: Optional[Any]) -> Optional[List[Any]]:
    """Extract the top-level file item list from YAML data."""
    if yaml_data is None:
        return None
    if isinstance(yaml_data, list):
        return yaml_data
    if isinstance(yaml_data, dict):
        files = yaml_data.get('files', [])
        return files if isinstance(files, list) else None
    return None


def _collect_nodes(
    items: List[Any],
    context: Dict[str, str],
    include_stack: List[str],
    source_template: str | None = None,
    allow_missing_templates: bool = False,
) -> List[FileNode]:
    """Process a list of YAML items into file nodes."""
    nodes: List[FileNode] = []
    for item in items:
        try:
            if isinstance(item, str):
                filename = substitute_tokens(item, context)
                filename = sanitize_filename(filename)
                nodes.append(FileNode(
                    name=filename,
                    content="",
                    is_folder=False,
                    source_template=source_template,
                ))
                continue
            if isinstance(item, dict) and "python" in item:
                code = _normalize_token_value(item["python"])
                try:
                    items_from_code = _run_python_items(code, context, "python")
                    nodes.extend(_collect_nodes(
                        items_from_code,
                        context,
                        include_stack,
                        source_template=source_template,
                        allow_missing_templates=allow_missing_templates,
                    ))
                except YAMLParseError as exc:
                    # Generated YAML has no editor of its own. Point back to
                    # the Python producer, unless a real included file failed.
                    if exc.template_name:
                        raise
                    raise YAMLParseError(exc.message, line=_item_source_line(item)) from exc
                continue
            nodes.extend(_process_file_item(
                item,
                context,
                include_stack,
                source_template,
                allow_missing_templates,
            ))
        except YAMLParseError as exc:
            if exc.template_name or exc.line is not None:
                raise
            line = _item_source_line(item, exc.message)
            if line is None:
                raise
            raise YAMLParseError(exc.message, line=line) from exc
    return nodes


def _item_source_line(item, message="") -> int | None:
    if isinstance(item, _SourceMapping):
        keyword = re.search(r'Unknown keyword "([^"]+)"', message)
        if keyword and keyword.group(1) in item.key_lines:
            return item.key_lines[keyword.group(1)]
        for key in ("project_template", "file_template", "folder_template", "template", "python"):
            if key in item:
                return item.value_lines.get(key, item.source_line)
        return item.source_line
    return getattr(item, "source_line", None)


def build_file_tree(
    yaml_data: Optional[Any],
    context: Dict[str, str],
    include_stack: Optional[List[str]] = None,
    allow_missing_templates: bool = False,
) -> Optional[FileNode]:
    """
    Build a file tree from parsed YAML data.
    Returns the root FileNode or None if no files section.
    """
    files = _extract_file_items(yaml_data)
    if files is None:
        return None
    if include_stack is None:
        include_stack = []
    
    # Determine project name
    project_name = context.get('title', 'Project') or "Project"
    
    project_name = sanitize_filename(project_name)
    
    # Build root node
    root = FileNode(name=project_name, is_folder=True)
    
    # Process files list
    root.children.extend(_collect_nodes(
        files,
        context,
        include_stack,
        allow_missing_templates=allow_missing_templates,
    ))
    
    return root


def _normalize_token_value(value: Any) -> str:
    """Normalize YAML values that might be token mappings into strings."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and len(value) == 1:
        key, mapped_value = next(iter(value.items()))
        if mapped_value is None:
            if isinstance(key, _SourceText):
                return _SourceText(f"{{{key}}}", key.source_line, f"{{{key.source_text}}}")
            return f"{{{key}}}"
    if value is None:
        return ""
    return str(value)


def _run_python_items(code: str, context: Dict[str, str], template_name: str) -> List[Any]:
    """Execute Python using the same result/print conventions as file snippets."""
    try:
        result = _execute_python(code, context)
    except Exception as exc:
        raise YAMLParseError(f'Python item error in "{template_name}": {exc}') from exc
    if result is None:
        return []
    if isinstance(result, list):
        return result
    if isinstance(result, str):
        data, error = parse_yaml(result)
        if error:
            raise YAMLParseError(f'Invalid YAML from python block in "{template_name}": {error}')
        items = _extract_file_items(data)
        if items is not None:
            return items
    raise YAMLParseError(f'Python block must produce a list in "{template_name}".')


def _with_file_context(context: Dict[str, str], filename: str) -> TokenContext:
    file_path = Path(filename)
    overrides = {
        "filename": filename,
        "file_stem": file_path.stem,
        "file_ext": file_path.suffix,
    }
    return _with_context_overrides(context, overrides)


def _process_file_item(
    item: Any,
    context: Dict[str, str],
    include_stack: List[str],
    source_template: str | None = None,
    allow_missing_templates: bool = False,
) -> List[FileNode]:
    """Process a single file/folder item from the YAML."""
    if not isinstance(item, dict):
        return []

    # These common misspellings otherwise look like shorthand folder names,
    # producing an unrelated folder error before the referenced file is read.
    for key in ("file-template", "folder-template", "project-template"):
        if key in item and not (len(item) == 1 and isinstance(item[key], list)):
            raise YAMLParseError(
                f'Unknown keyword "{key}". Use "{key.replace("-", "_")}" (with an underscore).'
            )

    if 'project_template' in item:
        template_name = substitute_tokens(
            _normalize_token_value(item['project_template']),
            context
        ).strip()
        if not template_name:
            return []
        if template_name in include_stack:
            chain = " -> ".join(include_stack + [template_name])
            raise YAMLParseError(f"Recursive project template include: {chain}")
        content = library.load_project_template(template_name)
        if content is None:
            if allow_missing_templates:
                return []
            raise YAMLParseError(f'Project template "{template_name}" not found.')
        data, error = parse_yaml(content)
        if error:
            template_line = _extract_error_line(error)
            raise YAMLParseError(
                f'Invalid YAML in project template "{template_name}": {error}',
                template_name=template_name,
                template_line=template_line,
                template_kind="project_template",
            )
        file_items = _extract_file_items(data)
        if file_items is None:
            raise YAMLParseError(f'Project template "{template_name}" has no file list.')
        overrides = {}
        if "title" in item:
            overrides["title"] = substitute_tokens(
                _normalize_token_value(item["title"]),
                context,
            )
        if "description" in item:
            overrides["description"] = substitute_tokens(
                _normalize_token_value(item["description"]),
                context,
            )
        include_context = (
            _with_context_overrides(context, overrides) if overrides else context
        )
        try:
            return _collect_nodes(
                file_items,
                include_context,
                include_stack + [template_name],
                source_template=template_name,
                allow_missing_templates=allow_missing_templates,
            )
        except Exception as exc:
            raise _decorate_template_error(
                exc,
                template_name,
                content,
                "project template",
            ) from exc
    
    if 'file_template' in item:
        template_name = substitute_tokens(_normalize_token_value(item['file_template']), context).strip()
        if not template_name:
            return []
        filename = sanitize_filename(Path(template_name).name)
        return [_file_template_node(
            template_name, filename, context, source_template, allow_missing_templates,
        )]

    if 'folder_template' in item:
        folder_name = substitute_tokens(_normalize_token_value(item['folder_template']), context).strip()
        if not folder_name:
            return []
        return _folder_template_nodes(folder_name, context, source_template, allow_missing_templates)

    if 'file' in item:
        filename = sanitize_filename(substitute_tokens(_normalize_token_value(item['file']), context))
        if 'content' not in item and 'template' in item:
            template_name = substitute_tokens(_normalize_token_value(item['template']), context).strip()
            return [_file_template_node(
                template_name, filename, context, source_template, allow_missing_templates,
            )]
        content = substitute_tokens(_normalize_token_value(item.get('content', '')), _with_file_context(context, filename))
        return [FileNode(name=filename, content=content, source_template=source_template)]

    if 'folder' in item:
        foldername = sanitize_filename(substitute_tokens(_normalize_token_value(item['folder']), context))
        folder = FileNode(name=foldername, is_folder=True, source_template=source_template)
        if 'template' in item:
            template_name = substitute_tokens(_normalize_token_value(item['template']), context).strip()
            folder.children.extend(_folder_template_nodes(
                template_name, context, source_template, allow_missing_templates,
            ))
        contents = item.get('contents', [])
        if isinstance(contents, list):
            folder.children.extend(_collect_nodes(
                contents, context, include_stack, source_template=source_template,
                allow_missing_templates=allow_missing_templates,
            ))
        return [folder]

    if len(item) == 1:
        key, value = next(iter(item.items()))
        key_text = _normalize_token_value(key)
        token_probe = None
        if re.search(r'\{\s*[mM][pP]\s*:', key_text):
            token_probe = key_text
        elif re.match(r'^[mM][pP]\s*:', key_text):
            token_probe = f"{{{key_text}}}"
        if token_probe:
            substitute_tokens(token_probe, context)
        folder_key = substitute_tokens(key_text, context)
        if isinstance(value, list):
            foldername = sanitize_filename(folder_key)
            folder = FileNode(
                name=foldername,
                is_folder=True,
                source_template=source_template,
            )
            folder.children.extend(_collect_nodes(
                value,
                context,
                include_stack,
                source_template=source_template,
                allow_missing_templates=allow_missing_templates,
            ))
            return [folder]
        raise YAMLParseError(f'Invalid shorthand folder for "{key}".')

    return []


def generate_project(
    root: FileNode,
    output_path: Path | str,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    conflict_callback: Optional[Callable[[Path, Path, bool], str]] = None,
    cancellation_callback: Optional[Callable[[], bool]] = None,
) -> Tuple[bool, str]:
    """
    Generate the project files to disk.
    Generates children of root directly into output_path (no project folder wrapper).
    Returns (success, message).
    """
    output_path = Path(output_path).expanduser().resolve()

    class GenerationCancelled(Exception):
        pass

    def check_cancelled():
        if cancellation_callback and cancellation_callback():
            raise GenerationCancelled()

    def _next_available_path(path: Path) -> Path:
        stem = path.stem
        suffix = path.suffix
        parent = path.parent
        index = 1
        while True:
            candidate = parent / f"{stem} ({index}){suffix}"
            if not candidate.exists():
                return candidate
            index += 1

    def write_file_atomically(node: FileNode, target_path: Path, overwrite_directory: bool):
        """Keep the previous file intact until the complete replacement is ready."""
        temporary = target_path.parent / f".makeproject-{uuid.uuid4().hex}.tmp"
        directory_backup = None
        try:
            # O_EXCL avoids a name race; 0666 observes the user's process umask.
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
            with os.fdopen(descriptor, "wb") as stream:
                if target_path.is_file() and not target_path.is_symlink():
                    os.fchmod(stream.fileno(), target_path.stat().st_mode & 0o7777)
                content = node.content if isinstance(node.content, bytes) else node.content.encode("utf-8")
                stream.write(content)
            check_cancelled()
            if overwrite_directory and target_path.is_dir() and not target_path.is_symlink():
                # Preserve the directory for rollback until the staged file is installed.
                directory_backup = target_path.parent / f".makeproject-backup-{uuid.uuid4().hex}"
                target_path.rename(directory_backup)
            try:
                os.replace(temporary, target_path)
            except BaseException:
                if directory_backup is not None and not target_path.exists():
                    directory_backup.rename(target_path)
                    directory_backup = None
                raise
            if directory_backup is not None:
                shutil.rmtree(directory_backup)
        finally:
            temporary.unlink(missing_ok=True)

    try:
        def validate_node(node: FileNode):
            if (
                not isinstance(node.name, str)
                or node.name in ("", ".", "..")
                or Path(node.name).name != node.name
                or "\x00" in node.name
                or "\\" in node.name
            ):
                raise ValueError(f"Invalid generated filename: {node.name!r}")
            for child in node.children:
                validate_node(child)

        # Validate the entire tree before creating any files.
        for child in root.children:
            validate_node(child)
        total_files = root.file_count()
        files_created = [0]  # Use list to allow modification in nested function
        
        def create_node(node: FileNode, parent_path: Path):
            check_cancelled()
            current_path = parent_path / node.name
            
            if node.is_folder:
                if current_path.exists() and conflict_callback:
                    decision = conflict_callback(current_path, output_path, True)
                    check_cancelled()
                    if decision == "cancel":
                        raise GenerationCancelled()
                    if decision == "skip":
                        return
                    if decision == "keep":
                        current_path = _next_available_path(current_path)
                    if decision == "overwrite":
                        if current_path.is_dir() and not current_path.is_symlink():
                            shutil.rmtree(current_path)
                        else:
                            current_path.unlink()
                    elif decision == "merge" and current_path.is_file():
                        current_path.unlink()

                if current_path.is_symlink():
                    raise ValueError(f"Cannot generate through a symbolic link: {current_path}")
                check_cancelled()
                current_path.mkdir(parents=True, exist_ok=True)
                for child in node.children:
                    create_node(child, current_path)
            else:
                target_path = current_path
                overwrite_confirmed = False
                if target_path.exists() and conflict_callback:
                    decision = conflict_callback(target_path, output_path, False)
                    check_cancelled()
                    if decision == "cancel":
                        raise GenerationCancelled()
                    if decision == "keep":
                        target_path = _next_available_path(target_path)
                    if decision == "skip":
                        return
                    overwrite_confirmed = decision == "overwrite"
                if target_path.is_symlink() and not overwrite_confirmed:
                    raise ValueError(f"Cannot write through a symbolic link: {target_path}")
                check_cancelled()
                # Ensure parent exists
                target_path.parent.mkdir(parents=True, exist_ok=True)
                write_file_atomically(node, target_path, overwrite_confirmed)
                files_created[0] += 1
                
                if progress_callback:
                    progress_callback(files_created[0], total_files)
        
        # Generate children directly into output_path (skip root wrapper)
        check_cancelled()
        for child in root.children:
            create_node(child, output_path)
        
        return True, f"Project created in: {output_path}"
    
    except GenerationCancelled:
        return False, "Generation cancelled."
    except Exception as e:
        return False, f"Error creating project: {str(e)}"


# Default YAML template for new projects
DEFAULT_YAML = '''# ---
# description: Template description shown as tooltip.
# fields:
#   - token: email
#     label: Contact Email
#     placeholder: you@example.com
#     default: you@example.com
#   - token: due_date
#     label: Due Date
#     placeholder: YYYY-MM-DD
# ---
# Example project template.
# Each item is either a file or a folder in the project.
# Tokens use {mp:token} and are case-insensitive.
# Inline Python uses {mp.py: expression} and inserts the expression's result.
#
# Explicit syntax:
# - file: filename for a generated file
# - folder: folder name
#   contents: nested items inside a folder
# - content: inline file contents (supports {mp:token})
# - template: reference a File Template by name
# - file_template: shorthand for file + template using the same name
# - project_template: include another Project Template by name
# - python: run python code that returns or prints a YAML list
- file: README.md
  content: |
    # {mp:title}
    ## Contact
    {mp:email}

    ## Inline Python example
    2 + 3 = {mp.py: 2 + 3}
    
- folder: src
  contents:
    - file: main.py
      content: |
        def main():
            print("Hello, world!")

        if __name__ == "__main__":
            main()
    - folder: tests

# Implicit syntax (folder name as the key, list of contents as the value):
# Note: for tokenized folder names, use quotes: "{mp:title}"
- "Teaching - {mp:title}":
  - Quizzes.md
  - file: lesson-plan.md
    content: |
      # Lesson Plan
  - folder: resources

# Programmatic items (python result must be a list of items):
- python: |
    result = [
      {"file": f"Quiz {i}.tex", "content": f"\\\\section*{{Quiz {i}}}\\n"}
      for i in range(3)
    ]
'''
