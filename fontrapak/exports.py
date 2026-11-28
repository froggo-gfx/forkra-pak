"""Font export in a worker process with dialogs on the desktop window. `exportFontToPath` stays a
top-level multiprocessing target; Pak polls it."""

import multiprocessing
import os
import pathlib
import tempfile

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from .font_operations import exportFileTypes, exportFontToPath

POLL_MS = 100

fileTypesMapping = {
    f"{name} (*.{extension})": f".{extension}" for name, extension in exportFileTypes
}
extensionMapping = {v: k for k, v in fileTypesMapping.items()}


class ExportController(QObject):
    finished = pyqtSignal(bool, str)  # ok, error ("cancelled" when cancelled)

    def __init__(self, parent, settings, process_factory=multiprocessing.Process):
        super().__init__(parent)
        self.dialog_parent = parent
        self.settings = settings
        self.process_factory = process_factory
        self.process = None
        self._cancelled = False
        self._log_path = None
        self._progress = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    def is_busy(self):
        return self.process is not None

    def export_as(self, path, options):
        if self.is_busy():
            QMessageBox.information(
                self.dialog_parent,
                "Export in progress",
                "Wait for the current export to finish.",
            )
            return
        source = pathlib.Path(path)
        extension = options["format"]
        folder = self.settings.value("activeFolder", os.path.expanduser("~"))
        dest, fileType = QFileDialog.getSaveFileName(
            self.dialog_parent,
            "Export font...",
            os.path.join(folder, source.stem),
            extensionMapping["." + extension],
        )
        if not dest:
            return
        suffix = fileTypesMapping[fileType]
        if not dest.endswith(suffix):
            dest += suffix
        self.settings.setValue("activeFolder", os.path.dirname(dest))
        dest = pathlib.Path(dest)
        if dest == source:
            self.show_error(
                "Cannot export font",
                "The destination file cannot be the same as the source file",
            )
            return
        self.start(source, dest, extension)

    def start(self, source, dest, extension):
        assert not self.is_busy()
        handle, self._log_path = tempfile.mkstemp(suffix=".log")
        os.close(handle)
        self._cancelled = False
        self.process = self.process_factory(
            target=exportFontToPath,
            args=(source, dest, extension, self._log_path),
        )
        self.process.start()
        self._progress = QProgressDialog(
            f"Exporting “{os.path.basename(dest)}”",
            "Cancel",
            0,
            0,
            self.dialog_parent,
        )
        self._progress.setWindowTitle(f"Export as {extension}")
        # Stays busy until the worker has exited.
        self._progress.canceled.connect(self.cancel)
        self._progress.show()
        self._timer.start()

    def cancel(self):
        """Windows has no SIGINT for spawned processes, so terminate; `finished` follows."""
        if self.process is None or self._cancelled:
            return
        self._cancelled = True
        self.process.terminate()

    def before_quit(self, proceed, choice=None):
        """Run `proceed` now or after the export, as chosen: "wait", "cancel-export" or
        "cancel-quit"."""
        if not self.is_busy():
            proceed()
            return
        if choice is None:
            choice = self._askQuitChoice()
        if choice == "cancel-quit":
            return

        def resume(ok, error):
            self.finished.disconnect(resume)
            proceed()

        self.finished.connect(resume)
        if choice == "cancel-export":
            self.cancel()

    def _askQuitChoice(self):
        box = QMessageBox(self.dialog_parent)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("A font is still being exported.")
        box.setInformativeText("Quit when the export has finished?")
        wait = box.addButton("Wait", QMessageBox.ButtonRole.AcceptRole)
        cancelExport = box.addButton(
            "Cancel Export", QMessageBox.ButtonRole.DestructiveRole
        )
        box.addButton("Cancel Quit", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is wait:
            return "wait"
        if clicked is cancelExport:
            return "cancel-export"
        return "cancel-quit"

    def _poll(self):
        if self.process is None or self.process.is_alive():
            return
        self._timer.stop()
        process, self.process = self.process, None
        process.join()
        if self._progress is not None:
            self._progress.canceled.disconnect(self.cancel)
            self._progress.close()
            self._progress.deleteLater()
            self._progress = None
        log = self._readLog()
        if self._cancelled:
            self.finished.emit(False, "cancelled")
        elif process.exitcode:
            lines = log.splitlines()
            reason = lines[-1] if lines else "The reason is not clear."
            self.show_error("The font could not be exported", reason, log)
            self.finished.emit(False, reason)
        else:
            self.finished.emit(True, "")

    def _readLog(self):
        try:
            with open(self._log_path, encoding="utf-8") as logFile:
                return logFile.read()
        except OSError:
            return ""
        finally:
            try:
                os.unlink(self._log_path)
            except OSError:
                pass

    def show_error(self, message, infoText, detailedText=None):
        box = QMessageBox(self.dialog_parent)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(message)
        box.setInformativeText(infoText)
        if detailedText:
            box.setDetailedText(detailedText)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()
