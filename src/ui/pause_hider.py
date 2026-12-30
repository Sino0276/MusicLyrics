"""일시정지하면 오버레이를 숨기고, 다시 재생하면 표시 (overlay.hide_when_paused)"""
from PySide6.QtCore import QTimer

from src.config import OverlayConfig
from src.ui.overlay import LyricsOverlay

# 곡을 넘기거나 구간을 옮길 때 잠깐 멈춘 것으로 알려 오는 동안 깜빡이지 않게 기다리는 시간
_HIDE_DELAY_MS = 2000


class PauseHider:
    """숨긴 동안에도 사용자가 정한 표시 여부는 '표시'로 유지하므로, is_hiding으로 구분할 것"""

    def __init__(self, overlay: LyricsOverlay, cfg: OverlayConfig):
        self._overlay = overlay
        self._cfg = cfg
        self._paused = False
        self._released = False   # 이번 일시정지 동안 사용자가 직접 표시하거나 숨김
        self.is_hiding = False   # 일시정지 때문에 숨긴 상태인지
        self._timer = QTimer(overlay)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_HIDE_DELAY_MS)
        self._timer.timeout.connect(self._hide)

    def set_paused(self, paused: bool):
        """재생 상태 반영. 같은 상태를 여러 번 알려 와도 한 번만 처리"""
        if paused != self._paused:
            self._paused = paused
            self._released = False
            self.refresh()

    def refresh(self):
        """재생 상태, 설정, 위치 잠금이 바뀌었을 때 숨길지 다시 판단. 잠금을 풀었으면 옮길 수 있게 표시"""
        if self._cfg.hide_when_paused and self._paused and self._cfg.click_through and not self._released:
            if not self.is_hiding and not self._timer.isActive():
                self._timer.start()
            return
        self._timer.stop()
        if self.is_hiding:
            self.is_hiding = False
            self._overlay.show()

    def release(self):
        """사용자가 직접 표시하거나 숨김 — 다시 재생할 때까지 숨기지 않음"""
        self._timer.stop()
        self._released = True
        self.is_hiding = False

    def _hide(self):
        if self._overlay.isVisible():
            self.is_hiding = True
            self._overlay.hide()
