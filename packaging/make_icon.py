"""앱 아이콘 만들기: python packaging/make_icon.py

app_icon.svg(작은 크기는 app_icon_small.svg)를 크기별로 그려 src/ui/icons/app.ico로 묶는다.
"""
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

FOLDER = Path(__file__).resolve().parent
TARGET = FOLDER.parent / "src" / "ui" / "icons" / "app.ico"
_SMALL_SIZES = (16, 20, 24)
_SIZES = (*_SMALL_SIZES, 32, 40, 48, 64, 128, 256)


def _draw(size: int) -> bytes:
    """한 변이 size인 PNG"""
    name = "app_icon_small.svg" if size in _SMALL_SIZES else "app_icon.svg"
    image = QImage(size, size, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    QSvgRenderer(str(FOLDER / name)).render(painter)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    return data.data()


def main() -> None:
    images = [_draw(size) for size in _SIZES]
    # ICO 형식: 머리말, 그림마다 16바이트 목록, 그림들
    header, offset = struct.pack("<HHH", 0, 1, len(images)), 6 + 16 * len(images)
    for size, png in zip(_SIZES, images):
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    TARGET.write_bytes(header + b"".join(images))
    print(f"{TARGET} ({TARGET.stat().st_size // 1024}KB)")


if __name__ == "__main__":
    main()
