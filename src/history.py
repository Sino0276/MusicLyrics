"""설정 되돌리기 — 바뀐 항목만 기록했다가 이전 값으로 돌림.

화면마다 기록 코드를 넣지 않도록, 설정 전체를 직전 상태와 비교해 무엇이 바뀌었는지 찾는다.
항목은 "overlay.theme.text"처럼 점으로 이은 경로로 나타낸다.
"""
import time
from copy import deepcopy
from dataclasses import dataclass, fields, is_dataclass

from src.config import AppConfig

# 설정 화면에서 바꾸는 값이 아니라서 기록하지 않는 항목
UNTRACKED = {"track_offsets", "track_names", "welcome_done", "update_notified", "known_services", "overlay.locked", "overlay.monitor",
             "overlay.show_prev_next"}

_MAX_STEPS = 100
# 막대를 끌거나 글자를 이어서 입력한 것을 한 단계로 묶는 간격 (초)
_MERGE_SEC = 0.7


@dataclass
class _Step:
    """한 번에 되돌릴 변경"""
    changes: dict   # 경로 → (이전 값, 새 값)
    time: float


def setting_paths(target, prefix: str = ""):
    """기록할 항목의 경로를 모두 찾음"""
    for f in fields(target):
        path, value = prefix + f.name, getattr(target, f.name)
        if path in UNTRACKED:
            continue
        if is_dataclass(value):
            yield from setting_paths(value, path + ".")
        else:
            yield path


def _group(path: str) -> str:
    """이어서 바뀌면 한 단계로 묶을 단위. 단축키는 한꺼번에 처음 값으로 되돌릴 수 있어 모두 묶음"""
    return "hotkeys" if path.startswith("hotkeys.") else path


class SettingsHistory:
    """설정 변경 기록. 값에 API 키가 있을 수 있으므로 메모리에만 두고 출력하지 않음"""

    def __init__(self, cfg: AppConfig):
        self._cfg = cfg
        self._undo: list[_Step] = []
        self._redo: list[_Step] = []
        self._values = self._read()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def record(self):
        """직전 상태와 달라진 항목을 되돌릴 수 있는 한 단계로 기록"""
        values, now = self._read(), time.monotonic()
        changes = {path: (old, values[path]) for path, old in self._values.items() if old != values[path]}
        self._values = values
        if not changes:
            return
        self._redo.clear()
        last = self._undo[-1] if self._undo else None
        if last and now - last.time < _MERGE_SEC and set(map(_group, last.changes)) == set(map(_group, changes)):
            merged = {**last.changes, **{path: (last.changes.get(path, change)[0], change[1])
                                         for path, change in changes.items()}}
            last.changes = {path: change for path, change in merged.items() if change[0] != change[1]}
            last.time = now
            if not last.changes:   # 바로 원래 값으로 돌아왔으면 되돌릴 것이 없음
                self._undo.pop()
            return
        self._undo.append(_Step(changes, now))
        del self._undo[:-_MAX_STEPS]

    def absorb(self):
        """설정 화면 밖(단축키, 끌기)에서 바뀐 값을 단계로 남기지 않고 현재 상태로만 받아들임"""
        self._values = self._read()

    def undo(self) -> list[str]:
        """마지막 변경을 되돌리고 바뀐 경로를 반환. 없으면 빈 목록"""
        return self._move(self._undo, self._redo, 0)

    def redo(self) -> list[str]:
        """되돌린 변경을 다시 적용"""
        return self._move(self._redo, self._undo, 1)

    def _move(self, source: list, target: list, side: int) -> list[str]:
        """한 단계를 source에서 꺼내 이전(0) 또는 새(1) 값을 설정에 넣고 target으로 옮김"""
        if not source:
            return []
        step = source.pop()
        for path, change in step.changes.items():
            owner, name = self._locate(path)
            setattr(owner, name, deepcopy(change[side]))
        step.time = float("-inf")   # 되돌린 뒤의 새 변경이 이 단계에 묶이지 않게 함
        target.append(step)
        self._values = self._read()
        return list(step.changes)

    def _locate(self, path: str) -> tuple[object, str]:
        """경로가 가리키는 (객체, 속성 이름)"""
        *parents, name = path.split(".")
        owner = self._cfg
        for parent in parents:
            owner = getattr(owner, parent)
        return owner, name

    def _read(self) -> dict:
        """현재 값의 사본"""
        return {path: deepcopy(getattr(*self._locate(path))) for path in setting_paths(self._cfg)}
