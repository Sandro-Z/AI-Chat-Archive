import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from chat_archive.importer import read_archive
from chat_archive.library import Library
from chat_archive.migration import write_bundle


def deepseek_session():
    return {
        "id": "deepseek-chat", "title": "整理读书笔记", "current_message_id": 2,
        "inserted_at": "2026-03-01T13:00:00+08:00", "updated_at": "2026-03-02T13:00:00+08:00",
        "messages": [
            {"id": 1, "parent_id": None, "role": "USER", "inserted_at": "2026-03-01T05:00:00Z",
             "fragments": [{"type": "REQUEST", "content": "请整理我的读书笔记。"},
                           {"type": "FILE", "files": [{"id": "attachment", "file_name": "笔记.pdf"}]}]},
            {"id": 10, "parent_id": 1, "role": "ASSISTANT",
             "fragments": [{"type": "RESPONSE", "content": "另一个读书提纲。"}]},
            {"id": 2, "parent_id": 1, "role": "ASSISTANT",
             "fragments": [{"type": "THINK", "content": "思考片段"},
                           {"type": "RESPONSE", "content": "**读书笔记提纲**"}]},
        ],
    }


def deepseek_legacy():
    session = deepseek_session()
    mapping = {"root": {"parent": None, "children": ["1"], "message": None}}
    for message in session.pop("messages"):
        key = str(message.pop("id"))
        parent = message.pop("parent_id")
        message.pop("role")
        mapping[key] = {"id": key, "parent": str(parent) if parent is not None else "root",
                        "message": message}
    session.pop("current_message_id")
    session["updated_at"] = "2026-03-01T05:00:00Z"
    return [dict(session, mapping=mapping)]


def grok_export():
    time = {"$date": {"$numberLong": "1772341200123"}}
    return {
        "conversations": [{
            "conversation": {"id": "grok-chat", "title": "制作旅行清单",
                             "leaf_response_id": "selected", "modify_time": "2026-03-02T05:00:00Z"},
            "responses": [{"response": response} for response in [
                {"_id": "selected", "parent_response_id": "hidden", "sender": "ASSISTANT",
                 "message": "## 旅行清单", "create_time": time, "thinking_trace": "思考片段"},
                {"_id": "question", "sender": "human", "message": "我希望轻装旅行。",
                 "create_time": time, "file_attachments": ["document-asset"]},
                {"_id": "hidden", "parent_response_id": "question", "sender": "assistant", "message": ""},
                {"_id": "alternate", "parent_response_id": "question", "sender": "grok-4",
                 "message": "", "generated_image_urls": ["https://example.invalid/assets/清单.png"],
                 "create_time": {"$date": "2026-03-01T06:00:00Z"}},
            ]],
        }],
        "projects": [{"title": "项目资料"}],
    }


class OfficialExportTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.library = Library(self.folder / "library")

    def parse_json(self, name, data, source="auto"):
        path = self.folder / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return read_archive(path, path.name, source)

    def test_deepseek_legacy_detection_and_cross_version_deduplication(self):
        old = self.parse_json("conversations.json", deepseek_legacy())
        chat, = old.chats
        self.assertEqual(chat.source, "deepseek")
        self.assertEqual([m.id for m in chat.messages], ["1", "10", "2"])
        self.assertEqual([m.alternate for m in chat.messages], [False, False, True])
        self.assertEqual(self.library.import_result(old)["added"], 1)

        current = self.parse_json("deepseek-chat.json", deepseek_session(), "deepseek")
        updated, = current.chats
        self.assertEqual(updated.id, chat.id)
        self.assertEqual(updated.date, "2026-03-02T05:00:00.000000Z")
        self.assertEqual([m.id for m in updated.messages], ["1", "2", "10"])
        self.assertEqual(updated.messages[0].files, ("笔记.pdf",))
        self.assertEqual(updated.messages[1].text, "**读书笔记提纲**")
        self.assertEqual(updated.messages[2].parent, "1")
        self.assertEqual(self.library.import_result(current)["updated"], 1)
        self.assertEqual(self.library.import_result(old)["unchanged"], 1)
        self.assertEqual(self.library.listing("笔记.pdf", "deepseek", 0)["total"], 1)

    def test_zip_reads_only_selected_chat_entries(self):
        path = self.folder / "official-exports.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("deepseek/manifest.json", '{"export_format_version":3}')
            archive.writestr("deepseek/chat_sessions/deepseek-chat.json", json.dumps(deepseek_session()))
            archive.writestr("deepseek/chat_sessions/damaged.json", "{")
            archive.writestr("deepseek/chat_sessions/deepseek-chat_files/image.json", "ignored")
            archive.writestr("deepseek/chat_session_index.json", "ignored")
            archive.writestr("deepseek/user.json", "ignored")
            archive.writestr("grok/ttl/30d/export_data/demo/prod-grok-backend.json", json.dumps(grok_export()))
            archive.writestr("grok/ttl/30d/export_data/demo/prod-mc-auth-mgmt-api.json", "ignored")
        result = read_archive(path, path.name)
        self.assertEqual([chat.source for chat in result.chats], ["deepseek", "grok"])
        self.assertEqual((result.files, result.skipped), (2, 1))
        self.assertEqual([chat.source for chat in read_archive(path, path.name, "grok").chats], ["grok"])

    def test_grok_dates_roles_branches_and_migration(self):
        parsed = self.parse_json("prod-grok-backend.json", grok_export())
        chat, = parsed.chats
        self.assertEqual(chat.date, "2026-03-02T05:00:00.000000Z")
        question, answer, alternate = chat.messages
        self.assertEqual((question.role, question.date, question.files),
                         ("user", "2026-03-01T05:00:00.123000Z", ("document-asset",)))
        self.assertEqual((answer.role, answer.parent, answer.text), ("assistant", "question", "## 旅行清单"))
        self.assertTrue(alternate.alternate)
        self.assertEqual(alternate.files, ("清单.png",))
        self.assertEqual(self.library.import_result(parsed)["added"], 1)
        self.assertEqual(self.library.import_result(parsed)["unchanged"], 1)
        self.assertEqual(self.library.listing("旅行清单", "grok", 0)["total"], 1)

        path = self.folder / "migration.zip"
        write_bundle(self.library, "grok", path)
        with zipfile.ZipFile(path) as bundle:
            history = bundle.read("history-0001.md").decode()
        self.assertIn("来源：Grok", history)
        self.assertIn("## 旅行清单", history)
        self.assertNotIn("思考片段", history)

    def test_grok_without_parent_metadata_keeps_a_linear_chat(self):
        data = grok_export()
        row = data["conversations"][0]
        row["conversation"].pop("leaf_response_id")
        row["responses"] = [row["responses"][1], row["responses"][0]]
        row["responses"][1]["response"].pop("parent_response_id")
        chat, = self.parse_json("renamed.json", data).chats
        self.assertEqual([(m.id, m.parent, m.alternate) for m in chat.messages],
                         [("question", "", False), ("selected", "question", False)])
