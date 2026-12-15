from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class Message:
    id: str
    role: str
    text: str
    date: str = ""
    parent: str = ""
    alternate: bool = False
    files: tuple[str, ...] = ()


@dataclass
class Chat:
    id: str
    source: str
    title: str
    date: str
    messages: list[Message]
    merge_events: bool = False


def stable(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:28]


def string(value) -> str:
    return value if isinstance(value, str) else ""


def ident(value) -> str:
    return str(value) if isinstance(value, (str, int)) else ""


def objects(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def as_date(value, *, milliseconds=False) -> str:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            seconds = value / 1000 if milliseconds or abs(value) >= 10**11 else value
            dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
        elif isinstance(value, str):
            dt = datetime.fromisoformat(value.strip())
        else:
            return ""
        return (dt.replace(tzinfo=dt.tzinfo or timezone.utc)
                .astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"))
    except (ValueError, OverflowError, OSError):
        return ""


def attachment_name(value) -> str:
    if isinstance(value, dict):
        value = next((value[key] for key in ("file_name", "filename", "name", "path", "asset_pointer")
                      if isinstance(value.get(key), str) and value[key]), "")
    value = string(value).replace("\\", "/").rstrip("/")
    if "://" in value:
        scheme, value = value.split("://", 1)
        if scheme not in ("file-service", "sediment", "vault", "attachment"):
            return ""
    return value.rsplit("/", 1)[-1][:512]


def file_names(*groups) -> tuple[str, ...]:
    names = []
    for group in groups:
        if isinstance(group, list):
            names.extend(attachment_name(item) for item in group)
    return tuple(dict.fromkeys(filter(None, names)))


def title_for(title, messages: list[Message]) -> str:
    first = next((m.text for m in messages if m.role == "user" and m.text.strip()), "")
    return (string(title).strip() or first.strip() or "未命名对话").splitlines()[0][:240]
