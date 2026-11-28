"""Forwards later launches' project paths to the running instance. A user-scoped lock file picks
the primary, which listens on a local server
named after the application id; later launches forward their paths and exit.
"""

import json
import logging
import time
from pathlib import Path

from PyQt6.QtCore import QLockFile, QObject, QStandardPaths, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

logger = logging.getLogger(__name__)

MAX_PATHS = 100
MAX_PAYLOAD_BYTES = 1024 * 1024
_LENGTH_BYTES = 4
_CONNECT_TIMEOUT_S = 5.0
_IO_TIMEOUT_MS = 2000


def _encode_payload(paths):
    paths = [str(p) for p in paths]
    if len(paths) > MAX_PATHS:
        raise ValueError(f"too many paths ({len(paths)} > {MAX_PATHS})")
    body = json.dumps({"version": 1, "paths": paths}).encode("utf-8")
    if len(body) > MAX_PAYLOAD_BYTES:
        raise ValueError("payload too large")
    return len(body).to_bytes(_LENGTH_BYTES, "big") + body


class InstanceRouter(QObject):
    """Single-instance lock plus forwarding. `forward_or_listen(paths)` returns True if this
    process forwarded and should exit,
    False if it is primary (then `pathsReceived` fires per later launch; an empty payload means
    "show yourself").
    """

    pathsReceived = pyqtSignal(list)

    def __init__(self, application_id, state_dir=None):
        super().__init__()
        self.application_id = application_id
        if state_dir is None:
            # shortcut: AppDataLocation is not per-app unless organization and application names
            # are set first; the application id in the filename prevents collisions.
            state_dir = Path(
                QStandardPaths.writableLocation(
                    QStandardPaths.StandardLocation.AppDataLocation
                )
            )
        state_dir = Path(state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        self._lock = QLockFile(str(state_dir / f"{application_id}.lock"))
        self._lock.setStaleLockTime(0)
        self._server = None

    def forward_or_listen(self, paths):
        payload = _encode_payload(paths)
        if self._lock.tryLock(0):
            self._listen()
            return False
        return self._forward(payload)

    def _listen(self):
        QLocalServer.removeServer(self.application_id)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._acceptConnection)
        if not self._server.listen(self.application_id):
            logger.warning(
                "InstanceRouter: failed to listen on %r: %s",
                self.application_id,
                self._server.errorString(),
            )

    def _acceptConnection(self):
        socket = self._server.nextPendingConnection()
        if socket is None:
            return
        header = self._readExactly(socket, _LENGTH_BYTES)
        if header is None:
            socket.abort()
            return
        length = int.from_bytes(bytes(header), "big")
        if length > MAX_PAYLOAD_BYTES:
            logger.warning("InstanceRouter: rejecting oversized payload")
            socket.abort()
            return
        body = self._readExactly(socket, length)
        if body is None:
            socket.abort()
            return
        paths = self._decodePayload(bytes(body))
        socket.write(b"OK")
        socket.waitForBytesWritten(_IO_TIMEOUT_MS)
        socket.disconnectFromServer()
        self.pathsReceived.emit(paths)

    @staticmethod
    def _readExactly(socket, size):
        data = bytearray()
        while len(data) < size:
            if socket.bytesAvailable() < size - len(data):
                if not socket.waitForReadyRead(_IO_TIMEOUT_MS):
                    return None
            data.extend(bytes(socket.read(size - len(data))))
        return data

    @staticmethod
    def _decodePayload(body):
        try:
            data = json.loads(body.decode("utf-8"))
            paths = data["paths"]
            if not isinstance(paths, list) or len(paths) > MAX_PATHS:
                raise ValueError("bad paths")
            return [str(p) for p in paths]
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            logger.warning("InstanceRouter: ignoring malformed payload")
            return []

    def _forward(self, payload):
        socket = QLocalSocket()
        deadline = time.monotonic() + _CONNECT_TIMEOUT_S
        connected = False
        while time.monotonic() < deadline:
            socket.connectToServer(self.application_id)
            if socket.waitForConnected(200):
                connected = True
                break
            socket.abort()
            time.sleep(0.1)
        if not connected:
            logger.error(
                "InstanceRouter: running instance did not respond; not "
                "starting another backend"
            )
            return True
        socket.write(payload)
        socket.waitForBytesWritten(_IO_TIMEOUT_MS)
        if not socket.waitForReadyRead(_IO_TIMEOUT_MS):
            logger.error("InstanceRouter: running instance did not acknowledge")
        socket.disconnectFromServer()
        return True
