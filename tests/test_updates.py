"""Deterministic Qt network, launch, settings and manual update checks."""
import hashlib
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QSettings, Qt, QUrl, Signal
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QVBoxLayout

from pint_terminal import __version__, releases, update_storage, update_ui, updates
from pint_terminal.appearance import SettingsDialog
from pint_terminal.update_ui import LAUNCH_KEY, UpdateDialog, UpdateNotice, checks_enabled


DATA = b"Synthetic download, never run"
FILENAME = "PiNT-Terminal-99.0.0-macOS-arm64.dmg"
URL = f"https://github.com/ReeceRRG12/PiNT-Terminal/releases/download/v99.0.0/{FILENAME}"
ASSET = "https://release-assets.githubusercontent.com/github-production-release-asset/1416683083/data?sig=test"
NOTES = "Notes\n<img src='file:///private/example'>\n[link](https://example.org)"
METADATA = json.dumps({
    "tag_name": "v99.0.0", "draft": False, "prerelease": False, "body": NOTES,
    "assets": [{"name": FILENAME, "size": len(DATA), "state": "uploaded", "browser_download_url": URL,
                "digest": "sha256:" + hashlib.sha256(DATA).hexdigest()}],
}).encode()


class Reply(QObject):
    """Emit the same readyRead/finished sequence as a Qt network reply."""
    readyRead = Signal()
    finished = Signal()

    def __init__(self, request, parent):
        super().__init__(parent)
        self.request = request
        self.status = 200
        self.target = None
        self.failure = QNetworkReply.NetworkError.NoError
        self.body = b""
        self.done = self.aborted = False

    def url(self):
        return self.request.url()

    def attribute(self, key):
        return self.status if key == QNetworkRequest.Attribute.HttpStatusCodeAttribute else self.target

    def error(self):
        return self.failure

    def setReadBufferSize(self, size):
        assert 0 < size <= 1024 * 1024

    def readAll(self):
        body, self.body = self.body, b""
        return body

    def bytesAvailable(self):
        return len(self.body)

    def send(self, data):
        self.body = data
        self.readyRead.emit()

    def isFinished(self):
        return self.done

    def finish(self, body=b"", *, target=None, offline=False):
        self.body = body
        if target is not None:
            self.status, self.target = 302, QUrl(target)
        if offline:
            self.failure = QNetworkReply.NetworkError.HostNotFoundError
        self.done = True
        self.finished.emit()

    def abort(self):
        self.aborted = True
        self.finish(offline=True)


@pytest.fixture
def network(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    replies = []

    class Network(QObject):
        def get(self, request):
            assert request.url().scheme() == "https"
            policy = request.attribute(QNetworkRequest.Attribute.RedirectPolicyAttribute)
            assert policy == QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
            assert 0 < request.transferTimeout() <= 30000
            reply = Reply(request, self)
            replies.append(reply)
            return reply

    monkeypatch.setattr(updates, "QNetworkAccessManager", Network)
    monkeypatch.setattr(releases, "_target", lambda: ("macOS-arm64.dmg", "macOS · Apple Silicon"))
    monkeypatch.setattr(update_ui, "download_directory", lambda: tmp_path)
    monkeypatch.setattr(update_storage, "mark_download", lambda path: None)
    window = QMainWindow()
    window.reduce_motion = False
    window.ask_before_paste = True
    window.update_notice = None
    window.show()
    yield app, window, replies
    window.close()
    window.deleteLater()
    app.processEvents()


def test_preference_is_opt_in_local_and_reversible(network, tmp_path):
    _, window, replies = network
    settings = QSettings(str(tmp_path / "user.ini"), QSettings.IniFormat)
    settings.setValue("last_workspace", "preserved.pint")
    settings.setValue("appearance/theme", "iris")
    dialog = SettingsDialog(window, settings)
    assert not checks_enabled(settings) and LAUNCH_KEY not in settings.allKeys()
    dialog.check_on_launch.click()
    settings.sync()
    restored = QSettings(settings.fileName(), QSettings.IniFormat)
    assert checks_enabled(restored)
    reopened = SettingsDialog(window, restored)
    assert reopened.check_on_launch.isChecked()
    reopened.check_on_launch.click()
    restored.sync()
    assert not checks_enabled(settings)
    assert settings.value("last_workspace") == "preserved.pint"
    assert settings.value("appearance/theme") == "iris"
    assert not replies
    demo = SettingsDialog(window, None)
    assert not demo.check_on_launch.isEnabled() and not checks_enabled(None)


@pytest.mark.parametrize("result", ["offline", "current", "timeout", "invalid"])
def test_automatic_check_is_deferred_and_quiet(network, result):
    app, window, replies = network
    welcome = QDialog(window)
    QVBoxLayout(welcome)
    notice = UpdateNotice(welcome)
    assert not replies
    welcome.show()
    app.processEvents()
    assert len(replies) == 1 and replies[0].url().toString() == releases.RELEASES_API
    if result == "timeout":
        notice.client.deadline.timeout.emit()
        assert replies[0].aborted
    elif result == "invalid":
        replies[0].finish(b"<html>")
    else:
        replies[0].finish(METADATA.replace(b"v99.0.0", b"v0.0.1"), offline=result == "offline")
    assert not notice.isVisible() and not welcome.findChildren(UpdateDialog)
    assert not notice.client.deadline.isActive()
    welcome.close()


@pytest.mark.parametrize("when", ["welcome", "workspace", "dismissed"])
def test_launch_offer_follows_unlock_without_repeating(network, when):
    app, window, replies = network
    welcome = QDialog(window)
    QVBoxLayout(welcome)
    notice = UpdateNotice(welcome)
    welcome.show()
    app.processEvents()
    if when != "workspace":
        replies[0].finish(METADATA)
        assert notice.isVisible()
    if when == "dismissed":
        notice.click()
        welcome.findChild(UpdateDialog).dismiss.click()
    welcome.close()
    notice.move_to(window)
    if when == "workspace":
        replies[0].finish(METADATA)
    app.processEvents()
    assert notice.isVisible() == (when != "dismissed")
    if notice.isVisible():
        assert "99.0.0" in notice.text()
        notice.click()
        offer = window.findChild(UpdateDialog)
        assert "Notes" in offer.notes.toPlainText() and offer.dismiss.text() == "Not now"
        offer.dismiss.click()
        assert not notice.isVisible()
    assert len(replies) == 1


def test_manual_check_retry_offer_download_and_explicit_reveal(network, tmp_path, monkeypatch):
    app, window, replies = network
    revealed = []
    monkeypatch.setattr(update_ui, "reveal_file", lambda path: revealed.append(path) or True)
    settings = SettingsDialog(window, None)
    settings.show()
    settings.check_updates.click()
    dialog = settings.findChild(UpdateDialog)
    assert dialog.isVisible() and not dialog.action.isVisible()
    replies[0].finish(offline=True)
    assert dialog.action.text() == "Try again" and "connection" in dialog.status.text()
    dialog.action.click()
    replies[1].send(METADATA[:19])
    replies[1].finish(METADATA[19:])
    app.processEvents()
    assert __version__ in dialog.versions.text() and "99.0.0" in dialog.versions.text()
    assert dialog.notes.isReadOnly() and "Notes" in dialog.notes.toPlainText()
    assert dialog.notes.textCursor().position() == 0
    assert "<img" in dialog.notes.toPlainText()
    assert not dialog.notes.textInteractionFlags() & (Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
    assert not dialog.notes.loadResource(2, QUrl("file:///private/example"))
    assert dialog.action.text() == "Download update" and dialog.dismiss.text() == "Not now"
    assert len(replies) == 2
    dialog.action.click()
    assert replies[2].url().toString() == URL
    replies[2].finish(b"redirect body", target=ASSET)
    assert replies[3].url().toString() == ASSET
    replies[3].send(DATA[:6])
    assert dialog.progress.value() == 6 and dialog.progress.maximum() == len(DATA)
    assert not (tmp_path / FILENAME).exists() and dialog.dismiss.text() == "Cancel"
    replies[3].finish(DATA[6:])
    assert dialog.title.text() == "Download verified" and not revealed
    assert dialog.path.read_bytes() == DATA and "manually" in dialog.status.text()
    assert dialog.action.text().startswith("Show in ")
    dialog.action.click()
    assert revealed == [str(tmp_path / FILENAME)]
    dialog.dismiss.click()


@pytest.mark.parametrize("cancel", ["button", "escape", "close"])
def test_cancel_aborts_and_discards_partial(network, tmp_path, cancel):
    _, window, replies = network
    dialog = UpdateDialog(window, releases.parse_release(METADATA))
    dialog.open()
    dialog.action.click()
    replies[0].send(DATA[:5])
    if cancel == "button":
        dialog.dismiss.click()
    elif cancel == "escape":
        QTest.keyClick(dialog, Qt.Key_Escape)
    else:
        dialog.close()
    assert replies[0].aborted and not list(tmp_path.iterdir())
    replies[0].finish(DATA)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("target", [
    ASSET.replace("https:", "http:"), ASSET.replace(".com/", ".com.evil/"),
    ASSET.replace("://", "://user@"), ASSET.replace(".com/", ".com:444/"),
    ASSET.replace("1416683083", "123"), "file:///tmp/test", "//example.com",
])
def test_untrusted_download_redirect_fails_closed(network, tmp_path, target):
    _, window, replies = network
    dialog = UpdateDialog(window, releases.parse_release(METADATA))
    dialog.action.click()
    replies[0].finish(target=target)
    assert len(replies) == 1 and "redirect" in dialog.status.text()
    assert not list(tmp_path.iterdir())


def test_metadata_is_bounded_and_never_redirected(network):
    _, window, replies = network
    dialog = UpdateDialog(window)
    replies[0].finish(target=ASSET)
    assert len(replies) == 1 and "redirect" in dialog.status.text()
    dialog.action.click()
    replies[1].send(b" " * (1024 * 1024 + 1))
    assert replies[1].aborted and "too large" in dialog.status.text()


def test_failed_download_can_retry_and_rejects_second_redirect(network, tmp_path):
    _, window, replies = network
    dialog = UpdateDialog(window, releases.parse_release(METADATA))
    dialog.action.click()
    replies[0].finish(DATA.upper())
    assert "SHA-256" in dialog.status.text() and not list(tmp_path.iterdir())
    dialog.action.click()
    replies[1].finish(target=ASSET)
    replies[2].finish(target=ASSET)
    assert "redirect" in dialog.status.text() and len(replies) == 3
    assert not list(tmp_path.iterdir())
