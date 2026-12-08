"""Bounded, read-only previews using the macOS system media decoders.

The caller resolves an opaque library asset to a trusted immutable file first.
Neither the helper nor this wrapper writes to that source or follows its contents
as commands. SVG remains an image resource; PDF pages become bounded PNG images.
"""
from __future__ import annotations

import base64
import gzip
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

SVG_LIMIT = 8 * 1024 * 1024
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.tif', '.tiff', '.ico', '.icns', '.heic', '.heif', '.avif'}
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | {'.pdf', '.svg', '.svgz'}


class MediaPreviewError(ValueError):
    """A user-readable failure that leaves the original file available."""


def _helper_path() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / 'makeproject-media-preview'
    return Path(__file__).resolve().parents[1] / 'src-tauri/resources/worker/makeproject-media-preview'


def _svg_size(root: ET.Element) -> tuple[float, float]:
    box = re.split(r'[\s,]+', root.get('viewBox', '').strip())
    view_box = None
    if len(box) == 4:
        try:
            view_box = float(box[2]), float(box[3])
        except ValueError:
            pass
    units = {'': 1, 'px': 1, 'pt': 96 / 72, 'pc': 16, 'in': 96, 'cm': 96 / 2.54, 'mm': 96 / 25.4}

    def length(value: str, fallback: float) -> float:
        match = re.fullmatch(r'\s*([+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?)\s*([a-z]*)\s*', value)
        return float(match[1]) * units[match[2]] if match and match[2] in units else fallback

    width = length(root.get('width', ''), view_box[0] if view_box else 300)
    height = length(root.get('height', ''), view_box[1] if view_box else 150)
    if not all(math.isfinite(value) and 0 < value <= 1_000_000_000 for value in (width, height)):
        raise MediaPreviewError('This SVG has no visible dimensions.')
    return width, height


def _svg_preview(path: Path, compressed: bool) -> dict:
    try:
        opener = gzip.open if compressed else open
        with opener(path, 'rb') as stream:
            content = stream.read(SVG_LIMIT + 1)
        if len(content) > SVG_LIMIT:
            raise MediaPreviewError('This SVG is too large to preview.')
        root = ET.fromstring(content)
        if root.tag not in {'svg', '{http://www.w3.org/2000/svg}svg'}:
            raise MediaPreviewError('This file does not contain an SVG image.')
        width, height = _svg_size(root)
    except (ET.ParseError, OSError, EOFError, ValueError) as error:
        if isinstance(error, MediaPreviewError):
            raise
        raise MediaPreviewError('This SVG could not be displayed. The file may be damaged or unsupported.') from error
    return {'kind': 'image', 'width': width, 'height': height, 'page': 1, 'pageCount': 1,
            'dataUrl': 'data:image/svg+xml;base64,' + base64.b64encode(content).decode('ascii')}


def render_media(path: Path, *, name: str, page: int = 1, max_edge: int = 1600) -> dict:
    """Render one PDF page or image; return metadata and an inert image data URL.

    PNG output is limited to 6 MiB and four million pixels by the helper. Raster
    limits concern preview pixels only; natural dimensions preserve zoom meaning.
    """
    extension = Path(name).suffix.lower()
    if extension not in MEDIA_EXTENSIONS:
        raise MediaPreviewError('A visual preview is not available for this file type.')
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise MediaPreviewError('Choose a valid page number.')
    if isinstance(max_edge, bool) or not isinstance(max_edge, int):
        raise MediaPreviewError('Invalid preview dimensions.')
    max_edge = min(2400, max(64, max_edge))
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            raise MediaPreviewError('This file is empty or no longer available.')
    except OSError as error:
        raise MediaPreviewError('This file is no longer available for preview.') from error
    if extension in {'.svg', '.svgz'}:
        if page != 1:
            raise MediaPreviewError('This SVG has only one preview page.')
        return _svg_preview(path, extension == '.svgz')
    helper = _helper_path()
    if sys.platform != 'darwin' or not helper.is_file():
        raise MediaPreviewError('Visual previews for this format are unavailable in this build.')
    try:
        process = subprocess.run([str(helper), str(path), 'pdf' if extension == '.pdf' else 'image', str(page), str(max_edge)],
                                 capture_output=True, timeout=8, check=False)
        if process.returncode != 0:
            raise MediaPreviewError('This file could not be decoded. The file may be damaged or unsupported.')
        if len(process.stdout) > 12 * 1024 * 1024:
            raise MediaPreviewError('This preview is too large to display.')
        result = json.loads(process.stdout)
    except subprocess.TimeoutExpired as error:
        raise MediaPreviewError('This preview took too long to render. The original file is unchanged.') from error
    except (OSError, ValueError) as error:
        if isinstance(error, MediaPreviewError):
            raise
        raise MediaPreviewError('The local media decoder could not prepare this preview.') from error
    if isinstance(result, dict) and isinstance(result.get('error'), str):
        raise MediaPreviewError(result['error'])
    if not isinstance(result, dict) or not str(result.get('dataUrl', '')).startswith('data:image/png;base64,'):
        raise MediaPreviewError('The local media decoder returned an invalid preview.')
    return result
