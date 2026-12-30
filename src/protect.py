"""API 키 암호화 — Windows 데이터 보호(DPAPI).

지금 로그인한 Windows 계정에서만 풀 수 있다. 설정 파일을 다른 PC나 계정으로 옮기면 키를 다시 입력해야 한다.
"""
import base64
import binascii
import ctypes
from ctypes import wintypes

_PREFIX = "dpapi:"      # 암호화한 값의 표시. 없으면 예전 버전이 그대로 저장한 값
_NO_UI = 0x1            # CRYPTPROTECT_UI_FORBIDDEN


class _Blob(ctypes.Structure):
    """DATA_BLOB"""
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
for _function in (_crypt32.CryptProtectData, _crypt32.CryptUnprotectData):
    _function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    _function.restype = wintypes.BOOL


def _convert(function, data: bytes) -> bytes:
    """DPAPI 함수를 호출해 결과를 반환. 실패하면 OSError"""
    source = _Blob(len(data), ctypes.create_string_buffer(data, len(data)))
    result = _Blob()
    if not function(ctypes.byref(source), None, None, None, None, _NO_UI, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        _kernel32.LocalFree(result.data)


def is_encrypted(value: str) -> bool:
    """encrypt가 만든 값인지"""
    return value.startswith(_PREFIX)


def encrypt(text: str) -> str:
    """문자열을 암호화. 빈 값은 그대로 반환"""
    if not text:
        return ""
    return _PREFIX + base64.b64encode(_convert(_crypt32.CryptProtectData, text.encode())).decode()


def decrypt(value: str) -> str:
    """암호화한 값을 원래 문자열로 되돌림. 다른 계정의 값이거나 손상됐으면 OSError"""
    try:
        return _convert(_crypt32.CryptUnprotectData,
                        base64.b64decode(value.removeprefix(_PREFIX), validate=True)).decode()
    except (binascii.Error, UnicodeDecodeError) as e:
        raise OSError("암호화한 값이 손상됨") from e
