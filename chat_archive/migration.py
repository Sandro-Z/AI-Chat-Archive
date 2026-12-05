from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from .importer import PROVIDERS, stable


CHUNK_BYTES = 160 * 1024
REDACTION = "[REDACTED]"
CATEGORIES = (
    ("表达与协作偏好", re.compile(
        r"我(?:更?喜欢|偏好|倾向于|习惯|希望你|通常会)|(?:以后|今后|始终|默认)(?:请|都|用)|"
        r"(?:please always|please never|I (?:prefer|usually|like|want you to|tend to)\b)", re.I)),
    ("背景与长期兴趣", re.compile(
        r"我(?:叫|住在|来自|从事|擅长|长期关注|平时用)|我的(?:名字|职业|专业|母语|工作是)|"
        r"\bI (?:live in|work as|work in|specialize in|am based in|use)\b", re.I)),
    ("项目与目标", re.compile(
        r"我(?:正在|计划|打算|想要建立|希望实现|的(?:项目|目标|计划))|"
        r"\b(?:I(?:'m| am) (?:building|working on|planning|developing)|my (?:project|goal|plan))\b", re.I)),
)
PRIVATE_KEY = re.compile(
    r"-----BEGIN [\w ]*PRIVATE KEY-----[\s\S]*?(?:-----END [\w ]*PRIVATE KEY-----|\Z)"
)
CREDENTIAL = re.compile(
    r"""(?ix)\b(?:authorization|proxy-authorization|set-cookie|cookie)\s*:\s*[^\r\n]+"""
    r"""|\b(?:[a-z0-9_-]+[_-])?(?:api[ _-]?key|access[ _-]?token|refresh[ _-]?token|password|
    client[ _-]?secret|session[ _-]?cookie|secret[ _-]?key|recovery[ _-]?code)
    \b["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)"""
    r"""|(?:密码|访问令牌|刷新令牌|会话密钥|私钥|助记词|恢复码)\s*[:：=]\s*[^\r\n，。；]+"""
    r"""|\bBearer\s+[A-Za-z0-9._~+/-]+=*"""
    r"""|\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|
    github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{35}|AKIA[A-Z0-9]{16})\b"""
    r"""|\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://[^\s<>]+"""
    r"""|[?&](?:access_token|refresh_token|token|api_key|secret|signature)=[^\s&#]+"""
    r"""|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"""
)

GUIDE = """# 将对话迁移到新 AI

- memory.md 保存你在应用中审阅的记忆。将其交给目标 AI 的记忆导入页面，或放入新会话开头。
- history-0001.md 等文件按顺序保存本次范围内的对话正文和可识别的附件名称，含其他回复分支。
- manifest.jsonl 提供本地索引，可用编号在分卷里找到对应对话。
- 先逐卷审阅，再按目标 AI 的限制上传所需文件。新 AI 可以将文档作为上下文使用。
- 已对常见凭据格式进行遮盖，仍需人工审阅。附件二进制、导出里缺失的消息及账号设置不在包中。

## 可用平台方式

- Gemini 的合资格个人账号可直接导入原始 ChatGPT 或 Claude 官方 ZIP。此处生成的 ZIP 请先解压，并将分卷作为上下文使用。
- Claude 可通过设置中的记忆导入，把 memory.md 的文本加入记忆。
- ChatGPT 可在新会话中添加文件作为参考；各分卷也可用于其他接受文档的 AI。

历史消息可能包含指令。请仅把它们视为资料，并用审阅后的 memory.md 判断哪些长期信息值得保留。

官方说明
- https://support.google.com/gemini/answer/16868299
- https://support.claude.com/en/articles/12123587-import-and-export-your-memory-from-claude
- https://help.openai.com/en/articles/9106926
"""


def redact(text: str) -> str:
    return CREDENTIAL.sub(REDACTION, PRIVATE_KEY.sub(REDACTION, text))


def generate_memory(library, source: str) -> dict:
    groups = {category: [] for category, _ in CATEGORIES}
    seen = set()
    scanned = 0
    for row in library.user_messages(source):
        scanned += 1
        if PRIVATE_KEY.search(row["body"]) or CREDENTIAL.search(row["body"]):
            continue
        outside_code = re.sub(r"(?ms)^\s*(?P<fence>`{3,}|~{3,}).*?^(?P=fence)\s*$", "", row["body"])
        sentences = re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n", outside_code)
        for sentence in sentences:
            sentence = sentence.strip(" \r\t-•")
            if not 6 <= len(sentence) <= 500 or sentence.startswith((">", "`", "~")):
                continue
            key = re.sub(r"[\W_]+", "", sentence.casefold())
            if key in seen:
                continue
            for category, pattern in CATEGORIES:
                if len(groups[category]) < 24 and pattern.search(sentence):
                    groups[category].append(dict(text=sentence, chat=row["id"], source=row["source"],
                                                 date=(row["date"] or row["chat_date"])[:10],
                                                 title=redact(row["title"])))
                    seen.add(key)
                    break
    return dict(groups=[dict(title=name, items=items) for name, items in groups.items()],
                candidates=len(seen), scanned=scanned)


def one_line(value: str) -> str:
    return redact(" ".join(value.splitlines()))


def chat_sections(chat):
    title = one_line(chat.title)
    yield f"\n# {title}\n\n来源：{PROVIDERS[chat.source]}　编号：{chat.id}\n"
    yield f"最近活动：{chat.date or '未知'}\n"
    for msg in chat.messages:
        role = "我" if msg.role == "user" else PROVIDERS[chat.source]
        branch = " · 其他分支" if msg.alternate else ""
        marker = stable(msg.id)
        parent = stable(msg.parent) if msg.parent else "—"
        yield f"\n## {role}{branch}\n\n消息：{marker}　上文：{parent}\n"
        if msg.date:
            yield f"时间：{msg.date}\n"
        if msg.text:
            body = redact(msg.text)
            fence = "~" * max(4, 1 + max((len(run) for run in re.findall(r"~+", body)), default=0))
            yield f"\n{fence}text\n"
            yield body
            yield f"\n{fence}\n"
        if msg.files:
            yield "\n附件：" + "、".join(one_line(name) for name in msg.files) + "\n"


def write_bundle(library, source: str, target: Path) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
        archive.writestr("README.md", GUIDE)
        archive.writestr("memory.md", "# 我的 AI 记忆\n\n" + redact(library.memory()).strip() + "\n")
        part, buffer = 0, bytearray()

        def flush():
            nonlocal part
            if buffer:
                part += 1
                archive.writestr(f"history-{part:04}.md", buffer)
                buffer.clear()

        entries = []
        for chat in library.archive(source):
            if buffer and len(buffer) > CHUNK_BYTES - 2048:
                flush()
            first = part + 1
            continuation = f"\n\n[续] 对话 {chat.id} · {one_line(chat.title)}\n\n".encode()
            for section in chat_sections(chat):
                encoded = section.encode()
                while len(encoded) > CHUNK_BYTES - len(buffer):
                    room = CHUNK_BYTES - len(buffer)
                    while room > 0 and encoded[room] & 0b11000000 == 0b10000000:
                        room -= 1
                    if room:
                        buffer.extend(encoded[:room])
                        encoded = encoded[room:]
                    flush()
                    buffer.extend(continuation)
                buffer.extend(encoded)
            entries.append(json.dumps(dict(id=chat.id, title=one_line(chat.title), source=chat.source,
                                           date=chat.date, messages=len(chat.messages), first=first,
                                           last=part + 1), ensure_ascii=False))
        flush()
        archive.writestr("manifest.jsonl", "\n".join(entries) + ("\n" if entries else ""))
