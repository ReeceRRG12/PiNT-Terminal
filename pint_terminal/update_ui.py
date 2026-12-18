"""Settings and launch interactions for manual application updates."""
from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtCore import QByteArray, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QProgressBar, QPushButton, QTextEdit, QVBoxLayout,
)

from . import __version__
from .shell import button, label
from .transfer_ui import format_size, reveal_file
from .updates import UpdateClient


LAUNCH_KEY = "updates/checkOnLaunch"


def checks_enabled(settings):
    return settings is not None and settings.value(LAUNCH_KEY, False, type=bool)


def download_directory():
    folder = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
    if not folder or not Path(folder).is_dir():
        raise OSError("Your Downloads folder is unavailable.")
    return Path(folder)


class ReleaseNotes(QTextEdit):
    """Display GitHub formatting without HTML, navigation or external content."""

    def __init__(self):
        super().__init__()
        self.setObjectName("releaseNotes")
        self.setAccessibleName("Release notes")
        self.setReadOnly(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setMinimumHeight(240)

    def loadResource(self, kind, url):
        return QByteArray()

    def show_notes(self, text):
        features = QTextDocument.MarkdownFeature
        self.document().setMarkdown(text, features.MarkdownDialectGitHub | features.MarkdownNoHTML)
        self.moveCursor(QTextCursor.Start)
        self.show()


class UpdateDialog(QDialog):
    def __init__(self, parent, release=None):
        super().__init__(parent)
        self.setWindowTitle("PiNT Terminal updates")
        self.setMinimumWidth(540)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.client = UpdateClient(self)
        self.client.checked.connect(self.show_release)
        self.client.downloaded.connect(self.complete)
        self.client.progress.connect(self.show_progress)
        self.client.failed.connect(self.failed)
        self.finished.connect(self.client.cancel)
        QApplication.instance().aboutToQuit.connect(self.client.cancel)
        self.release = None
        self.path = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        self.title = label("Checking for updates…", "detailTitle")
        layout.addWidget(self.title)
        self.versions = label(f"Installed   {__version__}", "muted")
        layout.addWidget(self.versions)
        self.notes_title = label("RELEASE NOTES", "heading")
        self.notes = ReleaseNotes()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName("Update download")
        for widget in (self.notes_title, self.notes, self.progress):
            layout.addWidget(widget)
            widget.hide()
        self.status = label("Contacting GitHub for the latest stable release.", "muted")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        actions.addStretch()
        self.dismiss = button("Cancel", self.reject)
        self.dismiss.setDefault(True)
        self.dismiss.setFocus()
        self.action = button("Download update", self.take_action, True)
        self.action.setAutoDefault(False)
        self.action.hide()
        actions.addWidget(self.dismiss)
        actions.addWidget(self.action)
        layout.addLayout(actions)
        if release is None:
            self.client.check()
        else:
            self.show_release(release)

    def show_release(self, release):
        self.release = release
        if release is None:
            self.title.setText("PiNT Terminal is up to date")
            self.status.setText("No newer stable release is available.")
            self.dismiss.setText("Done")
            return
        self.title.setText("Update available")
        self.versions.setText(f"Installed   {__version__}       Available   {release.version}")
        self.notes_title.show()
        self.notes.show_notes(release.notes)
        self.status.setText(f"{release.platform_label}   ·   {format_size(release.size)}\n"
                            "Save to Downloads and install manually.")
        self.dismiss.setText("Not now")
        self.action.setText("Download update")
        self.action.show()

    def take_action(self):
        if self.path is not None:
            if not reveal_file(str(self.path)):
                self.status.setText(f"Could not show the verified download. Find it at\n{self.path}")
        elif self.release is None:
            self.action.hide()
            self.title.setText("Checking for updates…")
            self.status.setText("Contacting GitHub for the latest stable release.")
            self.dismiss.setText("Cancel")
            self.client.check()
        else:
            try:
                folder = download_directory()
            except OSError as exc:
                self.failed(str(exc))
                return
            self.title.setText("Downloading update…")
            self.dismiss.setText("Cancel")
            self.action.hide()
            self.progress.setRange(0, self.release.size)
            self.progress.show()
            self.show_progress(0)
            self.client.download(self.release, folder)

    def show_progress(self, received):
        size = self.release.size
        self.progress.setValue(received)
        self.status.setText(f"{format_size(received)} of {format_size(size)}   ·   {100 * received // size}%")

    def failed(self, message):
        self.title.setText("Download failed" if self.release else "Could not check for updates")
        self.status.setText(message)
        self.progress.hide()
        self.dismiss.setText("Close")
        self.action.setText("Try again")
        self.action.show()

    def complete(self, path):
        self.path = path
        self.title.setText("Download verified")
        self.progress.hide()
        self.notes_title.hide()
        self.notes.hide()
        self.status.setText(f"File size and SHA-256 match the GitHub release.\n{path}\n\n"
                            "Finish active sessions and quit PiNT before installing manually. "
                            "Follow your operating system’s security prompts.")
        self.dismiss.setText("Done")
        self.action.setText("Show in Finder" if sys.platform == "darwin" else "Show in Explorer")
        self.action.show()
        self.adjustSize()


class UpdateNotice(QPushButton):
    """A quiet launch check which follows the user from Welcome to the workspace."""

    def __init__(self, welcome):
        super().__init__(welcome)
        self.hide()
        self.setAutoDefault(False)
        self.release = None
        self.client = UpdateClient(self)
        self.client.checked.connect(self.offer)
        self.clicked.connect(self.show_details)
        welcome.layout().addWidget(self)
        QTimer.singleShot(0, self.client.check)

    def offer(self, release):
        if release:
            self.release = release
            self.setText(f"PiNT Terminal {release.version} available   ·   View update")
            self.show()

    def move_to(self, window):
        window.update_notice = self
        window.statusBar().addPermanentWidget(self)
        self.setVisible(self.release is not None)

    def dismiss(self):
        self.client.cancel()
        self.release = None
        self.hide()

    def show_details(self):
        release = self.release
        self.dismiss()
        UpdateDialog(self.window(), release).open()
