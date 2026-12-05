"""Smoke-test the packaged Windows Python and application on a Windows runner."""

from __future__ import annotations

import argparse
import re
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


def check(archive_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="AI Chat Archive test ") as temp:
        folder = Path(temp)
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(folder)
        package = folder / "AI-Chat-Archive"
        app = package / "app"
        log = folder / "startup.log"
        with log.open("wb") as output:
            process = subprocess.Popen(
                [
                    str(package / "runtime" / "python.exe"), "-B", str(app / "run.py"),
                    "--port", "0", "--data-dir", str(folder / "library"),
                ],
                cwd=app,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        try:
            opener = build_opener(ProxyHandler({}))
            deadline = time.monotonic() + 20
            while process.poll() is None and time.monotonic() < deadline:
                if match := re.search(rb"http://127\.0\.0\.1:[0-9]{1,5}", log.read_bytes()):
                    try:
                        with opener.open(match[0].decode("ascii"), timeout=2) as response:
                            if response.status == 200 and b'id="open-import"' in response.read():
                                return
                    except (URLError, TimeoutError):
                        pass
                time.sleep(0.15)
            raise RuntimeError("The portable application did not serve its local page.")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    check(args.archive)
    print("Windows portable app served its local page.")


if __name__ == "__main__":
    main()
