"""Exercise real macOS decoders headlessly against disposable source bytes."""
import base64
import gzip
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from media_preview import MediaPreviewError, _helper_path, render_media


def png(width=4, height=2):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    compressor = zlib.compressobj()
    compressed = bytearray()
    row = b'\0' + b'\x35\x83\x78' * width
    for _ in range(height):
        compressed.extend(compressor.compress(row))
    compressed.extend(compressor.flush())
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', bytes(compressed)) + chunk(b'IEND', b'')


def pdf():
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Count 2 /Kids [3 0 R 5 0 R] >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Contents 4 0 R >>',
        b'<< /Length 29 >>\nstream\n0.2 0.5 0.4 rg 0 0 100 150 re f\nendstream',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 300] /Rotate 90 /Contents 6 0 R >>',
        b'<< /Length 29 >>\nstream\n0.5 0.2 0.4 rg 0 0 100 150 re f\nendstream',
    ]
    data = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f'{index} 0 obj\n'.encode() + obj + b'\nendobj\n')
    xref = len(data)
    data.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
    for offset in offsets[1:]:
        data.extend(f'{offset:010} 00000 n \n'.encode())
    data.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(data)


def png_pixel(data, x, y):
    """Decode a pixel independently of CoreGraphics to check page placement."""
    offset, compressed = 8, bytearray()
    while offset < len(data):
        length = struct.unpack_from('>I', data, offset)[0]
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        if kind == b'IHDR':
            width, _height, bits, color, *_rest = struct.unpack('>IIBBBBB', payload)
            assert bits == 8 and color in {2, 6}
            channels = 4 if color == 6 else 3
        elif kind == b'IDAT':
            compressed.extend(payload)
        offset += length + 12
    raw = zlib.decompress(compressed)
    stride = width * channels
    previous = bytearray(stride)
    for row_index in range(y + 1):
        start = row_index * (stride + 1)
        kind = raw[start]
        row = bytearray(raw[start + 1:start + 1 + stride])
        for column in range(stride):
            left = row[column - channels] if column >= channels else 0
            above = previous[column]
            diagonal = previous[column - channels] if column >= channels else 0
            if kind == 1:
                predictor = left
            elif kind == 2:
                predictor = above
            elif kind == 3:
                predictor = (left + above) // 2
            elif kind == 4:
                estimate = left + above - diagonal
                predictor = min((left, above, diagonal), key=lambda value: abs(estimate - value))
            else:
                assert kind == 0
                predictor = 0
            row[column] = (row[column] + predictor) & 255
        previous = row
    return tuple(row[x * channels:x * channels + 3])


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='makeproject-media-test-')
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def source(self, data):
        path = self.root / hashlib.sha256(data).hexdigest()
        path.write_bytes(data)
        return path

    def test_svgz_is_bounded_and_keeps_original_bytes(self):
        content = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400"><rect width="800" height="400"/></svg>'
        compressed = gzip.compress(content)
        path = self.source(compressed)
        result = render_media(path, name='diagram.svgz')
        self.assertEqual((result['width'], result['height']), (800, 400))
        self.assertEqual(base64.b64decode(result['dataUrl'].split(',', 1)[1]), content)
        self.assertEqual(path.read_bytes(), compressed)
        with patch('media_preview.SVG_LIMIT', 20):
            with self.assertRaisesRegex(MediaPreviewError, 'too large'):
                render_media(path, name='diagram.svgz')

    def test_svg_units_and_invalid_dimensions(self):
        result = render_media(self.source(b'<svg width="2in" height="1in"/>'), name='diagram.svg')
        self.assertEqual((result['width'], result['height']), (192, 96))
        for content in (b'<svg width="0" height="10"/>', b'<svg width="1e999" height="10"/>', b'<not-an-svg/>'):
            with self.assertRaises(MediaPreviewError):
                render_media(self.source(content), name='diagram.svg')

    def test_unsupported_empty_corrupt_and_page_validation(self):
        with self.assertRaisesRegex(MediaPreviewError, 'file type'):
            render_media(self.source(b'hello'), name='blob.dat')
        with self.assertRaisesRegex(MediaPreviewError, 'empty'):
            render_media(self.source(b''), name='document.pdf')
        for page in (True, 0, -1, 1.5, '1'):
            with self.assertRaisesRegex(MediaPreviewError, 'page number'):
                render_media(self.source(pdf()), name='document.pdf', page=page)
        with self.assertRaisesRegex(MediaPreviewError, 'damaged'):
            render_media(self.source(b'bad gzip'), name='document.svgz')

    @unittest.skipUnless(sys.platform == 'darwin' and _helper_path().is_file(), 'Build the macOS media helper first')
    def test_pdf_pages_rotation_and_source_integrity(self):
        content = pdf()
        path = self.source(content)
        first = render_media(path, name='document.pdf', page=1, max_edge=600)
        second = render_media(path, name='document.pdf', page=2, max_edge=600)
        self.assertEqual((first['kind'], first['pageCount'], first['width'], first['height']), ('pdf', 2, 200, 300))
        self.assertEqual((second['page'], second['width'], second['height']), (2, 300, 200))
        self.assertEqual((first['pixelWidth'], first['pixelHeight']), (400, 600))
        self.assertEqual((second['pixelWidth'], second['pixelHeight']), (600, 400))
        self.assertTrue(base64.b64decode(first['dataUrl'].split(',', 1)[1]).startswith(b'\x89PNG'))
        rendered = base64.b64decode(first['dataUrl'].split(',', 1)[1])
        # The filled rectangle covers the lower-left quarter of the PDF page;
        # it must scale with the paper instead of remaining a tiny centered mark.
        self.assertLess(max(png_pixel(rendered, 100, 450)), 220)
        self.assertEqual(png_pixel(rendered, 300, 150), (255, 255, 255))
        self.assertNotEqual(first['dataUrl'], second['dataUrl'])
        self.assertEqual(path.read_bytes(), content)
        with self.assertRaisesRegex(MediaPreviewError, 'page is not available'):
            render_media(path, name='document.pdf', page=3)
        with self.assertRaisesRegex(MediaPreviewError, 'damaged'):
            render_media(self.source(b'not PDF'), name='broken.pdf')

    @unittest.skipUnless(sys.platform == 'darwin' and _helper_path().is_file(), 'Build the macOS media helper first')
    def test_large_image_is_bounded_and_retains_natural_dimensions(self):
        content = png(4000, 2000)
        path = self.source(content)
        result = render_media(path, name='large.png', max_edge=1600)
        self.assertEqual((result['width'], result['height']), (4000, 2000))
        self.assertLessEqual(max(result['pixelWidth'], result['pixelHeight']), 1600)
        self.assertLessEqual(result['pixelWidth'] * result['pixelHeight'], 4_000_000)
        self.assertLessEqual(len(base64.b64decode(result['dataUrl'].split(',', 1)[1])), 6 * 1024 * 1024)
        self.assertEqual(path.read_bytes(), content)

    @unittest.skipUnless(sys.platform == 'darwin' and _helper_path().is_file(), 'Build the macOS media helper first')
    def test_system_tiff_heic_and_ico_decoders(self):
        original = self.root / 'original.png'
        original.write_bytes(png(32, 16))
        for format in ('tiff', 'heic'):
            converted = self.root / f'fixture.{format}'
            process = subprocess.run(['/usr/bin/sips', '-s', 'format', format, str(original), '--out', str(converted)], capture_output=True)
            self.assertEqual(process.returncode, 0, process.stderr)
            before = converted.read_bytes()
            result = render_media(converted, name=converted.name)
            self.assertEqual((result['kind'], result['width'], result['height']), ('image', 32, 16))
            self.assertEqual(converted.read_bytes(), before)
        icon_image = png(32, 32)
        icon = struct.pack('<HHH', 0, 1, 1) + struct.pack('<BBBBHHII', 32, 32, 0, 0, 1, 32, len(icon_image), 22) + icon_image
        path = self.source(icon)
        result = render_media(path, name='icon.ico')
        self.assertEqual((result['width'], result['height']), (32, 32))
        self.assertEqual(path.read_bytes(), icon)

    def test_timeout_is_a_visible_non_destructive_failure(self):
        path = self.source(png())
        with patch('media_preview.sys.platform', 'darwin'), patch('media_preview._helper_path', return_value=path), patch('media_preview.subprocess.run', side_effect=subprocess.TimeoutExpired('helper', 8)):
            with self.assertRaisesRegex(MediaPreviewError, 'too long'):
                render_media(path, name='picture.png')
        self.assertEqual(path.read_bytes(), png())


if __name__ == '__main__':
    unittest.main()
