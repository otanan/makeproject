"""Copy Finder imports off the GUI thread, returning one batch result."""

from PyQt6.QtCore import QObject, QRunnable, pyqtSignal

from ..file_imports import import_path


class ImportSignals(QObject):
    finished = pyqtSignal(object, object)


class FileImportJob(QRunnable):
    def __init__(self, sources, folder):
        super().__init__()
        self.sources = tuple(sources)
        self.folder = folder
        self.signals = ImportSignals()

    def run(self):
        imported, errors = [], []
        for source in self.sources:
            try:
                imported.append(import_path(source, self.folder))
            except (OSError, ValueError) as exc:
                errors.append(f"{source.name}: {exc}")
        self.signals.finished.emit(imported, errors)
