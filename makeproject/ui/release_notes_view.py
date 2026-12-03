"""A read-only, offline Markdown surface for release notes."""

from PyQt6.QtCore import QEvent, QUrl
from PyQt6.QtGui import QDesktopServices, QPalette, QTextDocument
from PyQt6.QtWidgets import QFrame, QTextBrowser

from ..styles import theme_colors


class ReleaseNotesBrowser(QTextBrowser):
    """Render notes without HTML or loading resources referenced by a release."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("releaseNotesBrowser")
        self.setAccessibleName("Release notes")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.document().setDocumentMargin(4)
        self.anchorClicked.connect(self._open_link)
        self._apply_document_style()

    def loadResource(self, resource_type, name):
        # Notes can come from GitHub. Images, CSS, and local file resources are
        # unnecessary here and must not be loaded as a side effect of reading.
        return None

    def set_notes(self, markdown):
        features = (QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                    | QTextDocument.MarkdownFeature.MarkdownNoHTML)
        self.document().setMarkdown(markdown, features)
        self.verticalScrollBar().setValue(0)

    def _open_link(self, url: QUrl):
        if url.isValid() and url.scheme().lower() in ("https", "http") and url.host():
            QDesktopServices.openUrl(url)

    def _apply_document_style(self):
        dark = self.palette().color(QPalette.ColorRole.Base).lightness() < 128
        accent = theme_colors(dark)["accent"]
        self.document().setDefaultStyleSheet(
            "h1, h2, h3 { font-weight: 600; margin-top: 14px; margin-bottom: 6px; }"
            "p { margin-top: 5px; margin-bottom: 8px; }"
            "li { margin-top: 4px; margin-bottom: 4px; }"
            f"a {{ color: {accent}; }}"
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self._apply_document_style()
