"""배포용 실행 파일 만들기: python packaging/build_exe.py [--out 폴더] [--installer]

Python이 없는 PC에서도 실행되는 폴더를 만들고 zip으로 묶는다. (필요: pip install pyinstaller)
--installer를 붙이면 설치 파일도 만든다. (필요: winget install JRSoftware.InnoSetup)
"""
import argparse
import os
import re
import shutil
import subprocess
import tomllib
from importlib.metadata import distribution, requires
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent.parent
NAME = "LyricsOverlay"
_EXCLUDED = ("tkinter", "unittest", "pytest", "numpy", "PIL")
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
    # PySide6 패키지에는 LGPL 원문이 들어 있지 않아 따로 넣음
    shutil.copytree(ROOT / "packaging" / "licenses", folder, dirs_exist_ok=True)
    fonts = folder / "Pretendard"
    fonts.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "src/ui/fonts/LICENSE.txt", fonts)
    lines.append("- Pretendard 1.3.9 (글꼴): OFL-1.1")
    lines += ["", "PySide6(Qt)는 LGPL v3(LGPL-3.0.txt)로 배포되며, _internal/PySide6 폴더의 파일을 바꿔 다른 버전을 쓸 수 있습니다.",
              "소스: https://code.qt.io/cgit/pyside/pyside-setup.git"]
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
    for name in _EXCLUDED:
        options += ["--exclude-module", name]
    for name in _COLLECTED:
        options += ["--collect-all", name]
    PyInstaller.__main__.run([*options, str(ROOT / "main.py")])

    _write_licenses(out / NAME / "licenses", _bundled_packages(project))
    made = [Path(shutil.make_archive(str(out / f"{NAME}-{project['version']}-windows"), "zip", out, NAME))]
    if compiler:
        made.append(_build_installer(compiler, out, project["version"]))
    for file in made:
        print(f"완료: {file} ({file.stat().st_size / 2**20:.0f}MB)")


if __name__ == "__main__":
    main()
