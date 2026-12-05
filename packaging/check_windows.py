"""Start the built Windows executable and exercise its local page and export storage."""

from __future__ import annotations

import argparse
import json
import re
import socket
import struct
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener


def verify_format(executable: Path) -> None:
    with executable.open("rb") as image:
        header = image.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise RuntimeError("The build did not produce a Windows executable.")
        image.seek(struct.unpack_from("<I", header, 60)[0])
        if image.read(6) != b"PE\0\0\x64\x86":
            raise RuntimeError("The executable is not Windows x64.")


def wait_for_page(opener, process, origin: str) -> str:
    deadline = time.monotonic() + 50
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with opener.open(origin, timeout=2) as response:
                page = response.read()
                match = re.search(rb'name="archive-token" content="([A-Za-z0-9_-]{43})"', page)
                if (response.status == 200 and match and b'id="open-import"' in page
                        and b'name="archive-save-exports" content="yes"' in page):
                    return match[1].decode("ascii")
        except (URLError, TimeoutError):
            pass
        time.sleep(0.15)
    raise RuntimeError("The executable did not start its local page.")


def check(executable: Path) -> None:
    executable = executable.resolve(strict=True)
    verify_format(executable)
    with tempfile.TemporaryDirectory(prefix="AI Chat Archive test ") as temp:
        folder = Path(temp).resolve()
        library = folder / "Documents" / "AI-Chat-Archive"
        with socket.socket() as socket_probe:
            socket_probe.bind(("127.0.0.1", 0))
            port = socket_probe.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        process = subprocess.Popen([
            str(executable), "--no-browser", "--port", str(port), "--data-dir", str(library),
        ], cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        opener = build_opener(ProxyHandler({}))
        try:
            token = wait_for_page(opener, process, origin)
            headers = {"X-Archive-Token": token}
            for name in ("使用说明.md", "LICENSE", "Python-LICENSE.txt", "PyInstaller-LICENSE.txt", "archive.sqlite3"):
                if not (library / name).is_file():
                    raise RuntimeError("An expected user document or database is missing.")
            with opener.open(Request(origin + "/api/bundle", data=b"", headers=headers), timeout=10) as response:
                saved = Path(json.load(response)["path"])
            if saved.parent != library / "Exports":
                raise RuntimeError("The application saved an export outside the Documents library.")
            with zipfile.ZipFile(saved) as bundle:
                if bundle.testzip() or "memory.md" not in bundle.namelist():
                    raise RuntimeError("The executable did not save a valid migration bundle.")
            with opener.open(Request(origin + "/api/exit", data=b"", headers=headers), timeout=5) as response:
                if not json.load(response).get("closed"):
                    raise RuntimeError("The executable did not accept the exit request.")
            if process.wait(timeout=15) != 0:
                raise RuntimeError("The executable did not exit cleanly.")
        finally:
            if process.poll() is None:
                subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                               check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                process.wait(timeout=10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    check(args.executable)
    print("Windows executable startup, user documents and local export passed.")


if __name__ == "__main__":
    main()
