"""Lab compatibility for project references with both YAML extensions.

The vendored formatter is unchanged. Its scalar traversal/rendering is reused;
this adapter adds .yaml/.yml matching and macOS case/Unicode equivalence. Offset
mapping mirrors the formatter so comments, quotes, aliases and opaque contents
keep the same conservative guarantees.
"""

from collections import Counter
from difflib import SequenceMatcher
from pathlib import PurePosixPath
import unicodedata

import yaml
from yaml.tokens import ScalarToken

from makeproject import refactoring as core
from makeproject.template_engine import preprocess_yaml


def _folded(path):
    return unicodedata.normalize("NFC", path).casefold()


def _project_replacement(value, old, new):
    if core._DYNAMIC_TOKEN.search(value):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    path = core._normalized_path(stripped)
    explicit = path.lower().endswith((".yaml", ".yml"))
    stem = str(PurePosixPath(path).with_suffix("")) if explicit else path
    if _folded(stem) != _folded(str(PurePosixPath(old).with_suffix(""))):
        return None
    replacement = new if explicit else str(PurePosixPath(new).with_suffix(""))
    if stripped.startswith("./"):
        replacement = "./" + replacement
    if "\\" in stripped and "/" not in stripped:
        replacement = replacement.replace("/", "\\")
    return value[:len(value) - len(value.lstrip())] + replacement + value[len(value.rstrip()):]


def _literal_replacement(value, role, kind, old, new):
    if kind == "project":
        return _project_replacement(value, old, new) if role == "project" else None
    if core._DYNAMIC_TOKEN.search(value):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    path = core._normalized_path(stripped)
    match = _folded(path)
    target = _folded(old)
    if kind == "file" and role == "file" and match == target:
        replacement = new
    elif kind == "folder" and role in {"file", "folder"}:
        if match == target and role == "folder":
            replacement = new
        elif match.startswith(target + "/"):
            # Count segments rather than Unicode code points: NFC and NFD
            # spellings can have different lengths for the same macOS path.
            replacement = new + "/" + "/".join(path.split("/")[len(old.split("/")):])
        else:
            return None
    elif kind == "project_folder" and role == "project" and match.startswith(target + "/"):
        replacement = new + "/" + "/".join(path.split("/")[len(old.split("/")):])
    else:
        return None
    if stripped.startswith("./"):
        replacement = "./" + replacement
    if "\\" in stripped and "/" not in stripped:
        replacement = replacement.replace("/", "\\")
    return value[:len(value) - len(value.lstrip())] + replacement + value[len(value.rstrip()):]


def rewrite_references(text, kind, old, new):
    if old == new or not any(key in text for key in ("file_template", "folder_template", "project_template", "template")):
        return text
    processed = preprocess_yaml(text)
    try:
        root = yaml.compose(processed, Loader=yaml.SafeLoader)
        tokens = list(yaml.scan(processed, Loader=yaml.SafeLoader))
    except yaml.YAMLError as error:
        line = getattr(getattr(error, "problem_mark", None), "line", None)
        location = f" on line {line + 1}" if line is not None else ""
        raise core.ReferenceRewriteError(f"Cannot update references in invalid YAML{location}.") from error
    if root is None:
        return text
    scalar_tokens = {token.end_mark.index: token for token in tokens if isinstance(token, ScalarToken)}
    replacements, changed_uses = {}, Counter()
    for node, role in core._reference_nodes(root):
        value = core._scalar_value(node)
        replacement = _literal_replacement(value, role, kind, old, new)
        if replacement is None or replacement == value:
            continue
        changed_uses[id(node)] += 1
        existing = replacements.get(id(node))
        if existing is not None and existing[1] != replacement:
            raise core.ReferenceRewriteError("A shared YAML value refers to different template libraries.")
        replacements[id(node)] = (node, replacement)
    if not replacements:
        return text
    uses = core._scalar_uses(root)
    edits = []
    for node_id, (node, replacement) in replacements.items():
        if uses[node_id] > changed_uses[node_id]:
            raise core.ReferenceRewriteError("A reference shares a YAML anchor with other content. Give it a separate value before renaming.")
        token = scalar_tokens.get(node.end_mark.index)
        if token is None or token.start_mark.index < node.start_mark.index:
            raise core.ReferenceRewriteError("Cannot locate a template reference safely.")
        start, end = token.start_mark.index, token.end_mark.index
        edits.append((start, end, core._render_scalar(processed[start:end], token, replacement)))
    if processed != text:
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
            raise core.ReferenceRewriteError("Cannot preserve the formatting around a template reference.")

        mapped = []
        for start, end, value in edits:
            original_start, original_end = original_index(start), original_index(end)
            if text[original_start:original_end] != processed[start:end]:
                raise core.ReferenceRewriteError("Cannot preserve the formatting of a template reference.")
            mapped.append((original_start, original_end, value))
        edits = mapped
    for start, end, value in sorted(edits, reverse=True):
        text = text[:start] + value + text[end:]
    return text
