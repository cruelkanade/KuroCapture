"""Qt single-instance command server."""

from collections.abc import Callable
from pathlib import Path
import os

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .transport import (
    InstanceLock as InstanceLock,
    InstanceUnavailable as InstanceUnavailable,
    MAX_CONNECTIONS,
    MAX_MESSAGE_BYTES,
    OK,
    TIMEOUT_SECONDS,
    _clear_stale_socket,
    instance_paths as instance_paths,
    parse_command as parse_command,
    send_command as send_command,
)


class CommandRejected(RuntimeError):
    """Reject valid requests once the application has begun shutting down."""


class CommandServer:
    """Handle one framed command per client without blocking the Qt loop."""

    def __init__(self, handler: Callable[[str], Callable[[], None] | None]) -> None:
        self._handler = handler
        self._server = QLocalServer()
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.setMaxPendingConnections(MAX_CONNECTIONS)
        self._server.newConnection.connect(self._accept)
        self._buffers: dict[QLocalSocket, bytearray] = {}

    def listen(self, path: Path) -> None:
        _clear_stale_socket(path)
        if not self._server.listen(os.fspath(path)):
            raise OSError(self._server.errorString())

    def _accept(self) -> None:
        while self._server.hasPendingConnections():
            peer = self._server.nextPendingConnection()
            peer.disconnected.connect(lambda p=peer: self._drop(p))
            if len(self._buffers) >= MAX_CONNECTIONS:
                self._reply(peer, b"error busy\n")
                continue
            self._buffers[peer] = bytearray()
            peer.setReadBufferSize(MAX_MESSAGE_BYTES + 1)
            peer.readyRead.connect(lambda p=peer: self._read(p))
            timer = QTimer(peer)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda p=peer: self._reply(p, b"error timeout\n"))
            timer.start(round(TIMEOUT_SECONDS * 1000))
            self._read(peer)

    def _read(self, peer: QLocalSocket) -> None:
        data = self._buffers.get(peer)
        if data is None:
            return
        data.extend(bytes(peer.read(MAX_MESSAGE_BYTES + 1 - len(data))))
        if len(data) > MAX_MESSAGE_BYTES:
            self._reply(peer, b"error message-too-long\n")
        elif b"\n" in data:
            try:
                command = parse_command(bytes(data))
            except ValueError:
                self._reply(peer, b"error invalid-command\n")
                return
            try:
                after_reply = self._handler(command)
            except CommandRejected as error:
                reason = str(error) if str(error) in ("screen-locked", "busy", "restarting", "settings-pending") else "shutting-down"
                self._reply(peer, f"error {reason}\n".encode("ascii"))
                return
            self._reply(peer, OK, after_reply)

    def _reply(
        self, peer: QLocalSocket, frame: bytes, after_reply: Callable[[], None] | None = None
    ) -> None:
        self._buffers.pop(peer, None)
        if peer.state() == QLocalSocket.LocalSocketState.ConnectedState:
            if after_reply is not None:
                # Disconnect only after Qt flushes the response to the client.
                peer.disconnected.connect(after_reply)
            peer.write(frame)
            peer.disconnectFromServer()
        elif after_reply is not None:
            after_reply()

    def _drop(self, peer: QLocalSocket) -> None:
        self._buffers.pop(peer, None)
        peer.deleteLater()

    def close(self) -> None:
        self._server.close()
        for peer in tuple(self._buffers):
            peer.abort()
