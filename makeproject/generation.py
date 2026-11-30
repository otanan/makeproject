"""Background generation with GUI-owned conflict dialogs and cancellation."""

from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread

from PyQt6.QtCore import QObject, pyqtSignal

from .template_engine import generate_project


@dataclass
class ConflictRequest:
    path: Path
    output_root: Path
    is_folder: bool
    decision: str = "cancel"
    ready: Event = field(default_factory=Event)


@dataclass
class GenerationResult:
    success: bool
    message: str
    error: Exception | None = None


class GenerationJob(QObject):
    progress = pyqtSignal(int)
    conflict_requested = pyqtSignal(object)
    completed = pyqtSignal(object)

    def __init__(self, builder, output_path, *, overwrite_confirmed=False, parent=None):
        super().__init__(parent)
        self._builder = builder
        self.output_path = Path(output_path)
        self._overwrite_confirmed = overwrite_confirmed
        self._cancelled = Event()
        self._choices = {}
        self._last_progress = -1
        self._thread = Thread(target=self._run, name="MakeProject generation", daemon=True)

    def start(self):
        self._thread.start()

    def cancel(self):
        self._cancelled.set()

    def _on_progress(self, current, total):
        percent = int(current * 100 / total) if total else 0
        if percent != self._last_progress:
            self._last_progress = percent
            self.progress.emit(percent)

    def _on_conflict(self, path, output_root, is_folder):
        if self._cancelled.is_set():
            return "cancel"
        if self._overwrite_confirmed:
            return "overwrite"
        if is_folder in self._choices:
            return self._choices[is_folder]
        request = ConflictRequest(path, output_root, is_folder)
        self.conflict_requested.emit(request)
        while not request.ready.wait(0.05):
            if self._cancelled.is_set():
                return "cancel"
        if self._cancelled.is_set():
            return "cancel"
        decision = request.decision
        if decision.endswith("_all"):
            decision = decision.removesuffix("_all")
            # Merge All for folders must never answer a file overwrite prompt.
            self._choices[is_folder] = decision
        return decision

    def _run(self):
        try:
            tree = self._builder()
            if self._cancelled.is_set():
                result = GenerationResult(False, "Generation cancelled.")
            elif tree is None or not tree.children:
                result = GenerationResult(False, "No files defined in the template.")
            else:
                success, message = generate_project(
                    tree, self.output_path, self._on_progress, self._on_conflict,
                    cancellation_callback=self._cancelled.is_set,
                )
                result = GenerationResult(success, message)
        except Exception as exc:
            result = GenerationResult(False, str(exc), exc)
        try:
            self.completed.emit(result)
        except RuntimeError:
            # Closing the window cancels pending writes without waiting for
            # arbitrary Python in a user template to return.
            pass
