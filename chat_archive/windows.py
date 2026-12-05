"""Storage and desktop process integration for the Windows app."""

from __future__ import annotations

import ctypes
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID

from .library import DATABASE_FILENAME


GUID_DOCUMENTS = UUID("FDD39AD0-238F-46AF-ADB4-6C85480369C7")
USER_GUIDE = "使用说明.md"


def documents_folder() -> Path:
    """Use the current Documents known folder, including Windows folder redirection."""
    from ctypes import wintypes

    ole32 = ctypes.WinDLL("ole32")
    shell32 = ctypes.WinDLL("shell32")
    ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
    ole32.CoTaskMemFree.restype = None
    ole32.CoUninitialize.argtypes = ()
    ole32.CoUninitialize.restype = None
    shell32.SHGetKnownFolderPath.argtypes = (
        ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p),
    )
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long

    status = ole32.CoInitializeEx(None, 2)
    pointer = ctypes.c_void_p()
    try:
        # RPC_E_CHANGED_MODE also means COM is already initialized on this thread.
        if status >= 0 or (status & 0xFFFFFFFF) == 0x80010106:
            folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(GUID_DOCUMENTS.bytes_le)
            result = shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0x4000, None, ctypes.byref(pointer))
            if result == 0 and pointer.value:
                return Path(ctypes.wstring_at(pointer.value))
        return Path.home() / "Documents"
    finally:
        if pointer.value:
            ole32.CoTaskMemFree(pointer)
        if status >= 0:
            ole32.CoUninitialize()


def legacy_database() -> Path:
    local_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return local_data / "AI Chat Archive" / DATABASE_FILENAME


def document_sources() -> dict[str, Path]:
    if getattr(sys, "frozen", False):
        directory = Path(__file__).resolve().parent / "windows-docs"
        return {name: directory / name for name in (USER_GUIDE, "LICENSE", "Python-LICENSE.txt",
                                                      "PyInstaller-LICENSE.txt")}
    root = Path(__file__).resolve().parents[1]
    return {USER_GUIDE: root / "packaging" / "windows-guide.md", "LICENSE": root / "LICENSE"}


def install_if_absent(staged: Path, destination: Path) -> None:
    try:
        if os.name == "nt":
            staged.rename(destination)
        else:
            os.link(staged, destination)
    except FileExistsError:
        pass


def prepare_data_directory(folder: Path, previous: Path | None) -> None:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / DATABASE_FILENAME
    missing = {name: source for name, source in document_sources().items()
               if not (folder / name).exists()}
    migrate = previous is not None and not target.exists() and previous.is_file()
    if not missing and not migrate:
        return

    with tempfile.TemporaryDirectory(prefix=".archive-setup-", dir=folder) as temporary:
        staging = Path(temporary)
        for name, source in missing.items():
            staged_document = staging / name
            shutil.copyfile(source, staged_document)
            install_if_absent(staged_document, folder / name)
        if migrate:
            staged_database = staging / target.name
            source_uri = previous.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(source_uri, uri=True, timeout=10)) as old:
                with closing(sqlite3.connect(staged_database)) as new:
                    old.backup(new)
                    new.execute("PRAGMA journal_mode=DELETE")
            install_if_absent(staged_database, target)


@contextmanager
def system_dll_search():
    bundle = getattr(sys, "_MEIPASS", None)
    if os.name != "nt" or not bundle:
        yield
        return
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    set_directory = kernel.SetDllDirectoryW
    set_directory.argtypes = (wintypes.LPCWSTR,)
    set_directory.restype = wintypes.BOOL
    if not set_directory(None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        set_directory(bundle)


def show_startup_error() -> None:
    message = "无法启动对话档案。请确认 Windows「文档」中的 AI-Chat-Archive 文件夹可写，然后重试。"
    ctypes.windll.user32.MessageBoxW(None, message, "对话档案", 0x10)
