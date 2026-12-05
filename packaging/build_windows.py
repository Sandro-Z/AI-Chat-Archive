"""Build a single Windows x64 executable with the locked PyInstaller environment."""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import distribution
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "AI-Chat-Archive"


def python_license() -> Path:
    for filename in ("LICENSE.txt", "LICENSE"):
        path = Path(sys.base_prefix) / filename
        if path.is_file():
            return path
    raise FileNotFoundError("Could not locate the license in the Windows Python installation.")


def pyinstaller_license() -> Path:
    package = distribution("PyInstaller")
    for entry in package.files or ():
        if entry.name.casefold() == "copying.txt":
            path = Path(package.locate_file(entry))
            if path.is_file():
                return path
    raise FileNotFoundError("Could not locate COPYING.txt in the PyInstaller installation.")


def build(output: Path) -> None:
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or sys.maxsize <= 2**32:
        raise ValueError("Use a 64-bit Python installation on Windows x64 to build this executable.")
    output = output.resolve()
    if output.suffix.casefold() != ".exe" or output.exists():
        raise ValueError("Choose a new output path ending in .exe.")
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="windows-build-", dir=output.parent) as temp:
        workspace = Path(temp)
        docs = workspace / "docs"
        docs.mkdir()
        for filename, source in {
            "使用说明.md": ROOT / "packaging" / "windows-guide.md",
            "LICENSE": ROOT / "LICENSE",
            "Python-LICENSE.txt": python_license(),
            "PyInstaller-LICENSE.txt": pyinstaller_license(),
        }.items():
            shutil.copyfile(source, docs / filename)

        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noupx",
            "--name", APP_NAME, "--paths", str(ROOT),
            "--distpath", str(workspace / "dist"),
            "--workpath", str(workspace / "build"),
            "--specpath", str(workspace),
            "--add-data", f"{ROOT / 'chat_archive' / 'static'}:chat_archive/static",
            "--add-data", f"{docs}:chat_archive/windows-docs",
            str(ROOT / "run.py"),
        ], cwd=ROOT, check=True)
        (workspace / "dist" / f"{APP_NAME}.exe").rename(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist") / f"{APP_NAME}.exe")
    args = parser.parse_args()
    try:
        build(args.output)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Build failed: {error}\n")
    print("Windows x64 executable created.")


if __name__ == "__main__":
    main()
