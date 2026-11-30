"""Incremental scalar context for completion in long YAML documents."""

from PyQt6.QtCore import QObject

from ..completion import is_scalar_content, scalar_state_after_line


class YamlScalarContext(QObject):
    """Cache state after each unchanged block, independent of the highlighter.

    Only blocks preceding a requested caret are scanned. Text edits invalidate
    the changed block and its suffix, so typing within the current block does
    not repeatedly traverse a long literal/Python block above it.
    """

    def __init__(self, document, parent=None):
        super().__init__(parent if parent is not None else document)
        self._document = document
        self._states: list[int | None] = []
        document.contentsChange.connect(self._invalidate)

    def _invalidate(self, position, removed, added):
        if not self._states or not (removed or added):
            return
        position = min(max(0, position), self._document.characterCount() - 1)
        block = self._document.findBlock(position)
        first_changed = block.blockNumber() if block.isValid() else 0
        del self._states[first_changed:]

    def is_in_scalar(self, block) -> bool:
        if not block.isValid():
            return False
        number = block.blockNumber()
        if len(self._states) < number:
            current = self._document.findBlockByNumber(len(self._states))
            state = self._states[-1] if self._states else None
            while current.isValid() and current.blockNumber() < number:
                state = scalar_state_after_line(current.text(), state)
                self._states.append(state)
                current = current.next()
        previous_state = self._states[number - 1] if number > 0 else None
        return is_scalar_content(block.text(), previous_state)
