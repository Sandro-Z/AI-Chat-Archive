from __future__ import annotations

import codecs
import json
import re
import zipfile
import zlib
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from .records import (Chat, Message, as_date, file_names, ident, objects,
                      stable, string, title_for)
from .transcripts import labelled_chat, linear_chat, message_role, role_name


MIB = 1024 ** 2
MAX_UPLOAD = 8 * 1024 * MIB
MAX_MEMBER = 256 * MIB
MAX_SELECTED = 1024 * MIB
PROVIDERS = {"chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude",
             "deepseek": "DeepSeek", "grok": "Grok", "other": "其他"}
CONVERSATIONS_FILE = re.compile(r"conversations?(?:[-_ ]?\d+)?\.json$")
ACTIVITY_FILE = re.compile(r"(?:my[ _-]?activity|gemini(?: apps)?(?: activity)?)(?:[-_ ]?\d+)?\.(json|html?)$")
PROMPT = re.compile(
    r"^(?:prompted|asked gemini|asked|输入了|提示了|询问了|向 gemini 提问|已提示|"
    r"提出了提示|提示した|gemini に質問|le preguntaste a gemini|has preguntado|"
    r"vous avez demandé|eingabe|gefragt)\s*[:：]?\s*", re.I
)
RESPONSE = re.compile(r"^(?:gemini (?:responded|response|said)|response|回复|回答|响应)(?=[:：\s]|$)\s*[:：]?\s*", re.I)


class ImportIssue(ValueError):
    pass


@dataclass
class ImportResult:
    chats: list[Chat] = field(default_factory=list)
    files: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)


def thread_messages(visible: dict[str, Message], parents: dict[str, str], head: str,
                    sort_key=None) -> list[Message]:
    if not visible:
        return []
    if sort_key is None:
        def sort_key(key):
            return visible[key].date

    hidden_parents = {}

    def visible_parent(key):
        path = set()
        key = parents.get(key, "")
        while key and key not in visible and key not in hidden_parents and key not in path:
            path.add(key)
            key = parents.get(key, "")
        parent = key if key in visible else hidden_parents.get(key, "")
        for hidden in path:
            hidden_parents[hidden] = parent
        return parent

    links = {key: visible_parent(key) for key in visible}
    if head not in parents:
        with_children = set(links.values())
        leaves = [key for key in visible if key not in with_children]
        head = max(leaves or visible, key=sort_key)

    chain = []
    visited = set()
    while head in parents and head not in visited:
        visited.add(head)
        if head in visible:
            chain.append(head)
        head = parents[head]
    main = set(chain)
    other = sorted((key for key in visible if key not in main), key=sort_key)
    return [replace(visible[key], parent=links[key] if links[key] != key else "", alternate=key not in main)
            for key in [*reversed(chain), *other]]


def openai_chat(row: dict) -> Chat | None:
    mapping = row.get("mapping")
    if not isinstance(mapping, dict):
        return None
    visible = {}
    parents = {}
    for key, node in mapping.items():
        if not isinstance(node, dict):
            continue
        parents[key] = string(node.get("parent"))
        msg = node.get("message")
        if not isinstance(msg, dict):
            continue
        author = msg.get("author")
        role = author.get("role") if isinstance(author, dict) else None
        meta = msg.get("metadata")
        meta = meta if isinstance(meta, dict) else {}
        content = msg.get("content")
        if role not in ("user", "assistant") or meta.get("is_visually_hidden_from_conversation"):
            continue
        if msg.get("recipient") not in (None, "all") or not isinstance(content, dict):
            continue
        if content.get("content_type") in ("thoughts", "reasoning_recap", "execution_output"):
            continue
        parts = content.get("parts")
        parts = parts if isinstance(parts, list) else []
        body = "\n\n".join(part if isinstance(part, str) else string(part.get("text"))
                           for part in parts if isinstance(part, (str, dict)))
        body = body or string(content.get("text"))
        assets = [part for part in objects(parts) if part.get("asset_pointer") or part.get("file_name")]
        files = file_names(meta.get("attachments")) or file_names(assets)
        if body.strip() or files:
            visible[key] = Message(key, role, body, as_date(msg.get("create_time")), files=files)
    head = string(row.get("current_node"))
    if visible and head not in parents:
        with_children = set(parents.values())
        leaves = [key for key in visible if key not in with_children]
        head = max(leaves or visible, key=lambda key: visible[key].date)
    messages = thread_messages(visible, parents, head)
    if not messages:
        return None
    chat_id = ident(row.get("id")) or ident(row.get("conversation_id")) or messages[0].id
    date = as_date(row.get("update_time")) or max(m.date for m in messages) or as_date(row.get("create_time"))
    return Chat(stable("chatgpt", chat_id), "chatgpt", title_for(row.get("title"), messages), date, messages)


def claude_chat(row: dict) -> Chat | None:
    messages = []
    for item in objects(row.get("chat_messages")):
        role = {"human": "user", "user": "user", "assistant": "assistant"}.get(string(item.get("sender")))
        if not role:
            continue
        body = "\n\n".join(string(block.get("text")) for block in objects(item.get("content"))
                           if block.get("type") in (None, "text") and string(block.get("text")))
        body = body or string(item.get("text"))
        files = file_names(item.get("attachments"), item.get("files"))
        if not body.strip() and not files:
            continue
        date = as_date(item.get("created_at")) or as_date(item.get("updated_at"))
        message_id = ident(item.get("uuid")) or ident(item.get("id"))
        parent = messages[-1].id if messages else ""
        messages.append(Message(message_id or stable(date, body, str(len(messages))), role, body, date,
                                parent, files=files))
    if not messages:
        return None
    chat_id = ident(row.get("uuid")) or ident(row.get("id")) or messages[0].id
    date = as_date(row.get("updated_at")) or max(m.date for m in messages) or as_date(row.get("created_at"))
    return Chat(stable("claude", chat_id), "claude", title_for(row.get("name"), messages), date, messages)


def deepseek_mapping(mapping) -> bool:
    return isinstance(mapping, dict) and any(
        isinstance(node, dict) and isinstance(msg := node.get("message"), dict)
        and isinstance(msg.get("fragments"), list) and "author" not in msg
        for node in mapping.values()
    )


def deepseek_chat(row: dict) -> Chat | None:
    chat_id = ident(row.get("id"))
    if not chat_id:
        return None
    mapping = row.get("mapping")
    if isinstance(mapping, dict):
        nodes = ((key, node.get("parent"), node.get("message"))
                 for key, node in mapping.items() if isinstance(node, dict))
    else:
        nodes = ((ident(msg.get("id")), msg.get("parent_id"), msg) for msg in objects(row.get("messages")))

    parents = {}
    visible = {}
    for key, parent, msg in nodes:
        if not key:
            continue
        parents[key] = ident(parent)
        if not isinstance(msg, dict):
            continue
        fragments = list(objects(msg.get("fragments")))
        role = string(msg.get("role")).casefold()
        if not role:
            role = "user" if any(f.get("type") in ("REQUEST", "FILE") for f in fragments) else "assistant"
        if role not in ("user", "assistant"):
            continue
        types = ("REQUEST",) if role == "user" else ("RESPONSE", "TEMPLATE_RESPONSE")
        text = "\n\n".join(content for fragment in fragments if fragment.get("type") in types
                           and (content := string(fragment.get("content"))))
        files = file_names(*(f.get("files") for f in fragments if f.get("type") == "FILE"))
        if text.strip() or files:
            visible[key] = Message(key, role, text, as_date(msg.get("inserted_at")), files=files)

    def message_order(key):
        number = int(key) if key.isascii() and key.isdecimal() and len(key) <= 20 else -1
        return number, visible[key].date

    head = ident(row.get("current_message_id")) or ident(row.get("current_node"))
    messages = thread_messages(visible, parents, head, message_order)
    if not messages:
        return None
    date = as_date(row.get("updated_at")) or max(m.date for m in messages) or as_date(row.get("inserted_at"))
    return Chat(stable("deepseek", chat_id), "deepseek", title_for(row.get("title"), messages), date, messages)


def grok_date(value) -> str:
    if isinstance(value, dict):
        value = value.get("$date")
        if isinstance(value, dict):
            try:
                value = int(value.get("$numberLong"))
            except (TypeError, ValueError, OverflowError):
                return ""
        return as_date(value, milliseconds=True)
    return as_date(value)


def grok_image_names(urls) -> list[str]:
    names = []
    if isinstance(urls, list):
        for url in urls:
            try:
                path = urlsplit(string(url)).path
            except ValueError:
                continue
            names.append(path)
    return names


def grok_chat(row: dict) -> Chat | None:
    info = row["conversation"]
    chat_id = ident(info.get("id"))
    if not chat_id:
        return None
    parents = {}
    visible = {}
    for index, item in enumerate(objects(row.get("responses"))):
        response = item.get("response")
        if not isinstance(response, dict):
            continue
        date = grok_date(response.get("create_time"))
        text = string(response.get("message"))
        key = ident(response.get("_id")) or ident(response.get("id")) or stable(date, text, str(index))
        parents[key] = ident(response.get("parent_response_id"))
        sender = string(response.get("sender")).casefold()
        if sender in ("human", "user"):
            role = "user"
        elif sender == "assistant" or sender.startswith("grok-"):
            role = "assistant"
        else:
            continue
        files = file_names(response.get("file_attachments"), grok_image_names(response.get("generated_image_urls")))
        if text.strip() or files:
            visible[key] = Message(key, role, text, date, files=files)
    if not visible:
        return None

    if any(parent in parents for parent in parents.values()):
        messages = thread_messages(visible, parents, ident(info.get("leaf_response_id")))
    else:
        messages = []
        for message in sorted(visible.values(), key=lambda msg: msg.date):
            messages.append(replace(message, parent=messages[-1].id if messages else ""))

    date = grok_date(info.get("modify_time")) or max(m.date for m in messages) or grok_date(info.get("create_time"))
    return Chat(stable("grok", chat_id), "grok", title_for(info.get("title"), messages), date, messages)


@dataclass
class HtmlNode:
    tag: str
    attrs: dict
    children: list = field(default_factory=list)

    def has(self, css_class: str) -> bool:
        return css_class in (self.attrs.get("class") or "").split()

    def find(self, predicate):
        matches = []
        stack = [self]
        while stack:
            current = stack.pop()
            if predicate(current):
                matches.append(current)
            stack.extend(child for child in reversed(current.children) if isinstance(child, HtmlNode))
        return matches


class HtmlTree(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
            "source", "track", "wbr"}

    def __init__(self, data: str):
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode("", {})
        self.stack = [self.root]
        self.feed(data)
        self.close()

    def handle_starttag(self, tag, attrs):
        if len(self.stack) >= 256 and tag not in self.VOID:
            raise ImportIssue("HTML 结构层级过深。")
        node = HtmlNode(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def html_text(node: HtmlNode, *, omit=frozenset()) -> str:
    if id(node) in omit or node.tag in {"script", "style", "template", "iframe", "svg", "noscript"}:
        return ""
    if node.tag == "br":
        return "\n"
    inner = "".join(html_text(child, omit=omit) if isinstance(child, HtmlNode) else child
                    for child in node.children)
    if node.tag == "pre":
        fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", inner)), default=0))
        return f"\n{fence}\n{inner.rstrip()}\n{fence}\n"
    if node.tag in {"strong", "b"}:
        return f"**{inner}**" if inner.strip() else inner
    if node.tag in {"li", "dd"}:
        return f"\n- {inner.strip()}\n"
    if node.tag in {"p", "div", "section", "h1", "h2", "h3", "tr", "blockquote"}:
        return f"\n{inner.strip()}\n"
    return inner


def takeout_thread(url) -> str:
    try:
        parsed = urlsplit(string(url))
    except ValueError:
        return ""
    if parsed.scheme != "https" or parsed.hostname != "gemini.google.com":
        return ""
    match = re.search(r"/app/([A-Za-z0-9_-]{5,})(?:/|$)", parsed.path)
    return match.group(1) if match else ""


def takeout_date(value) -> str:
    if date := as_date(value):
        return date
    match = re.fullmatch(r"(.+?)(?:\s+([A-Z]{2,5}|[+-]\d{4}))?", string(value).strip())
    if match is None:
        return ""
    zone = match[2] or "UTC"
    offsets = {"UTC": "+0000", "GMT": "+0000", "SGT": "+0800", "CST": "-0600",
               "CDT": "-0500", "EDT": "-0400", "EST": "-0500", "PDT": "-0700", "PST": "-0800"}
    offset = offsets.get(zone, zone)
    for pattern in ("%b %d, %Y, %I:%M:%S %p", "%b %d, %Y, %H:%M:%S",
                    "%d %b %Y, %H:%M:%S", "%Y年%m月%d日 %H:%M:%S"):
        try:
            return as_date(datetime.strptime(f"{match[1]} {offset}", f"{pattern} %z").isoformat())
        except ValueError:
            continue
    return ""


@dataclass(frozen=True)
class GeminiEvent:
    prompt: str
    reply: str
    time: str
    thread: str = ""
    files: tuple[str, ...] = ()
    original_time: str = ""


def gemini_event(row: dict, assume_gemini: bool) -> GeminiEvent | None:
    products = row.get("products")
    labels = [string(row.get("header"))]
    if isinstance(products, list):
        labels.extend(string(value) for value in products)
    if not (assume_gemini or any("gemini" in label.casefold() for label in labels)):
        return None
    title = string(row.get("title"))
    prompt = string(row.get("prompt")) or string(row.get("query"))
    if not prompt and (match := PROMPT.match(title)):
        prompt = title[match.end():]
    response = row.get("response")
    reply = string(response) or (string(response.get("text")) if isinstance(response, dict) else "")
    reply = reply or string(row.get("answer")) or string(row.get("responseText"))
    heading = string(row.get("description"))
    if not reply and (match := RESPONSE.match(heading)):
        reply = heading[match.end():]
    for detail in objects(row.get("details")):
        name = string(detail.get("name"))
        if not reply and (match := RESPONSE.match(name)):
            reply = string(detail.get("value")) or name[match.end():]
    files = file_names(row.get("attachments"), row.get("files"))
    if not prompt.strip() and not reply.strip():
        return None
    raw_date = string(row.get("time")) or string(row.get("timestamp"))
    return GeminiEvent(prompt.strip(), reply.strip(), takeout_date(raw_date),
                       takeout_thread(row.get("titleUrl")), files, raw_date)


def gemini_chats(events: list[GeminiEvent]) -> list[Chat]:
    grouped: dict[str, dict[str, GeminiEvent]] = OrderedDict()
    for event in events:
        event_id = stable(event.time or event.original_time, event.prompt, event.reply, *event.files)
        group = event.thread or event_id
        grouped.setdefault(group, {})[event_id] = event
    chats = []
    for group, group_events in grouped.items():
        messages = []
        for key, event in sorted(group_events.items(), key=lambda pair: pair[1].time):
            parent = messages[-1].id if messages else ""
            if event.prompt or event.files:
                messages.append(Message(f"{key}-u", "user", event.prompt, event.time, parent, files=event.files))
                parent = messages[-1].id
            if event.reply:
                messages.append(Message(f"{key}-a", "assistant", event.reply, event.time, parent))
        chats.append(Chat(stable("gemini", group), "gemini", title_for("", messages),
                          max(m.date for m in messages), messages, merge_events=True))
    return chats


def has_export_links(data) -> bool:
    if not isinstance(data, dict) or "conversations" not in data:
        return False
    links = data["conversations"]
    if isinstance(links, dict):
        links = [links]
    return any("export_url" in row for row in objects(links))


def json_rows(data, depth=0):
    """Unwrap export containers, stopping at the conversation or message boundary."""
    if depth > 8:
        return
    if isinstance(data, list):
        if any(role_name(message_role(item)) and any(k in item for k in ("content", "text", "parts", "message"))
               for item in objects(data)):
            yield {"messages": data}
        else:
            for item in objects(data):
                yield from json_rows(item, depth + 1)
    elif isinstance(data, dict):
        if not any(k in data for k in ("mapping", "chat_messages", "responses", "chunkedPrompt",
                                       "messages", "contents", "turns", "history", "chunks")):
            containers = [data[k] for k in ("conversations", "activity", "items", "activities", "chats",
                                             "data", "conversation", "chat", "payload")
                          if isinstance(data.get(k), (list, dict))]
            if containers:
                for container in containers:
                    yield from json_rows(container, depth + 1)
                return
        yield data


def collect_json(data, result: ImportResult, events: list[GeminiEvent], assume_gemini: bool,
                 fallback: str = "other") -> None:
    if has_export_links(data):
        result.warn("识别到 Claude 的下载清单。请在 Claude 的导出邮件流程中下载对话 ZIP，再导入 ZIP。")
        return
    for row in json_rows(data):
        chat = None
        if isinstance(row.get("conversation"), dict) and isinstance(row.get("responses"), list):
            chat = grok_chat(row)
        elif deepseek_mapping(row.get("mapping")) or ("inserted_at" in row and isinstance(row.get("messages"), list)):
            chat = deepseek_chat(row)
        elif "mapping" in row:
            chat = openai_chat(row)
        elif "chat_messages" in row:
            chat = claude_chat(row)
        chat = chat or linear_chat(row, fallback)
        if chat:
            result.chats.append(chat)
        elif event := gemini_event(row, assume_gemini):
            events.append(event)
        else:
            result.skipped += 1


def html_role(item: HtmlNode, authors: list[HtmlNode]) -> str:
    for node in (item, *authors):
        for key in ("data-message-author-role", "data-role", "data-author"):
            if role := role_name(string(node.attrs.get(key))):
                return role
        for label in string(node.attrs.get("class")).casefold().split():
            if role := role_name(label):
                return role
            if node.has("author") and "gpt" in label:
                return "assistant"
    return role_name(html_text(authors[0])) if authors else ""


def html_conversation(section: HtmlNode, scope: HtmlNode) -> Chat | None:
    # Some single-chat exports close the conversation div early, leaving later
    # turns and timestamps as siblings. Prefer one consistent set of boundaries.
    items = scope.find(lambda n: n.has("conversation-item"))
    if not items:
        items = scope.find(lambda n: "data-message-author-role" in n.attrs)
    if not items:
        items = scope.find(lambda n: n.has("message") or "data-role" in n.attrs)
    clock = scope.find(lambda n: n.tag == "time" and "datetime" in n.attrs)
    messages = []
    for index, item in enumerate(items):
        authors = item.find(lambda node: node.has("author"))
        role = html_role(item, authors)
        if not role:
            continue
        bodies = item.find(lambda n: n.has("conversation-content") or n.has("message-content"))
        if not bodies:
            bodies = item.find(lambda n: n.has("markdown"))
        times = item.find(lambda n: n.tag == "time")
        if not times and len(clock) == len(items):
            times = [clock[index]]
        date = as_date(times[0].attrs.get("datetime")) if times else ""
        content = bodies[0] if bodies else item
        omit = {id(n) for n in (*authors, *times)}
        body = html_text(content, omit=omit).strip()
        images = content.find(lambda n: n.tag == "img") if bodies else []
        files = tuple(string(img.attrs.get("alt")).strip()[:200] or "图片" for img in images)
        if body or files:
            parent = messages[-1].id if messages else ""
            key = stable(role, body, str(len(messages)), *files)
            messages.append(Message(key, role, body, date, parent, files=files))
    if not messages:
        return None
    titles = section.find(lambda n: n.tag in ("h1", "h2", "h3", "title"))
    title = title_for(html_text(titles[0]) if titles else "", messages)
    dates = [m.date for m in messages if m.date]
    chat_id = stable("chatgpt-html", title, *(msg.id for msg in messages), *dates)
    return Chat(chat_id, "chatgpt", title, max(dates, default=""), messages)


def collect_html(data: str, result: ImportResult, events: list[GeminiEvent], assume_gemini: bool,
                 fallback: str = "other") -> None:
    root = HtmlTree(data).root
    conversations = root.find(lambda node: node.has("conversation"))
    before = len(result.chats)
    for section in conversations or [root]:
        scope = root if len(conversations) <= 1 else section
        if chat := html_conversation(section, scope):
            result.chats.append(chat)
    if len(result.chats) > before:
        return
    for script in root.find(lambda node: node.tag == "script" and "src" not in node.attrs):
        script_text = "".join(child for child in script.children if isinstance(child, str))
        assignment = re.search(r"(?:^|[;\n])\s*(?:(?:var|const|let)\s+)?jsonData\s*=\s*(?=\[)", script_text)
        if assignment:
            try:
                rows, _ = json.JSONDecoder().raw_decode(script_text, assignment.end())
            except (json.JSONDecodeError, RecursionError):
                continue
            count = len(result.chats)
            for row in objects(rows):
                if chat := openai_chat(row):
                    result.chats.append(chat)
            if len(result.chats) > count:
                return

    cards = root.find(lambda node: node.has("outer-cell"))
    for card in cards:
        headers = card.find(lambda node: node.has("header-cell"))
        cells = card.find(lambda node: node.has("content-cell"))
        header = html_text(headers[0]).casefold() if headers else ""
        if not cells or not (assume_gemini or "gemini" in header):
            continue
        text = html_text(cells[0]).strip()
        match = PROMPT.match(text)
        if not match:
            result.skipped += 1
            continue
        raw_date, date, reply = "", "", ""
        lines = text[match.end():].strip().splitlines()
        for index, line in enumerate(lines):
            if parsed := takeout_date(line):
                raw_date, date = line, parsed
                lines = lines[:index] + lines[index + 1:]
                break
        for index, line in enumerate(lines):
            if response := RESPONSE.match(line.strip().strip("*")):
                first = line.strip().strip("*")[response.end():].strip()
                reply = "\n".join([first, *lines[index + 1:]]).strip()
                lines = lines[:index]
                break
        links = cells[0].find(lambda node: node.tag == "a")
        thread = next(filter(None, (takeout_thread(link.attrs.get("href")) for link in links)), "")
        prompt = "\n".join(lines).strip()
        if prompt or reply:
            events.append(GeminiEvent(prompt, reply, date, thread, original_time=raw_date))
        else:
            result.skipped += 1
    if not cards and (chat := labelled_chat(html_text(root), fallback)):
        result.chats.append(chat)


def file_type(name: str) -> tuple[str, bool, bool]:
    path = PurePosixPath(name.replace("\\", "/"))
    base = path.name.casefold()
    gemini_dir = any("gemini" in part.casefold() for part in path.parts[:-1])
    deepseek_session = path.parent.name.casefold() == "chat_sessions" and path.suffix.casefold() == ".json"
    candidate = bool(CONVERSATIONS_FILE.fullmatch(base) or ACTIVITY_FILE.fullmatch(base) or deepseek_session
                     or base in ("converts.json", "prod-grok-backend.json")
                     or base == "chat.html" or (gemini_dir and base == "activity.json"))
    gemini = gemini_dir or base.startswith("gemini")
    return path.suffix.casefold(), candidate, gemini


PROBE_BYTES = 16 * 1024


def text_encoding(prefix: bytes) -> str:
    if prefix.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    return "utf-8-sig"


def looks_textual(prefix: bytes) -> bool:
    try:
        decoder = codecs.getincrementaldecoder(text_encoding(prefix))()
        return "\0" not in decoder.decode(prefix, final=False)
    except UnicodeError:
        return False


def json_document(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Also accept newline-delimited messages or whole conversations.
        return [json.loads(line) for line in text.split("\n") if line.strip()]


def decode_selected(data: bytes, name: str, source: str) -> tuple[ImportResult, list[GeminiEvent], str]:
    result = ImportResult()
    events = []
    _, known, gemini = file_type(name)
    gemini = gemini or source == "gemini"
    fallback = source if source in PROVIDERS else "other"
    text = data.decode(text_encoding(data)).lstrip()
    if "\0" in text:
        raise ImportIssue("文件不是可读的文本。")
    if text.startswith(("{", "[")):
        kind = "json"
        try:
            data = json_document(text)
        except json.JSONDecodeError:
            # A Markdown title or a text transcript can begin with brackets.
            chat = labelled_chat(text, fallback)
            if not chat:
                raise
            result.chats.append(chat)
            kind = "text"
        else:
            collect_json(data, result, events, gemini, fallback)
    elif text.startswith("<"):
        kind = "html"
        collect_html(text, result, events, gemini, fallback)
    else:
        kind = "text"
        if chat := labelled_chat(text, fallback):
            result.chats.append(chat)
    if result.chats or events or known:
        result.files = 1
    else:
        # Unrelated documents are normal in mixed archives, not failed conversations.
        result.skipped = 0
    return result, events, kind


def priority(item: zipfile.ZipInfo) -> int:
    suffix, known, _ = file_type(item.filename)
    if suffix in (".html", ".htm"):
        return 2
    if suffix in (".md", ".markdown", ".txt"):
        return 3
    return 0 if known else 1


def read_members(archive: zipfile.ZipFile, source: str, result: ImportResult, events: list[GeminiEvent]):
    entries = archive.infolist()
    if len(entries) > 150_000:
        raise ImportIssue("压缩包的目录条目过多。请分批导入对话文件。")
    remaining = MAX_SELECTED
    structured = set()
    seen = {}
    for item in sorted((i for i in entries if not i.is_dir() and i.file_size), key=priority):
        name = item.filename
        if item.file_size > MAX_MEMBER or item.file_size > remaining:
            result.warn("部分文件超过大小上限。请从原导出中提取并拆分这些文件后重试。")
            result.skipped += 1
            continue
        try:
            with archive.open(item) as stream:
                remaining -= min(item.file_size, PROBE_BYTES)
                prefix = stream.read(PROBE_BYTES)
                if not looks_textual(prefix):
                    continue
                remaining -= item.file_size - len(prefix)
                data = prefix + stream.read()
            parsed, activity, kind = decode_selected(data, name, source)
        except (zipfile.BadZipFile, RuntimeError, ValueError, OSError, zlib.error, EOFError):
            if file_type(name)[1] or PurePosixPath(name).suffix.casefold() in (".json", ".jsonl", ".ndjson"):
                result.skipped += 1
                result.warn("部分文件损坏、加密或使用了不支持的格式。")
            continue
        # Team exports pair a Markdown transcript with a richer JSON message tree.
        path = PurePosixPath(name.replace("\\", "/"))
        stem = (path.parent, path.stem)
        if kind == "json" and parsed.chats:
            structured.add(stem)
        elif kind == "text" and path.suffix.casefold() in (".md", ".markdown", ".txt") and stem in structured:
            continue
        # Keep distinct snapshots for Library.merge_chat, discard exact copies
        # (including legacy chat.html containing the same embedded export).
        for chat in parsed.chats:
            if seen.get(chat.id) != chat:
                seen[chat.id] = chat
                result.chats.append(chat)
        events.extend(activity)
        result.files += parsed.files
        result.skipped += parsed.skipped
        for warning in parsed.warnings:
            result.warn(warning)


def read_archive(archive_path: Path, name: str, source: str = "auto") -> ImportResult:
    result = ImportResult()
    events = []
    if name.casefold().endswith(".zip") or zipfile.is_zipfile(archive_path):
        try:
            with zipfile.ZipFile(archive_path) as archive:
                read_members(archive, source, result, events)
        except zipfile.BadZipFile:
            raise ImportIssue("ZIP 文件不完整或无法读取。") from None
    else:
        if archive_path.stat().st_size > MAX_MEMBER:
            raise ImportIssue("单个对话文件最大 256 MB。请拆分后导入。")
        try:
            result, events, _ = decode_selected(archive_path.read_bytes(), name, source)
        except (ValueError, RecursionError):
            raise ImportIssue("无法读取备份文件。请检查文件是否完整，且文本编码为 UTF-8 或带 BOM 的 UTF-16。") from None
    result.chats.extend(gemini_chats(events))
    if source in PROVIDERS:
        result.chats = [chat for chat in result.chats if chat.source == source]
    if events and source in ("auto", "gemini"):
        result.warn("Gemini 会按导出中可识别的对话标识归组。缺少标识的活动逐条展示，缺少的模型回复以原导出为准。")
    if not result.chats:
        result.warn("没有导入对话。请检查该文件是否包含聊天记录，以及所选来源是否正确。")
    return result
