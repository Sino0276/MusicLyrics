"""실행 중인 앱에 종료를 요청하는 통로.

강제 종료하면 저장되지 않은 설정이 사라지므로, 재시작할 때는 기존 앱이
스스로 설정을 저장하고 끝나도록 요청한 뒤 기다린다.
"""
import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_SERVER_NAME = "LyricsOverlay"
_QUIT = b"quit"
_CONNECT_TIMEOUT_MS = 500
_QUIT_TIMEOUT_MS = 10000


class InstanceServer(QObject):
    """다른 프로세스의 종료 요청을 받아 콜백 실행"""

    def __init__(self, on_quit: Callable[[], None], name: str = _SERVER_NAME):
        super().__init__()
        self._on_quit = on_quit
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._accept)
        self._server.listen(name)

    def _accept(self):
        # 연결은 프로세스가 끝날 때 닫혀 요청한 쪽에 종료 완료를 알림
        socket = self._server.nextPendingConnection()
        socket.readyRead.connect(lambda: self._read(socket))
        self._read(socket)

    def _read(self, socket: QLocalSocket):
        if socket.readAll().data() == _QUIT:
            self._on_quit()


def exit_process(code: int) -> None:
    """프로세스를 바로 끝냄. 설정을 저장한 뒤 마지막에 호출.

    os._exit는 실행 중인 스레드를 멈춘 채 Qt와 winsdk를 정리하다가 자주 충돌해
    Windows에 오류 기록을 남기므로, 정리 과정 없이 끝낸다.
    """
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateProcess(kernel32.GetCurrentProcess(), code)


def quit_running_instance(name: str = _SERVER_NAME) -> bool:
    """실행 중인 앱을 정상 종료시킴. 종료됐거나 실행 중이 아니면 True"""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(_CONNECT_TIMEOUT_MS):
        return True
    socket.write(_QUIT)
    socket.waitForBytesWritten(_CONNECT_TIMEOUT_MS)
    return (socket.state() == QLocalSocket.UnconnectedState
            or socket.waitForDisconnected(_QUIT_TIMEOUT_MS))
