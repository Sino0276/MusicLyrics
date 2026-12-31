"""배포용 실행 파일 만들기: python packaging/build_exe.py [--out 폴더] [--installer]

Python이 없는 PC에서도 실행되는 폴더를 만들고 zip으로 묶는다. (필요: pip install pyinstaller)
--installer를 붙이면 설치 파일도 만든다. (필요: winget install JRSoftware.InnoSetup)
"""
import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from importlib.metadata import distribution, requires
from pathlib import Path

import PyInstaller.__main__
import pefile   # PyInstaller와 함께 설치됨
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
NAME = "LyricsOverlay"
# 앱이 쓰지 않는 것. PyInstaller의 코드는 GPL이며, pypinyin에 든 PyInstaller용 파일 때문에 딸려 들어감
_EXCLUDED = ("tkinter", "unittest", "pytest", "numpy", "PIL", "PyInstaller", "setuptools", "pkg_resources")
# 앱이 쓰지 않는 Qt 파일. 가상 키보드는 LGPL이 아닌 GPL 또는 상용 전용이라 넣으면 안 되고, 나머지는 그것과 PDF 그림에만 쓰임
_UNUSED_QT = ("plugins/platforminputcontexts", "Qt6VirtualKeyboard.dll", "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlMeta.dll",
              "Qt6QmlModels.dll", "Qt6QmlWorkerScript.dll", "Qt6OpenGL.dll", "opengl32sw.dll",
              "plugins/imageformats/qpdf.dll", "Qt6Pdf.dll")
_FORBIDDEN = re.compile(r"virtualkeyboard|pykakasi|^PyInstaller\b", re.I)   # GPL이라 배포판에 있으면 안 되는 이름
_LICENSE_FILE = re.compile(r"(?!.*\.pyc?$)(?!.*Qt-Commercial)(licen[sc]e|copying|notice)", re.I)
# 실행 중에 이름으로 불러와 PyInstaller가 스스로 찾지 못하는 것들
_COLLECTED = ("winrt", "sudachipy", "sudachidict_core", "pypinyin", "syncedlyrics")


def _bundled_packages(project: dict) -> list[str]:
    """실행 파일에 들어가는 라이브러리 이름 (의존성의 의존성 포함)"""
    found, waiting = {}, list(project["dependencies"])
    while waiting:
        requirement = waiting.pop()
        name = re.match(r"[\w.-]+", requirement)[0]
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in found or name in _EXCLUDED or "extra ==" in requirement:
            continue
        try:
            found[key] = distribution(name).metadata["Name"]
        except ModuleNotFoundError:
            continue   # 다른 환경(OS·Python 버전)에서만 필요한 라이브러리
        waiting += requires(name) or []
    return sorted(found.values(), key=str.lower)


def _use_clean_path() -> None:
    """PyInstaller가 Git 같은 다른 프로그램의 DLL을 넣지 않도록 Windows 폴더에서만 찾게 함"""
    system = Path(os.environ["SystemRoot"], "System32")
    os.environ["PATH"] = os.pathsep.join(map(str, (system, system.parent)))


def _remove_unused_qt(app: Path) -> None:
    """앱이 쓰지 않는 Qt 파일을 지움"""
    for name in _UNUSED_QT:
        path = app / "_internal" / "PySide6" / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def _check(app: Path) -> None:
    """GPL 파일이 남았거나, 지운 파일을 쓰는 DLL이 있으면 멈춤"""
    files = [path for path in app.rglob("*") if path.is_file()]
    archive = CArchiveReader(str(app / f"{NAME}.exe"))
    modules = [name for entry in archive.toc if entry.endswith(".pyz")
               for name in archive.open_embedded_archive(entry).toc]
    found = [name for name in [path.name for path in files] + modules if _FORBIDDEN.search(name)]
    if found:
        raise SystemExit(f"배포판에 넣으면 안 되는 파일: {', '.join(found)}")
    removed = {Path(name).name.lower() for name in _UNUSED_QT}
    for path in files:
        if path.suffix.lower() not in (".dll", ".pyd"):
            continue
        with pefile.PE(str(path), fast_load=True) as image:
            image.parse_data_directories(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"])
            needed = {entry.dll.decode().lower() for entry in getattr(image, "DIRECTORY_ENTRY_IMPORT", [])}
        if needed & removed:
            raise SystemExit(f"{path.name}에 필요한 파일을 지움: {', '.join(needed & removed)}")


def _write_licenses(folder: Path, packages: list[str]) -> None:
    """함께 배포하는 라이브러리의 이름, 라이선스, 라이선스 원문"""
    lines = ["이 프로그램에 포함된 라이브러리", ""]
    for name in packages:
        dist = distribution(name)
        meta = dist.metadata
        license_name = meta.get("License-Expression") or (meta.get("License") or "").split("\n")[0]
        lines.append(f"- {name} {dist.version}: {license_name or '라이선스 파일 참고'}")
        for file in dist.files or []:
            if _LICENSE_FILE.match(file.name):
                target = folder / name / file.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(dist.locate_file(file), target)
    # Python과 PyInstaller(실행 파일의 시작 부분)는 의존성이 아니므로 따로 넣음
    shutil.copytree(ROOT / "packaging" / "licenses", folder, dirs_exist_ok=True)   # 라이브러리에 들어 있지 않은 안내문
    shutil.copy(Path(sys.base_prefix, "LICENSE.txt"), folder / "Python" / "LICENSE.txt")
    (folder / "PyInstaller").mkdir(exist_ok=True)
    copying = next(file for file in distribution("pyinstaller").files if file.name == "COPYING.txt")
    shutil.copy(distribution("pyinstaller").locate_file(copying), folder / "PyInstaller")
    fonts = folder / "Pretendard"
    fonts.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "src/ui/fonts/LICENSE.txt", fonts)
    lines.append("- Pretendard 1.3.9 (글꼴): OFL-1.1")
    lines += [f"- Python {platform.python_version()}: PSF-2.0 (함께 든 OpenSSL, expat, libffi 등은 Python 폴더 참고)",
              f"- PyInstaller {distribution('pyinstaller').version} (실행 파일의 시작 부분): GPL-2.0-or-later, 배포를 허용하는 예외 조항 있음",
              "- Microsoft Visual C++ 런타임 (MSVCP140, VCRUNTIME140): Microsoft의 재배포 조건을 따름"]
    qt = distribution("PySide6").version
    lines += ["", f"이 프로그램은 Qt {qt}과 PySide6 {qt}(shiboken6 포함)을 LGPL v3로 사용합니다 (LGPL-3.0.txt, GPL-3.0.txt).",
              "_internal/PySide6와 _internal/shiboken6 폴더의 파일을 바꿔 직접 고친 버전을 쓸 수 있고, 그러기 위한 분석도 허용됩니다.",
              f"Qt 소스: https://download.qt.io/official_releases/qt/{qt.rpartition('.')[0]}/{qt}/",
              f"PySide6 소스: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{qt}-src/",
              "Qt에 포함된 다른 프로그램의 라이선스는 Qt/third-party.txt에 있습니다.",
              "",
              "certifi(MPL-2.0) 소스: https://pypi.org/project/certifi/",
              "일본어 사전(SudachiDict)은 UniDic과 NEologd를 포함합니다: sudachidict-core/LEGAL.txt",
              "중국어 발음 자료(pypinyin)는 Unihan과 CC-CEDICT(CC BY-SA 4.0, https://cc-cedict.org)를 바탕으로 만들어졌습니다."]
    (folder / "README.txt").write_text("\n".join(lines), encoding="utf-8")


def _find_inno_setup() -> Path:
    """설치 파일을 만드는 Inno Setup의 명령줄 도구. 현재 사용자용과 모든 사용자용 설치를 모두 확인"""
    folders = [Path(os.environ["LOCALAPPDATA"], "Programs"), Path(os.environ["ProgramFiles(x86)"])]
    for folder in folders:
        compiler = folder / "Inno Setup 6" / "ISCC.exe"
        if compiler.exists():
            return compiler
    raise SystemExit("Inno Setup 6이 없습니다: winget install JRSoftware.InnoSetup")


def _build_installer(compiler: Path, out: Path, version: str) -> Path:
    """만들어 둔 실행 파일 폴더로 설치 파일을 만듦"""
    name = f"{NAME}-{version}-setup"
    subprocess.run([compiler, "/Qp", f"/DVersion={version}", f"/DSourceDir={out / NAME}",
                    f"/O{out}", f"/F{name}", ROOT / "packaging" / "installer.iss"], check=True)
    return out / f"{name}.exe"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--installer", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    compiler = _find_inno_setup() if args.installer else None
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    options = ["--noconfirm", "--clean", "--windowed", "--name", NAME,
               "--icon", str(ROOT / "src/ui/icons/app.ico"), "--paths", str(ROOT),
               "--distpath", str(out), "--workpath", str(out / "work"), "--specpath", str(out / "work"),
               "--add-data", f"{ROOT / 'locales'}/*.json;locales",
               "--add-data", f"{ROOT / 'src/ui/icons'}/*.*;src/ui/icons",
               "--add-data", f"{ROOT / 'src/ui/fonts'}/*.*;src/ui/fonts"]
    _use_clean_path()
    for name in _EXCLUDED:
        options += ["--exclude-module", name]
    for name in _COLLECTED:
        options += ["--collect-all", name]
    PyInstaller.__main__.run([*options, str(ROOT / "main.py")])

    _remove_unused_qt(out / NAME)
    _check(out / NAME)
    _write_licenses(out / NAME / "licenses", _bundled_packages(project))
    made = [Path(shutil.make_archive(str(out / f"{NAME}-{project['version']}-windows"), "zip", out, NAME))]
    if compiler:
        made.append(_build_installer(compiler, out, project["version"]))
    for file in made:
        print(f"완료: {file} ({file.stat().st_size / 2**20:.0f}MB)")


if __name__ == "__main__":
    main()
