"""Rewrite literal template references without reformatting project YAML."""

from collections import Counter
from difflib import SequenceMatcher
import json
from pathlib import PurePosixPath
import re

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode
from yaml.tokens import ScalarToken


class ReferenceRewriteError(ValueError):
    """A reference cannot be updated without risking unrelated template text."""


_REFERENCE_KEYS = {"file_template", "folder_template", "project_template", "template"}
_DYNAMIC_TOKEN = re.compile(r"\{\s*mp(?:\.py)?\s*[:}]", re.IGNORECASE)


def _normalized_path(value):
    return PurePosixPath(value.strip().replace("\\", "/")).as_posix()


def _scalar_value(node):
    if node.tag == "tag:yaml.org,2002:str":
        return node.value
    # The engine normalizes loaded scalar values with str(), so YAML's `yes`
    # refers to a template named `True`, and `0x10` refers to `16`.
    loader = yaml.SafeLoader("")
    try:
        value = loader.construct_object(node)
    except yaml.YAMLError as exc:
        raise ReferenceRewriteError("A template reference uses an unsupported YAML tag.") from exc
    finally:
        loader.dispose()
    return "" if value is None else str(value)


def _replacement(value, reference_kind, kind, old, new):
    if _DYNAMIC_TOKEN.search(value):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    path = _normalized_path(stripped)
    if kind == "file" and reference_kind == "file" and path == old:
        replacement = new
    elif kind == "folder" and reference_kind in {"file", "folder"}:
        if path == old and reference_kind == "folder":
            replacement = new
        elif path.startswith(old + "/"):
            replacement = new + path[len(old):]
        else:
            return None
    elif kind == "project" and reference_kind == "project":
        suffix = ".yaml" if path.endswith(".yaml") else ""
        if (path[:-5] if suffix else path) != old:
            return None
        replacement = new + suffix
    elif kind == "project_folder" and reference_kind == "project" and path.startswith(old + "/"):
        replacement = new + path[len(old):]
    else:
        return None
    if stripped.startswith("./"):
        replacement = "./" + replacement
    if "\\" in stripped and "/" not in stripped:
        replacement = replacement.replace("/", "\\")
    leading = value[:len(value) - len(value.lstrip())]
    trailing = value[len(value.rstrip()):]
    return leading + replacement + trailing


def _reference_nodes(root):
    """Follow the same item contexts as the engine; file/Python contents are opaque."""
    visited = set()

    def entries(node, merge_stack=()):
        if not isinstance(node, MappingNode) or id(node) in merge_stack:
            return []
        merged, explicit = [], []
        for key, value in node.value:
            if not isinstance(key, ScalarNode):
                continue
            if key.tag == "tag:yaml.org,2002:merge":
                parents = value.value if isinstance(value, SequenceNode) else [value]
                for parent in reversed(parents):
                    merged.extend(entries(parent, (*merge_stack, id(node))))
            else:
                explicit.append((key.value, value))
        return merged + explicit

    def items(sequence):
        if not isinstance(sequence, SequenceNode) or id(sequence) in visited:
            return
        visited.add(id(sequence))
        for node in sequence.value:
            if not isinstance(node, MappingNode) or id(node) in visited:
                continue
            visited.add(id(node))
            pairs = entries(node)
            values = dict(pairs)
            if "python" in values:
                continue
            if "project_template" in values:
                selected, role = "project_template", "project"
            elif "file_template" in values:
                selected, role = "file_template", "file"
            elif "folder_template" in values:
                selected, role = "folder_template", "folder"
            elif "file" in values:
                selected, role = ("template" if "content" not in values else None), "file"
            elif "folder" in values:
                selected, role = "template", "folder"
                yield from items(values.get("contents"))
            else:
                if len(node.value) == 1:
                    yield from items(node.value[0][1])
                continue
            for key, value in pairs:
                if key == selected and isinstance(value, ScalarNode):
                    yield value, role

    if isinstance(root, MappingNode):
        root = dict(entries(root)).get("files")
    yield from items(root)


def _scalar_uses(root):
    """Count shared scalar uses, including aliases outside reference positions."""
    uses, visited = Counter(), set()

    def visit(node):
        if isinstance(node, ScalarNode):
            uses[id(node)] += 1
        elif id(node) not in visited:
            visited.add(id(node))
            if isinstance(node, SequenceNode):
                for child in node.value:
                    visit(child)
            elif isinstance(node, MappingNode):
                for key, value in node.value:
                    visit(key)
                    visit(value)

    visit(root)
    return uses


def _render_scalar(raw, token, value):
    if token.style == '"':
        return json.dumps(value, ensure_ascii=False)
    if token.style == "'":
        return "'" + value.replace("'", "''") + "'"
    if token.style in {"|", ">"}:
        # Keep the header, chomping/indent indicators, comment and surrounding
        # blank lines. Only the reference's body changes, never the next item.
        lines = raw.splitlines(keepends=True)
        body = lines[1:]
        occupied = [index for index, line in enumerate(body) if line.strip()]
        if not occupied:
            raise ReferenceRewriteError("The reference block has no editable value.")
        first, last = occupied[0], occupied[-1]
        content = body[first]
        indentation = content[:len(content) - len(content.lstrip(" \t"))]
        ending = "\r\n" if content.endswith("\r\n") else "\n" if content.endswith("\n") else ""
        return "".join(lines[:1] + body[:first] + [indentation + value.strip() + ending] + body[last + 1:])
    # A renamed item may introduce punctuation or a YAML keyword. Quote only
    # when a plain value would change its meaning, including inside flow YAML.
    try:
        safe_plain = yaml.safe_load("[" + value + "]") == [value]
    except yaml.YAMLError:
        safe_plain = False
    return value if safe_plain else json.dumps(value, ensure_ascii=False)


def rewrite_template_references(text: str, kind: str, old: str, new: str) -> str:
    """Update references to a renamed/moved library entry, preserving other text.

    ``kind`` is ``file``, ``folder`` (file-template library), ``project``, or
    ``project_folder``. File references match exactly; folder operations update
    descendant paths. Dynamic token/Python paths are left unchanged. Invalid
    YAML with possible references raises ``ReferenceRewriteError`` so a caller
    can abort before changing files. This function never reads or writes files.
    """
    if kind not in {"file", "folder", "project", "project_folder"}:
        raise ValueError(f"Unknown reference kind: {kind}")
    old, new = _normalized_path(old), _normalized_path(new)
    if old == new or not any(key in text for key in _REFERENCE_KEYS):
        return text
    from .template_engine import preprocess_yaml
    processed = preprocess_yaml(text)
    try:
        root = yaml.compose(processed, Loader=yaml.SafeLoader)
        tokens = list(yaml.scan(processed, Loader=yaml.SafeLoader))
    except yaml.YAMLError as exc:
        line = getattr(getattr(exc, "problem_mark", None), "line", None)
        location = f" on line {line + 1}" if line is not None else ""
        raise ReferenceRewriteError(f"Cannot update references in invalid YAML{location}.") from exc
    if root is None:
        return text
    scalar_tokens = {token.end_mark.index: token for token in tokens if isinstance(token, ScalarToken)}
    replacements, changed_uses = {}, Counter()
    for node, role in _reference_nodes(root):
        value = _scalar_value(node)
        replacement = _replacement(value, role, kind, old, new)
        if replacement is None or replacement == value:
            continue
        changed_uses[id(node)] += 1
        existing = replacements.get(id(node))
        if existing is not None and existing[1] != replacement:
            raise ReferenceRewriteError("A shared YAML value refers to different template libraries.")
        replacements[id(node)] = (node, replacement)
    if not replacements:
        return text
    uses = _scalar_uses(root)
    edits = []
    for node_id, (node, replacement) in replacements.items():
        if uses[node_id] > changed_uses[node_id]:
            raise ReferenceRewriteError("A reference shares a YAML anchor with other content. Give it a separate value before renaming.")
        token = scalar_tokens.get(node.end_mark.index)
        if token is None or token.start_mark.index < node.start_mark.index:
            raise ReferenceRewriteError("Cannot locate a template reference safely.")
        start, end = token.start_mark.index, token.end_mark.index
        raw = processed[start:end]
        rendered = _render_scalar(raw, token, replacement)
        edits.append((start, end, rendered))
    if processed != text:
        # Normalization only changes individual structural lines. Mapping each
        # line separately avoids a quadratic whole-document diff for long files.
        matching = []
        original_offset = processed_offset = 0
        for original_line, processed_line in zip(text.splitlines(keepends=True), processed.splitlines(keepends=True)):
            if original_line == processed_line:
                matching.append((processed_offset, processed_offset + len(processed_line), original_offset))
            else:
                for block in SequenceMatcher(None, original_line, processed_line, autojunk=False).get_matching_blocks():
                    if block.size:
                        matching.append((processed_offset + block.b, processed_offset + block.b + block.size, original_offset + block.a))
            original_offset += len(original_line)
            processed_offset += len(processed_line)

        def original_index(index):
            for start, end, original_start in matching:
                if start <= index <= end:
                    return original_start + index - start
            raise ReferenceRewriteError("Cannot preserve the formatting around a template reference.")

        mapped = []
        for start, end, value in edits:
            original_start, original_end = original_index(start), original_index(end)
            if text[original_start:original_end] != processed[start:end]:
                raise ReferenceRewriteError("Cannot preserve the formatting of a template reference.")
            mapped.append((original_start, original_end, value))
        edits = mapped
    for start, end, value in sorted(edits, reverse=True):
        text = text[:start] + value + text[end:]
    return text
