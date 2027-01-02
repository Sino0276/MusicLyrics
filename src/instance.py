"""앱을 하나만 실행하기 위한 잠금과, 실행 중인 앱에 요청을 보내는 통로.

두 개가 실행되면 오버레이가 겹치고 서로의 설정을 덮어쓴다. 강제 종료하면 저장되지 않은
설정이 사라지므로, 재시작할 때는 기존 앱이 스스로 설정을 저장하고 끝나도록 요청한 뒤 기다린다.
"""
import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

_SERVER_NAME = "LyricsOverlay"   # packaging/installer.iss의 AppMutex도 이 이름을 사용
_QUIT = b"quit"
_SHOW = b"show"
_CONNECT_TIMEOUT_MS = 500
_QUIT_TIMEOUT_MS = 10000
_SHOW_TIMEOUT_MS = 2000

_kernel32 = ctypes.WinDLL("kernel32")
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
_ACQUIRED = (0x00, 0x80)   # 얻음, 가지고 있던 프로세스가 그냥 끝나 넘겨받음
_ANY_PROCESS = 0xFFFFFFFF


def acquire_instance_lock(timeout_ms: int = 0, name: str = _SERVER_NAME) -> bool:
    """이 프로세스가 유일한 앱이면 True. 잠금은 프로세스가 어떻게 끝나든 Windows가 풀어 줌.

    같은 사용자가 로그인한 화면 안에서만 확인한다. 잠금을 만들 수 없으면 실행을 막지 않는다.
    """
    handle = _kernel32.CreateMutexW(None, False, f"Local\\{name}")
    return not handle or _kernel32.WaitForSingleObject(handle, timeout_ms) in _ACQUIRED


class InstanceServer(QObject):
    """다른 프로세스의 요청(종료, 관리 창 열기)을 받아 콜백 실행"""

    def __init__(self, on_quit: Callable[[], None], on_show: Callable[[], None], name: str = _SERVER_NAME):
        super().__init__()
        self._callbacks = {_QUIT: on_quit, _SHOW: on_show}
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
        callback = self._callbacks.get(socket.readAll().data())
        if callback:
            callback()
        if callback is self._callbacks[_SHOW]:
            socket.disconnectFromServer()   # 처리했음을 알림. 종료 요청은 프로세스가 끝날 때 닫힘


def exit_process(code: int) -> None:
    """프로세스를 바로 끝냄. 설정을 저장한 뒤 마지막에 호출.

    os._exit는 실행 중인 스레드를 멈춘 채 Qt와 winrt를 정리하다가 자주 충돌해
    Windows에 오류 기록을 남기므로, 정리 과정 없이 끝낸다.
    """
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.TerminateProcess(kernel32.GetCurrentProcess(), code)


def show_running_instance(name: str = _SERVER_NAME) -> bool:
    """실행 중인 앱의 관리 창을 열게 함. 앱이 아직 켜지는 중이라 답하지 못하면 False"""
    ctypes.WinDLL("user32").AllowSetForegroundWindow(wintypes.DWORD(_ANY_PROCESS))   # 관리 창이 앞에 나올 수 있게 함
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(_CONNECT_TIMEOUT_MS):
        return False
    socket.write(_SHOW)
    socket.waitForBytesWritten(_CONNECT_TIMEOUT_MS)
    return (socket.state() == QLocalSocket.UnconnectedState
            or socket.waitForDisconnected(_SHOW_TIMEOUT_MS))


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
