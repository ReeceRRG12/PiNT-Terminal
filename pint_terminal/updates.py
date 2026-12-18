"""Asynchronous GitHub release checks and user-requested downloads."""
from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from .releases import RELEASES_API, Release, parse_release
from .update_storage import StagedDownload


_MAX_METADATA = 1024 * 1024
_STATUS = QNetworkRequest.Attribute.HttpStatusCodeAttribute


def _asset_redirect(target: QUrl) -> bool:
    # The canonical repository URL redirects once to GitHub's signed asset URL.
    return (target.isValid() and target.scheme() == "https"
            and target.authority() == "release-assets.githubusercontent.com"
            and target.path().startswith("/github-production-release-asset/1416683083/")
            and not target.hasFragment())


class UpdateClient(QObject):
    """One outstanding operation. All network I/O uses Qt's asynchronous backend."""

    checked = Signal(object)  # Release or None
    progress = Signal(int)
    downloaded = Signal(object)  # verified Path
    failed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)
        self.reply = None
        self.staged = None
        self.metadata = bytearray()
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(self._timeout)

    def check(self):
        self.cancel()
        self.metadata.clear()
        self._request(QUrl(RELEASES_API))
        self.deadline.start(15000)

    def download(self, release: Release, directory: Path):
        self.cancel()
        try:
            self.staged = StagedDownload(directory, release.filename, release.size, release.sha256)
        except (ValueError, OSError) as exc:
            self._fail(str(exc))
            return
        self._request(QUrl(release.url))

    def _request(self, url):
        request = QNetworkRequest(url)
        request.setTransferTimeout(30000)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setRawHeader(b"User-Agent", b"PiNT-Terminal")
        request.setRawHeader(b"Accept-Encoding", b"identity")
        request.setRawHeader(b"Accept", b"application/octet-stream" if self.staged
                             else b"application/vnd.github+json")
        self.reply = self.network.get(request)
        self.reply.setReadBufferSize(256 * 1024)
        self.reply.readyRead.connect(self._read)
        self.reply.finished.connect(self._finished)

    def cancel(self):
        self.deadline.stop()
        reply, self.reply = self.reply, None
        if reply is not None:
            # abort() can emit finished synchronously.
            if not reply.isFinished():
                reply.abort()
            reply.deleteLater()
        staged, self.staged = self.staged, None
        if staged is not None:
            # A locked partial must never prevent abort or mask a failed check.
            with suppress(OSError):
                staged.cancel()

    def _fail(self, reason):
        self.cancel()
        self.failed.emit(reason)

    def _timeout(self):
        self._fail("GitHub did not respond in time. Try again later.")

    def _read(self):
        reply = self.reply
        if reply is None or self.sender() != reply:
            return
        data = bytes(reply.readAll())
        if reply.attribute(_STATUS) != 200:
            return  # Discard redirect and error bodies.
        if self.staged is None:
            if len(self.metadata) + len(data) > _MAX_METADATA:
                self._fail("The GitHub release response is too large.")
                return
            self.metadata.extend(data)
        else:
            try:
                self.staged.write(data)
            except (ValueError, OSError) as exc:
                self._fail(str(exc))
                return
            self.progress.emit(self.staged.received)

    def _finished(self):
        reply = self.reply
        if reply is None or self.sender() != reply:
            return
        self.deadline.stop()
        status = reply.attribute(_STATUS)
        if status in (403, 429):
            self._fail("GitHub denied or limited the request. Try again later.")
            return
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self._fail("Could not reach GitHub securely. Check your connection and try again.")
            return
        if status in (301, 302, 303, 307, 308):
            target = reply.attribute(QNetworkRequest.Attribute.RedirectionTargetAttribute)
            if (self.staged is None or reply.url().host() != "github.com"
                    or not isinstance(target, QUrl) or not _asset_redirect(target)):
                self._fail("GitHub returned an unexpected redirect. The request was stopped.")
                return
            reply.deleteLater()
            self._request(target)
            return
        if status != 200:
            self._fail("GitHub did not return the requested release. Try again later.")
            return
        if reply.bytesAvailable():
            self._read()
            if self.reply is not reply:
                return
        self.reply = None
        reply.deleteLater()
        try:
            if self.staged is None:
                self.checked.emit(parse_release(bytes(self.metadata)))
            else:
                path = self.staged.finish()
                self.staged = None
                self.downloaded.emit(path)
        except (ValueError, OSError) as exc:
            self._fail(str(exc))
