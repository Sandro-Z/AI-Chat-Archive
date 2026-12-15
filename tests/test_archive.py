import json
import os
import sqlite3
import threading
import unittest
import zipfile
from contextlib import closing
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from chat_archive import server as archive_server
from chat_archive.importer import Chat, Message, ImportResult, read_archive
from chat_archive.library import Library, PAGE_SIZE
from chat_archive.migration import CHUNK_BYTES, generate_memory, redact, write_bundle
from chat_archive.server import ArchiveServer, default_data_dir
from chat_archive.windows import USER_GUIDE, documents_folder, prepare_data_directory


def gpt_fixture():
    def node(role, text, parent=None, **fields):
        return {"parent": parent, "message": {"author": {"role": role}, "create_time": 1770000000,
                "content": {"content_type": "text", "parts": [text]}, **fields}}

    return {"title": "整理工作手册", "id": "gpt-example", "update_time": 1770000000,
            "current_node": "answer", "mapping": {
                "prompt": node("user", "我正在整理一个本地工作手册。"),
                "answer": node("assistant", "正文\n\n~~~python\nprint('demo')\n~~~", "prompt"),
                "draft": node("assistant", "这是一条备选回答。", "prompt"),
                "hidden": node("assistant", "内部消息", "prompt",
                               metadata={"is_visually_hidden_from_conversation": True}),
            }}


def claude_fixture():
    return {"uuid": "claude-example", "name": "编辑风格", "updated_at": "2026-02-03T12:34:56Z",
            "chat_messages": [
                {"uuid": "a", "sender": "human", "text": "我喜欢用简明的中文回答。",
                 "attachments": [{"file_name": "本地示例.md"}]},
                {"uuid": "b", "sender": "assistant", "text": "重复的预览",
                 "content": [{"type": "text", "text": "我会这样处理。"}]},
            ]}


def takeout_fixture():
    return [
        {"header": "Gemini Apps", "title": "Prompted 第二个问题", "time": "2026-02-03T10:00:00Z",
         "titleUrl": "https://gemini.google.com/app/demothread"},
        {"products": ["Gemini Apps"], "title": "Prompted 第一个问题", "time": "2026-02-02T10:00:00Z",
         "titleUrl": "https://gemini.google.com/app/demothread", "response": {"text": "示例回复。"}},
        {"products": ["Gemini Apps"], "title": "Prompted 独立活动", "time": "2026-02-02T10:10:00Z"},
        {"header": "Search", "title": "Searched for other data", "time": "2026-02-01T10:00:00Z"},
    ]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = Path(self.dir.name)
        self.library = Library(self.folder / "library")

    def put(self, name, data):
        file = self.folder / name
        file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return self.library.import_result(read_archive(file, name))

    def test_mixed_official_zip_import_search_and_redo(self):
        filename = self.folder / "sample.zip"
        with zipfile.ZipFile(filename, "w") as file:
            file.writestr("conversations-000.json", json.dumps([gpt_fixture()]))
            file.writestr("claude/conversations.json", json.dumps([claude_fixture()]))
            file.writestr("Takeout/My Activity/Gemini Apps/MyActivity.json", json.dumps(takeout_fixture()))
            file.writestr("Takeout/My Activity/Search/MyActivity.json", '[]')
            file.writestr("account.json", "irrelevant")
        parsed = read_archive(filename, filename.name)
        self.assertEqual(self.library.import_result(parsed)["added"], 4)
        self.assertEqual(self.library.import_result(parsed)["unchanged"], 4)
        result = self.library.listing("备选回答", "all", 0)
        self.assertEqual(result["total"], 1)
        chat = self.library.chat(result["items"][0]["id"])
        self.assertEqual([item["alternate"] for item in chat["messages"]], [False, False, True])
        self.assertEqual(chat["messages"][-1]["parent"], "prompt")
        result = self.library.listing("示例回复", "gemini", 0)
        self.assertEqual(result["total"], 1)
        chat = self.library.chat(result["items"][0]["id"])
        self.assertEqual(chat["title"], "第一个问题")
        self.assertEqual(len(chat["messages"]), 3)
        result = self.library.listing("本地示例.md", "claude", 0)
        self.assertEqual(result["total"], 1)

    def test_gemini_html_and_chatgpt_legacy_html(self):
        gemini = self.folder / "Gemini.html"
        gemini.write_text("""<div class="outer-cell"><div class="header-cell">Gemini Apps</div>
          <div class="content-cell">Prompted A &amp; B<br>Feb 2, 2026, 10:00:00 AM UTC<br>
          Gemini response: C<script>ignored()</script></div></div>""", encoding="utf-8")
        parsed = read_archive(gemini, gemini.name)
        self.assertEqual(len(parsed.chats), 1)
        self.assertEqual([msg.text for msg in parsed.chats[0].messages], ["A & B", "C"])
        legacy = self.folder / "chat.html"
        legacy.write_text("<script>var jsonData = " + json.dumps([gpt_fixture()]) + ";</script>", encoding="utf-8")
        self.assertEqual(len(read_archive(legacy, legacy.name).chats[0].messages), 3)

    def test_claude_descriptor_and_filtered_source(self):
        filename = self.folder / "export.json"
        filename.write_text('{"conversations":[{"export_url":"https://example.invalid/download"}]}',
                            encoding="utf-8")
        result = read_archive(filename, filename.name)
        self.assertFalse(result.chats)
        self.assertIn("下载清单", result.warnings[0])

    def test_overlapping_sources_keep_messages(self):
        self.put("conversations.json", [claude_fixture()])
        newer = claude_fixture()
        newer["updated_at"] = "2026-04-05T00:00:00Z"
        newer["chat_messages"][1] = {"uuid": "c", "sender": "assistant", "text": "补充的内容"}
        self.assertEqual(self.put("conversations.json", [newer])["updated"], 1)
        older = claude_fixture()
        older["updated_at"] = "2026-02-01T00:00:00Z"
        self.assertEqual(self.put("conversations.json", [older])["unchanged"], 1)
        self.assertEqual(self.library.listing("", "claude", 0)["items"][0]["message_count"], 3)

    def test_memory_candidates_bundle_and_long_message(self):
        self.put("conversations.json", [gpt_fixture(), claude_fixture()])
        candidate = generate_memory(self.library, "all")
        self.assertEqual(candidate["scanned"], 2)
        self.assertEqual(candidate["candidates"], 2)
        marker = "synthetic_test_value"
        self.library.save_memory("中文回答\n" + "password" + "= " + marker)
        content = ("四字续写" * 40_000) + "末尾标记"
        self.library.import_result(ImportResult([Chat("long", "claude", "大段文本", "", [
            Message("m1", "assistant", content),
        ])]))
        bundle = self.folder / "bundle.zip"
        write_bundle(self.library, "all", bundle)
        with zipfile.ZipFile(bundle) as zip_file:
            memory = zip_file.read("memory.md").decode()
            self.assertNotIn(marker, memory)
            self.assertIn("[REDACTED]", memory)
            parts = [zip_file.read(member) for member in zip_file.namelist() if member.startswith("history-")]
            self.assertGreater(len(parts), 1)
            self.assertTrue(all(len(part) <= CHUNK_BYTES for part in parts))
            text = "".join(part.decode("utf-8") for part in parts)
            self.assertEqual(sum(text.count(letter) for letter in "四字续写"), len(content) - 2)
            self.assertIn("末尾标记", text)
            self.assertIn("这是一条备选回答。", text)

    def test_redaction_keeps_nearby_text(self):
        marker = "demo_value_to_redact"
        sample = f"Header\nAuthorization: Bearer {marker}\nSERVICE_API_KEY={marker}\nFooter"
        self.assertEqual(redact(sample), "Header\n[REDACTED]\n[REDACTED]\nFooter")

    def test_windows_documents_and_existing_library(self):
        legacy = self.library
        folder = self.folder / "Documents" / "AI-Chat-Archive"
        with closing(sqlite3.connect(legacy.path)) as old:
            old.execute("INSERT INTO settings VALUES('memory', '旧版记忆')")
            old.commit()
            self.assertTrue(legacy.path.with_name(legacy.path.name + "-wal").is_file())
            prepare_data_directory(folder, legacy.path)
        migrated = Library(folder)
        self.assertEqual(migrated.memory(), "旧版记忆")
        self.assertEqual(legacy.memory(), "旧版记忆")
        guide = folder / USER_GUIDE
        self.assertIn("导入聊天", guide.read_text(encoding="utf-8"))
        migrated.save_memory("新档案中的修改")
        guide.write_text("用户补充", encoding="utf-8")
        prepare_data_directory(folder, legacy.path)
        self.assertEqual(migrated.memory(), "新档案中的修改")
        self.assertEqual(guide.read_text(encoding="utf-8"), "用户补充")
        if os.name == "nt":
            self.assertEqual(default_data_dir(), documents_folder() / "AI-Chat-Archive")

    def test_desktop_serves_requests_after_edge_launcher_exits(self):
        fixtures = []
        for index in range(PAGE_SIZE + 1):
            fixture = gpt_fixture()
            fixture.update(id=f"archive-test-{index}", title=f"对话 {index}")
            fixtures.append(fixture)
        self.put("conversations.json", fixtures)

        try:
            server = ArchiveServer(0, self.library, desktop=True)
        except PermissionError:
            self.skipTest("Tests require a loopback socket.")
        self.addCleanup(server.server_close)
        opener = build_opener(ProxyHandler({}))

        def call(path, data=None):
            request = Request(server.origin + path, data=data, headers={"X-Archive-Token": server.token})
            with opener.open(request, timeout=5) as response:
                return json.load(response)

        edge = Mock()
        edge.poll.return_value = None
        exit_codes = []
        with (
            patch.object(archive_server, "os", SimpleNamespace(name="nt")),
            patch.object(archive_server.sys, "argv", ["run.py", "--desktop", "--data-dir", str(self.folder)]),
            patch.object(archive_server, "ArchiveServer", return_value=server),
            patch.object(archive_server, "edge_path", return_value=Path("msedge.exe")),
            patch.object(archive_server.windows, "prepare_data_directory"),
            patch.object(archive_server.subprocess, "Popen", return_value=edge),
            patch.object(archive_server, "print", create=True),
        ):
            worker = threading.Thread(target=lambda: exit_codes.append(archive_server.main()), daemon=True)
            worker.start()
            try:
                first = call("/api/list")
                self.assertEqual(first["next"], PAGE_SIZE)
                edge.poll.return_value = 0
                worker.join(timeout=1.5)
                self.assertTrue(worker.is_alive(), "The desktop service shut down with its Edge launcher.")

                older = call(f"/api/list?offset={first['next']}")
                self.assertEqual(len(older["items"]), 1)
                self.assertIsNone(older["next"])
                for item in (first["items"][0], older["items"][0]):
                    chat = call("/api/chat/" + item["id"])
                    self.assertEqual(chat["title"], item["title"])
                    self.assertTrue(chat["messages"])
            finally:
                if worker.is_alive():
                    closed = call("/api/exit", data=b"")
                    self.assertTrue(closed["closed"])
                worker.join(timeout=5)
        self.assertEqual(exit_codes, [0])

    def test_http_roundtrip(self):
        try:
            server = ArchiveServer(0, self.library, save_exports=True)
        except PermissionError:
            self.skipTest("loopback sockets unavailable")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 4)
        self.addCleanup(server.shutdown)

        def call(path, data=None, **headers):
            req = Request(server.origin + path, data=data,
                          headers={"X-Archive-Token": server.token, **headers})
            with urlopen(req, timeout=5) as response:
                return response.read()

        with self.assertRaises(HTTPError) as denied:
            call("/api/list", **{"X-Archive-Token": ""})
        self.assertEqual(denied.exception.code, 403)
        self.assertIn(b'id="conversation-list"', call("/"))
        payload = json.dumps([gpt_fixture()]).encode()
        imported = call("/api/import", payload, **{"X-Archive-Filename": "conversations.json"})
        self.assertEqual(json.loads(imported)["added"], 1)
        loose = json.dumps({"messages": [{"role": "user", "text": "From a loose backup"}]}).encode()
        imported = call("/api/import", loose, **{"X-Archive-Filename": "untitled"})
        self.assertEqual(json.loads(imported)["added"], 1)
        self.assertEqual(json.loads(call("/api/list?source=other"))["total"], 1)
        listing = json.loads(call("/api/list?source=chatgpt"))
        self.assertEqual(listing["total"], 1)
        self.assertEqual(json.loads(call("/api/chat/" + listing["items"][0]["id"]))["title"], "整理工作手册")
        call("/api/memory", b'{"text":"test memory"}')
        self.assertEqual(json.loads(call("/api/memory"))["text"], "test memory")
        with zipfile.ZipFile(BytesIO(call("/api/bundle"))) as bundle:
            self.assertIn("history-0001.md", bundle.namelist())

        folder = self.library.path.parent.resolve() / "Exports"
        self.assertFalse(folder.exists())
        saved_bundle = Path(json.loads(call("/api/bundle", b""))["path"])
        self.assertEqual(saved_bundle.parent, folder)
        with zipfile.ZipFile(saved_bundle) as bundle:
            self.assertIn("test memory", bundle.read("memory.md").decode("utf-8"))
        chat_path = "/api/chat/" + listing["items"][0]["id"] + "/download"
        saved_chat = Path(json.loads(call(chat_path, b""))["path"])
        self.assertEqual(saved_chat.parent, folder)
        self.assertEqual(saved_chat.read_bytes(), call(chat_path))
        self.assertEqual(sorted(item.suffix for item in folder.iterdir()), [".md", ".zip"])


if __name__ == "__main__":
    unittest.main()
