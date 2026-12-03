"""A dated, searchable release history matching the approved timeline preview."""

from datetime import date as calendar_date
import math

from packaging.version import Version

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QColor, QFont, QIcon, QKeySequence, QPainter, QPalette, QPen, QPixmap,
    QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat, QTextOption,
)
from PyQt6.QtWidgets import (
    QAbstractSlider, QApplication, QDialog, QFrame, QHBoxLayout, QLabel,
    QLayout, QLineEdit, QPushButton, QScrollArea, QSizeGrip, QSizePolicy,
    QVBoxLayout, QWidget,
)

from .. import __version__, library
from ..changelog import load_changelog
from ..styles import theme_colors
from .dialog_utils import style_default_dialog_button
from .release_notes_view import ReleaseNotesBrowser
from .title_bar import DialogTitleBar


def _date_label(value, short=False):
    value = calendar_date.fromisoformat(value)
    month = value.strftime("%b" if short else "%B")
    return f"{month} {value.day}" if short else f"{month} {value.day}, {value.year}"


class _FlowLayout(QLayout):
    """Let date shortcuts wrap without pushing the dialog beyond its width."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(5)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect, measuring):
        x, y, row_height = rect.x(), rect.y(), 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint()
            if x > rect.x() and x + size.width() > rect.right() + 1:
                x = rect.x()
                y += row_height + self.spacing()
                row_height = 0
            if not measuring:
                item.setGeometry(QRect(QPoint(x, y), size))
            x += size.width() + self.spacing()
            row_height = max(row_height, size.height())
        return y + row_height - rect.y()


class _TimelineNotes(ReleaseNotesBrowser):
    """Safe Markdown that grows with its text, leaving scrolling to the history."""

    def __init__(self, markdown, parent=None):
        super().__init__(parent)
        self.setObjectName("timelineNotes")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setIndentWidth(20)
        self._height_pending = False
        self.set_notes(markdown)
        self.document().documentLayout().documentSizeChanged.connect(self._schedule_height)

    def configure(self, body_size, colors):
        document = self.document()
        font = self.font()
        font.setPixelSize(body_size)
        document.setDefaultFont(font)
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.SelectionType.Document)
        base = QTextCharFormat()
        base.setProperty(QTextFormat.Property.FontPixelSize, body_size)
        base.setForeground(QColor(colors["text"]))
        cursor.mergeCharFormat(base)
        block = document.begin()
        while block.isValid():
            cursor = QTextCursor(block)
            formatting = block.blockFormat()
            heading = formatting.headingLevel()
            formatting.setNonBreakableLines(False)
            formatting.setLineHeight((body_size - 1 if heading else body_size) * 1.5,
                                     QTextBlockFormat.LineHeightTypes.FixedHeight.value)
            formatting.setTopMargin(12 if heading else 5)
            formatting.setBottomMargin(4 if heading else 0)
            cursor.setBlockFormat(formatting)
            if heading:
                cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
                style = cursor.charFormat()
                style.clearProperty(QTextFormat.Property.FontSizeAdjustment)
                style.setProperty(QTextFormat.Property.FontPixelSize, body_size - 1)
                style.setFontWeight(QFont.Weight.Medium)
                style.setForeground(QColor(colors["muted"]))
                cursor.setCharFormat(style)
            fragment = block.begin()
            while not fragment.atEnd():
                span = fragment.fragment()
                style = span.charFormat()
                if style.isAnchor() or style.fontWeight() >= QFont.Weight.DemiBold:
                    span_cursor = QTextCursor(document)
                    span_cursor.setPosition(span.position())
                    span_cursor.setPosition(span.position() + span.length(), QTextCursor.MoveMode.KeepAnchor)
                    if style.isAnchor():
                        style.setForeground(QColor(colors["accent"]))
                        style.setFontUnderline(True)
                    if style.fontWeight() >= QFont.Weight.DemiBold:
                        style.setFontWeight(QFont.Weight.DemiBold)
                    span_cursor.setCharFormat(style)
                fragment += 1
            block = block.next()
        self._schedule_height()

    def _schedule_height(self, *_):
        if not self._height_pending:
            self._height_pending = True
            QTimer.singleShot(0, self._fit_height)

    def _fit_height(self):
        self._height_pending = False
        self.document().setTextWidth(max(1, self.viewport().width()))
        height = max(1, math.ceil(self.document().size().height()))
        if self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_height()

    def wheelEvent(self, event):
        # A release's notes must never consume wheel input in a hidden scrollbar.
        event.ignore()

    def keyPressEvent(self, event):
        actions = {
            Qt.Key.Key_Down: QAbstractSlider.SliderAction.SliderSingleStepAdd,
            Qt.Key.Key_Up: QAbstractSlider.SliderAction.SliderSingleStepSub,
            Qt.Key.Key_Space: QAbstractSlider.SliderAction.SliderPageStepAdd,
            Qt.Key.Key_PageDown: QAbstractSlider.SliderAction.SliderPageStepAdd,
            Qt.Key.Key_PageUp: QAbstractSlider.SliderAction.SliderPageStepSub,
            Qt.Key.Key_Home: QAbstractSlider.SliderAction.SliderToMinimum,
            Qt.Key.Key_End: QAbstractSlider.SliderAction.SliderToMaximum,
        }
        if event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.ShiftModifier:
            self.window().scroll_area.verticalScrollBar().triggerAction(QAbstractSlider.SliderAction.SliderPageStepSub)
            event.accept()
            return
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in actions:
            self.window().scroll_area.verticalScrollBar().triggerAction(actions[event.key()])
            event.accept()
            return
        super().keyPressEvent(event)


class ReleaseEntry(QWidget):
    """One version within a date group; notes keep their original Markdown."""

    def __init__(self, release, parent=None):
        super().__init__(parent)
        self.setObjectName("releaseEntry")
        self.release = release
        self.searchable = " ".join((release.version, release.date, _date_label(release.date), release.markdown)).casefold()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = QHBoxLayout()
        heading.setSpacing(9)
        self.version_label = QLabel(f"Version {release.version}")
        self.version_label.setObjectName("releaseVersion")
        self.version_label.setTextFormat(Qt.TextFormat.PlainText)
        heading.addWidget(self.version_label)
        self.installed_badge = None
        if Version(release.version) == Version(__version__):
            self.installed_badge = QLabel("Installed")
            self.installed_badge.setObjectName("installedBadge")
            heading.addWidget(self.installed_badge)
        heading.addStretch(1)
        layout.addLayout(heading)
        layout.addSpacing(12)
        self.notes_browser = _TimelineNotes(release.markdown, self)
        layout.addWidget(self.notes_browser)


class DateGroup(QWidget):
    """A date separator, its release count, and all matching version entries."""

    def __init__(self, date, parent=None):
        super().__init__(parent)
        self.setObjectName("dateGroup")
        self.date = date
        self.releases = []
        self.button = QPushButton(_date_label(date, short=True))
        self.button.setObjectName("dateShortcut")
        self.button.setProperty("date", date)
        self.button.setProperty("activeDate", False)
        self.button.setAccessibleName(f"Jump to {_date_label(date)}")
        self.button.setAutoDefault(False)
        self.button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        divider = QFrame()
        divider.setObjectName("dateDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        header = QHBoxLayout()
        header.setContentsMargins(0, 16, 0, 14)
        header.setSpacing(12)
        title = QLabel(_date_label(date))
        title.setObjectName("dateHeading")
        title.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(title)
        self.count_label = QLabel()
        self.count_label.setObjectName("dateReleaseCount")
        header.addStretch(1)
        header.addWidget(self.count_label)
        layout.addLayout(header)
        self.entries_layout = QVBoxLayout()
        self.entries_layout.setContentsMargins(0, 0, 0, 0)
        self.entries_layout.setSpacing(26)
        layout.addLayout(self.entries_layout)

    def add_release(self, release):
        entry = ReleaseEntry(release, self)
        self.releases.append(entry)
        self.entries_layout.addWidget(entry)


class ChangelogDialog(QDialog):
    """Read all release notes chronologically without changing a version picker."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("changelogDialog")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("What’s new")
        self.setMinimumSize(420, 430)
        self.resize(680, 700)
        self._ui_size = library.get_ui_font_size()
        self._styling = False
        self._style_pending = False
        self._ready = False
        self.date_groups = []

        self.container = QWidget()
        self.container.setObjectName("dialogContainer")
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)
        title_bar = DialogTitleBar("What’s new", self.container)
        title_bar.setFixedHeight(38)
        title_bar.layout().setContentsMargins(16, 0, 16, 0)
        title_bar.layout().setSpacing(12)
        title_bar.close_clicked.connect(self.reject)
        container_layout.addWidget(title_bar)

        header = QVBoxLayout()
        # Qt's label baselines sit slightly lower than the approved browser
        # rendering; compensate here so the visible controls line up.
        header.setContentsMargins(26, 19, 26, 12)
        header.setSpacing(0)
        self.heading_label = QLabel("What’s new in MakeProject")
        self.heading_label.setObjectName("historyHeading")
        self.heading_label.setWordWrap(True)
        header.addWidget(self.heading_label)
        header.addSpacing(3)
        self.version_label = QLabel(f"Installed version {__version__} · Newest first")
        self.version_label.setObjectName("historySubtitle")
        self.version_label.setWordWrap(True)
        header.addWidget(self.version_label)
        header.addSpacing(13)
        self.search_field = QLineEdit()
        self.search_field.setObjectName("historySearch")
        self.search_field.setPlaceholderText("Search features, fixes, or versions…")
        self.search_field.setAccessibleName("Search release history")
        self.search_field.installEventFilter(self)
        self._search_icon = self.search_field.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
        header.addWidget(self.search_field)
        header.addSpacing(10)
        self.date_navigation = QWidget()
        self.date_navigation.setObjectName("dateNavigation")
        self._date_layout = _FlowLayout(self.date_navigation)
        jump_label = QLabel("Jump to")
        jump_label.setObjectName("dateJumpLabel")
        jump_label.setToolTip("Recent matching dates")
        self._date_layout.addWidget(jump_label)
        header.addWidget(self.date_navigation)
        container_layout.addLayout(header)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("historyScroll")
        self.scroll_area.setAccessibleName("Releases, newest first")
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.scroll_area.installEventFilter(self)
        self.scroll_area.viewport().installEventFilter(self)
        self.content_widget = QWidget()
        self.content_widget.setObjectName("historyContent")
        content = QVBoxLayout(self.content_widget)
        # Reserve the 8px scrollbar outside the content's 26px right inset.
        content.setContentsMargins(26, 0, 18, 24)
        content.setSpacing(28)
        self.scroll_area.setWidget(self.content_widget)
        container_layout.addWidget(self.scroll_area, 1)

        try:
            self._releases = load_changelog()
        except (OSError, ValueError):
            self._releases = []
        for release in self._releases:
            group = next((group for group in self.date_groups if group.date == release.date), None)
            if group is None:
                group = DateGroup(release.date, self.content_widget)
                group.button.clicked.connect(lambda checked=False, target=group: self._jump_to_date(target))
                self.date_groups.append(group)
                self._date_layout.addWidget(group.button)
                content.addWidget(group)
            group.add_release(release)
        self.empty_label = QLabel()
        self.empty_label.setObjectName("historyEmpty")
        self.empty_label.setWordWrap(True)
        content.addWidget(self.empty_label)
        content.addStretch(1)
        self.date_navigation.setVisible(bool(self.date_groups))

        footer = QHBoxLayout()
        footer.setContentsMargins(26, 12, 26, 16)
        footer.setSpacing(12)
        self.status_label = QLabel()
        self.status_label.setObjectName("historyStatus")
        self.status_label.setWordWrap(True)
        footer.addWidget(self.status_label, 1)
        self.close_button = QPushButton("Done")
        self.close_button.setObjectName("historyDone")
        style_default_dialog_button(self.close_button)
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        container_layout.addLayout(footer)
        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(14, 14)
        self._grip.raise_()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.container)

        self.search_field.textChanged.connect(self._filter)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self._update_current_date)
        self.scroll_area.verticalScrollBar().rangeChanged.connect(self._update_current_date)
        self._find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self._find_shortcut.activated.connect(self._focus_search)
        self._ready = True
        self._apply_style()
        self._filter()
        self.close_button.setFocus()

    def _focus_search(self):
        self.search_field.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_field.selectAll()

    def _filter(self, *_):
        query = self.search_field.text().strip().casefold()
        total = 0
        shortcuts = 0
        for group in self.date_groups:
            count = 0
            for entry in group.releases:
                matches = query in entry.searchable
                entry.setVisible(matches)
                count += matches
            group.setVisible(count > 0)
            group.button.setVisible(count > 0 and shortcuts < 4)
            shortcuts += bool(count)
            group.count_label.setText(f"{count} {'release' if count == 1 else 'releases'}")
            total += count
        self.empty_label.setVisible(total == 0)
        self.empty_label.setText(
            "No matching releases. Try a feature name or version number."
            if self._releases else "Release history is not available in this copy of MakeProject."
        )
        self.status_label.setText(
            f"{total} matching {'release' if total == 1 else 'releases'}" if query
            else f"{total} releases · Available offline" if self._releases else "Release history unavailable"
        )
        self._date_layout.invalidate()
        self.date_navigation.updateGeometry()
        self.content_widget.layout().activate()
        self.scroll_area.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self._update_current_date)

    def _jump_to_date(self, group):
        if not group.isHidden():
            self.content_widget.layout().activate()
            self.scroll_area.verticalScrollBar().setValue(group.pos().y())
            self._update_current_date()

    def _update_current_date(self, *_):
        visible = [group for group in self.date_groups if not group.isHidden()]
        bar = self.scroll_area.verticalScrollBar()
        current = visible[0] if visible else None
        for group in visible:
            if group.pos().y() <= bar.value() + 35:
                current = group
        if visible and bar.maximum() > 0 and bar.value() >= bar.maximum() - 1:
            current = visible[-1]
        for group in self.date_groups:
            active = group is current
            if group.button.property("activeDate") != active:
                group.button.setProperty("activeDate", active)
                group.button.style().unpolish(group.button)
                group.button.style().polish(group.button)
                group.button.update()

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.KeyPress and hasattr(self, "scroll_area")
                and watched in (self.scroll_area, self.scroll_area.viewport())):
            if event.key() == Qt.Key.Key_Space and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
                action = (QAbstractSlider.SliderAction.SliderPageStepSub
                          if event.modifiers() == Qt.KeyboardModifier.ShiftModifier
                          else QAbstractSlider.SliderAction.SliderPageStepAdd)
                self.scroll_area.verticalScrollBar().triggerAction(action)
                return True
        if watched is self.search_field and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape and self.search_field.text():
                self.search_field.clear()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_grip"):
            self._grip.move(self.width() - self._grip.width() - 2, self.height() - self._grip.height() - 2)

    def changeEvent(self, event):
        super().changeEvent(event)
        if not getattr(self, "_ready", False) or self._styling:
            return
        if event.type() in (QEvent.Type.ApplicationFontChange, QEvent.Type.FontChange):
            self._ui_size = max(9, QApplication.font().pointSize())
        if event.type() in (QEvent.Type.ApplicationFontChange, QEvent.Type.FontChange, QEvent.Type.PaletteChange,
                            QEvent.Type.ApplicationPaletteChange, QEvent.Type.StyleChange):
            if not self._style_pending:
                self._style_pending = True
                QTimer.singleShot(0, self._apply_style)

    def _apply_style(self):
        self._style_pending = False
        self._styling = True
        dark = self.container.palette().color(QPalette.ColorRole.Window).lightness() < 128
        colors = theme_colors(dark)
        body = self._ui_size + 1
        self.setStyleSheet(f"""
            QDialog#changelogDialog QLabel {{ font-size: {body}px; color: {colors['text']}; }}
            QDialog#changelogDialog QLabel#historyHeading {{ font-size: {self._ui_size + 10}px; font-weight: 600; min-height: {math.ceil((self._ui_size + 10) * 1.5)}px; }}
            QDialog#changelogDialog QLabel#historySubtitle {{ min-height: {math.ceil(body * 1.5)}px; }}
            QDialog#changelogDialog QLabel#dateJumpLabel {{ min-height: {math.ceil(self._ui_size * 1.5 + 8)}px; }}
            QDialog#changelogDialog QLabel#historySubtitle,
            QDialog#changelogDialog QLabel#historyStatus,
            QDialog#changelogDialog QLabel#historyEmpty,
            QDialog#changelogDialog QLabel#dateReleaseCount,
            QDialog#changelogDialog QLabel#dateJumpLabel {{ color: {colors['muted']}; }}
            QDialog#changelogDialog QLabel#historyStatus,
            QDialog#changelogDialog QLabel#dateReleaseCount,
            QDialog#changelogDialog QLabel#dateJumpLabel,
            QDialog#changelogDialog QLabel#dialogTitleLabel {{ font-size: {self._ui_size}px; }}
            QDialog#changelogDialog QPushButton#closeButton {{ min-width: 12px; max-width: 12px; min-height: 12px; max-height: 12px; border-radius: 6px; }}
            QDialog#changelogDialog QLabel#dateHeading {{ font-size: {self._ui_size + 5}px; font-weight: 600; min-height: {math.ceil((self._ui_size + 5) * 1.5)}px; }}
            QDialog#changelogDialog QLabel#releaseVersion {{ font-size: {self._ui_size + 2}px; font-weight: 600; min-height: {math.ceil((self._ui_size + 2) * 1.5)}px; }}
            QDialog#changelogDialog QLabel#installedBadge {{
                font-size: {max(11, self._ui_size - 1)}px; color: {colors['accent']};
                background: {colors['selection']}; border-radius: 4px; padding: 1px 6px;
            }}
            QDialog#changelogDialog QLineEdit#historySearch {{
                font-size: {body}px; padding: 7px 5px; border-radius: 5px;
                color: {colors['text']}; background: {colors['field']};
            }}
            QDialog#changelogDialog QLineEdit#historySearch:focus {{ border-color: {colors['accent']}; }}
            QDialog#changelogDialog QPushButton#dateShortcut {{
                font-size: {self._ui_size}px; background: transparent; color: {colors['muted']};
                border: 1px solid transparent; border-radius: 4px; padding: 3px 7px; min-height: {math.ceil(self._ui_size * 1.5)}px;
            }}
            QDialog#changelogDialog QPushButton#dateShortcut:hover {{ background: {colors['field']}; color: {colors['text']}; }}
            QDialog#changelogDialog QPushButton#dateShortcut[activeDate="true"] {{ background: {colors['selection']}; color: {colors['accent']}; }}
            QDialog#changelogDialog QPushButton#dateShortcut:focus {{ border-color: {colors['accent']}; }}
            QDialog#changelogDialog QPushButton#historyDone {{ font-size: {self._ui_size}px; padding: 5px 20px; }}
            QDialog#changelogDialog QScrollArea#historyScroll,
            QDialog#changelogDialog QWidget#historyContent {{ background: {colors['background']}; border: none; }}
            QDialog#changelogDialog QTextBrowser#timelineNotes {{
                font-size: {body}px; padding: 0; margin: 0; border: none; background: transparent;
            }}
            QDialog#changelogDialog QFrame#dateDivider {{ background: {colors['border']}; border: none; }}
        """)
        ratio = self.devicePixelRatioF()
        icon = QPixmap(round(16 * ratio), round(16 * ratio))
        icon.setDevicePixelRatio(ratio)
        icon.fill(Qt.GlobalColor.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colors["muted"]), 1.2))
        painter.drawEllipse(2, 2, 8, 8)
        painter.drawLine(9, 9, 13, 13)
        painter.end()
        self._search_icon.setIcon(QIcon(icon))
        for group in self.date_groups:
            for entry in group.releases:
                entry.notes_browser.configure(body, colors)
        self._styling = False
