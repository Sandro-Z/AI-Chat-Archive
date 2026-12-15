"""Linear conversations from AI Studio, generic message lists and labelled transcripts."""

from __future__ import annotations

import re

from .records import Chat, Message, as_date, attachment_name, file_names, ident, objects, stable, string, title_for


USERS = {"user", "human", "you", "me", "用户", "我", "你", "您", "提问"}
ASSISTANTS = {"assistant", "model", "bot", "ai", "助手", "回答", "回复", "模型",
              "chatgpt", "gpt", "gemini", "claude", "deepseek", "grok"}
LABEL = re.compile(
    r"^\s{0,3}(?P<heading>#{1,6}\s+)?(?P<bold>\*\*)?"
    r"(?P<name>[a-zA-Z一-龥]{1,16})(?:\*\*)?\s*(?P<colon>[:：])?(?:\*\*)?\s*(?P<body>.*)$"
)
FENCE = re.compile(r"^ {0,3}([~]{3,}|[`]{3,})")
ASSETS = {"driveImage": "图片", "inlineImage": "图片", "driveAudio": "音频", "driveVideo": "视频",
          "driveDocument": "文档", "driveFile": "附件", "inlineFile": "附件", "inlineData": "附件",
          "fileData": "附件"}


def role_name(label: str) -> str:
    name = label.strip().rstrip(":：").casefold()
    if name in USERS:
        return "user"
    if name in ASSISTANTS or name.startswith("gpt-"):
        return "assistant"
    return ""


def message_role(item: dict) -> str:
    value = item.get("role") or item.get("author") or item.get("sender") or item.get("from")
    if isinstance(value, dict):
        value = value.get("role") or value.get("name")
    return string(value).strip().casefold()


def inferred_source(row: dict, labels: set[str], fallback: str) -> str:
    model = string(row.get("model")).casefold()
    provider = string(row.get("provider") or row.get("source")).casefold()
    for name in ("chatgpt", "gemini", "claude", "deepseek", "grok"):
        if name in labels or provider == name or model.startswith(name):
            return name
    if model.startswith("gpt-") or provider == "openai" or "gpt" in labels:
        return "chatgpt"
    return fallback


def hidden(part: dict) -> bool:
    return bool(part.get("isThought") or part.get("thought") or part.get("is_thought")
                or part.get("isHidden") or part.get("is_visually_hidden_from_conversation")
                or part.get("type") in ("thinking", "reasoning", "thought", "redacted_thinking"))


def message_body(item: dict) -> tuple[str, tuple[str, ...]]:
    content = item.get("content")
    block = content if isinstance(content, dict) else item
    if hidden(block):
        return "", ()
    parts = content if isinstance(content, list) else block.get("parts")
    parts = parts if isinstance(parts, list) else []
    text = string(content) or string(block.get("text")) or string(item.get("message"))
    names = list(file_names(item.get("attachments"), item.get("files")))
    fragments = []
    for part in parts:
        if isinstance(part, str):
            fragments.append(part)
        elif isinstance(part, dict) and not hidden(part):
            fragments.append(string(part.get("text")))
    # Studio often stores both the rendered text and a parts copy.
    if not text or any(hidden(p) for p in objects(parts)):
        text = "\n\n".join(filter(None, fragments))
    for part in (block, *objects(parts)):
        if hidden(part):
            continue
        for key, label in ASSETS.items():
            asset = part.get(key)
            if isinstance(asset, dict):
                names.append(attachment_name(asset) or label)
    return text.strip(), tuple(dict.fromkeys(names))


def linear_chat(row: dict, fallback: str) -> Chat | None:
    studio = row.get("chunkedPrompt")
    if isinstance(studio, dict):
        items = studio.get("chunks")
    else:
        items = next((row[k] for k in ("messages", "contents", "turns", "history", "chunks")
                      if isinstance(row.get(k), list)), None)
    if not items:
        return None

    messages = []
    labels = set()
    seen = set()
    for item in objects(items):
        label = message_role(item)
        role = role_name(label)
        if not role or hidden(item):
            continue
        text, files = message_body(item)
        if not text and not files:
            continue
        labels.add(label)
        date = message_date(item)
        key = ident(item.get("id")) or ident(item.get("message_id"))
        if not key or key in seen:
            key = stable(str(len(messages)), role, date, text, *files)
        seen.add(key)
        messages.append(Message(key, role, text, date, messages[-1].id if messages else "", files=files))
    if not messages:
        return None

    gemini_parts = "model" in labels and any("parts" in i for i in objects(items))
    if isinstance(studio, dict) or "contents" in row or gemini_parts:
        source = "gemini"
    else:
        source = inferred_source(row, labels, fallback)
    title = title_for(row.get("title") or row.get("name"), messages)
    date = as_date(row.get("updateTime") or row.get("updated_at") or row.get("update_time"))
    date = date or max(m.date for m in messages) or message_date(row)
    original = ident(row.get("conversation_id") or row.get("conversationId") or row.get("id") or row.get("uuid"))
    # Local message numbers often start at 1 in every file. They cannot identify a conversation.
    key = original or stable(title, date, *(stable(m.role, m.text, m.date, *m.files) for m in messages))
    return Chat(stable("linear", source, key), source, title, date, messages)


def message_date(item: dict) -> str:
    return as_date(item.get("createTime") or item.get("create_time") or item.get("created_at")
                   or item.get("timestamp") or item.get("time") or item.get("date"))


def labelled_chat(text: str, fallback: str) -> Chat | None:
    rows = []
    label = fence = title = ""
    body = []
    for line in text.splitlines():
        marker = FENCE.match(line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not line[marker.end():].strip():
                fence = ""
        match = None if marker or fence else LABEL.match(line)
        if (match and role_name(match["name"])
                and (match["colon"] or (not match["body"] and (match["heading"] or match["bold"])))):
            if label:
                rows.append({"role": label, "text": "\n".join(body)})
            label = match["name"]
            body = [match["body"]]
        elif label:
            body.append(line)
        elif not title and line.startswith("# ") and not fence:
            title = line[2:].strip()
    if label:
        rows.append({"role": label, "text": "\n".join(body)})
    # A lone "User: ..." is common in logs and metadata.
    if len({role_name(r["role"]) for r in rows if r["text"].strip()}) < 2:
        return None
    return linear_chat({"title": title, "messages": rows}, fallback)
