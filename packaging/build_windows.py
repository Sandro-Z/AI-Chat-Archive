"""Build the Windows x64 portable release using the official embeddable runtime."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


RUNTIME_VERSION = "3.14.10"
RUNTIME_SHA256 = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
RUNTIME_URL = f"https://www.python.org/ftp/python/{RUNTIME_VERSION}/python-{RUNTIME_VERSION}-embed-amd64.zip"
ROOT = Path(__file__).resolve().parents[1]
PACKAGE_NAME = "AI-Chat-Archive"
REQUIRED_RUNTIME = {"python.exe", "python314.dll", "python314.zip", "_sqlite3.pyd", "sqlite3.dll", "LICENSE.txt"}
APP_FILES = (
    "run.py",
    "chat_archive/__init__.py",
    "chat_archive/importer.py",
    "chat_archive/library.py",
    "chat_archive/migration.py",
    "chat_archive/server.py",
    "chat_archive/static/index.html",
    "chat_archive/static/app.js",
    "chat_archive/static/style.css",
)


def write_entry(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    entry = zipfile.ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = (stat.S_IFREG | 0o644) << 16
    archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def build(runtime: Path, output: Path) -> None:
    if output.exists():
        raise ValueError("The output file already exists. Choose a new path.")
    if not runtime.is_file() or runtime.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("The official runtime ZIP is missing or has an unexpected size.")
    with runtime.open("rb") as stream:
        actual_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual_digest != RUNTIME_SHA256:
        raise ValueError("The official runtime SHA-256 did not match.")

    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(runtime) as reference, tempfile.TemporaryDirectory(
        prefix="windows-release-", dir=output.parent
    ) as stage:
        if not REQUIRED_RUNTIME.issubset(reference.namelist()) or reference.testzip() is not None:
            raise ValueError("The verified runtime is missing required Windows components.")
        staged = Path(stage) / output.name
        with zipfile.ZipFile(staged, "w") as release:
            for item in reference.infolist():
                name = PurePosixPath(item.filename)
                if len(name.parts) != 1 or name.name in ("", ".", "..") or any(
                    char in item.filename for char in "\\:"
                ) or stat.S_ISLNK(item.external_attr >> 16) or item.is_dir():
                    raise ValueError("Unexpected entry in the verified runtime ZIP.")
                write_entry(release, f"{PACKAGE_NAME}/runtime/{name}", reference.read(item))
            for relative in APP_FILES:
                write_entry(release, f"{PACKAGE_NAME}/app/{relative}", (ROOT / relative).read_bytes())
            launch = (ROOT / "packaging" / "Start.cmd").read_bytes().replace(b"\r\n", b"\n")
            write_entry(release, f"{PACKAGE_NAME}/Start.cmd", launch.replace(b"\n", b"\r\n"))
            for filename in ("README.md", "LICENSE"):
                write_entry(release, f"{PACKAGE_NAME}/{filename}", (ROOT / filename).read_bytes())
        with zipfile.ZipFile(staged) as release:
            if release.testzip() is not None:
                raise ValueError("Portable ZIP validation failed.")
        with output.open("xb") as destination, staged.open("rb") as source:
            shutil.copyfileobj(source, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog=f"Runtime source: {RUNTIME_URL}")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        build(args.runtime, args.output)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"Build failed: {error}\n")
    print("Windows x64 portable archive created and verified.")


if __name__ == "__main__":
    main()
