import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from chat_archive.importer import read_archive
from chat_archive.library import Library


def team_chat():
    def node(role, text, parent):
        return {
            "parent": parent,
            "message": {"author": {"role": role}, "content": {"parts": [text]}},
        }

    return {
        "conversation_id": "sample-thread",
        "title": "Original title",
        "mapping": {"q": node("user", "Question", None), "a": node("assistant", "Answer", "q")},
        "current_node": "a",
    }


class LooseImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def parse_zip(self, entries):
        path = self.folder / "mixed.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, json.dumps(data) if isinstance(data, dict) else data)
        return read_archive(path, path.name)

    def test_mixed_files_recognized_by_structure(self):
        result = self.parse_zip({
            "old/not-a-standard-name.backup": team_chat(),
            "notes": {"messages": [{"role": "user", "content": "First"},
                                   {"role": "assistant", "content": "Second"}]},
            "image.png": b"\x89PNG\r\n\x1a\n\xff\x00",
            "settings.json": {"title": "Not a chat", "text": "Unrelated"},
            "report.md": "# Notes\n\nSome **ordinary prose**.",
        })
        self.assertCountEqual([[m.text for m in chat.messages] for chat in result.chats],
                              [["Question", "Answer"], ["First", "Second"]])

    def test_team_json_preferred_but_broken_copy_falls_back_to_markdown(self):
        result = self.parse_zip({
            "first/thread.md": "# User\n\nQuestion\n\n# Assistant\n\nAnswer",
            "first/thread.json": team_chat(),
            "second/thread.json": "{",
            "second/thread.md": "# User\n\nOther question\n\n# Assistant\n\nOther answer",
        })
        chats = {chat.messages[0].text: chat for chat in result.chats}
        self.assertEqual(len(result.chats), 2)
        self.assertEqual(chats["Question"].title, "Original title")
        self.assertEqual(chats["Question"].messages[1].parent, chats["Question"].messages[0].id)
        self.assertEqual(chats["Other question"].messages[-1].text, "Other answer")

    def test_studio_skips_thoughts_and_keeps_undated_turn_order_on_reimport(self):
        result = self.parse_zip({
            "Google AI Studio/无后缀": {"chunkedPrompt": {"chunks": [
                {"role": "user", "text": "First"},
                {"role": "model", "text": "Hidden", "isThought": True},
                {"role": "model", "text": "Second"},
                {"role": "user", "text": "Third"},
                {"role": "model", "text": "Fourth"},
            ]}},
        })
        chat, = result.chats
        self.assertEqual(chat.source, "gemini")
        self.assertEqual([m.role for m in chat.messages], ["user", "assistant"] * 2)
        expected = ["First", "Second", "Third", "Fourth"]
        self.assertEqual([m.text for m in chat.messages], expected)
        library = Library(self.folder)
        self.assertEqual(library.import_result(result)["added"], 1)
        self.assertEqual(library.import_result(result)["unchanged"], 1)
        self.assertEqual([m["text"] for m in library.chat(chat.id)["messages"]], expected)

    def test_gemini_contents_with_multiple_parts(self):
        result = self.parse_zip({"some/export.json": {"contents": [
            {"role": "user", "parts": [{"text": "One"}, {"text": "Two"}]},
            {"role": "model", "parts": [{"text": "Three"}]},
        ]}})
        chat, = result.chats
        self.assertEqual(chat.source, "gemini")
        first, second = chat.messages
        self.assertEqual(first.text.split(), ["One", "Two"])
        self.assertEqual((second.role, second.text), ("assistant", "Three"))

    def test_exported_html_uses_message_bodies_and_timestamps(self):
        result = self.parse_zip({"2025/arbitrary.html": """
            <div class="conversation">
              <h1>Example</h1>
              <div class="conversation-item user">
                <div class="author">User</div>
                <div class="conversation-content"><p>Hello</p></div>
                <time datetime="2025-11-02T10:00:00Z">10:00</time>
              </div>
              <div class="conversation-item assistant">
                <div class="author">ChatGPT</div>
                <div class="conversation-content"><p>Welcome</p></div>
                <time datetime="2025-11-02T10:01:00Z">10:01</time>
              </div>
            </div>"""})
        chat, = result.chats
        self.assertEqual([(m.role, m.text) for m in chat.messages],
                         [("user", "Hello"), ("assistant", "Welcome")])
        self.assertTrue(chat.messages[1].date.startswith("2025-11-02T10:01:00"))

    def test_markdown_role_heading_inside_code_is_literal(self):
        path = self.folder / "notes.md"
        path.write_text("# User\nWhat is this?\n# Assistant\n```md\n# User\nExample\n```",
                        encoding="utf-8")
        chat, = read_archive(path, path.name).chats
        self.assertEqual([m.role for m in chat.messages], ["user", "assistant"])
        self.assertIn("# User\nExample", chat.messages[-1].text)

    def test_gpt_icons_orphan_turn_and_distinct_dates(self):
        def document(day):
            return f"""
                <div class="conversation"><h1>Same title</h1>
                  <div class="conversation-item">
                    <div class="author user"><img src="avatar.png"></div>
                    <div class="conversation-content">Hello</div>
                  </div>
                </div>
                <time datetime="2025-11-{day}T10:00:00Z"></time>
                <div class="conversation-item">
                  <div class="author gpt-4o"><svg></svg></div>
                  <div class="conversation-content"><img src="photo.png"></div>
                  <time datetime="2025-11-{day}T10:01:00Z"></time>
                </div>"""

        result = self.parse_zip({"a.html": document("05"), "b.html": document("06")})
        self.assertEqual(len({chat.id for chat in result.chats}), 2)
        for chat in result.chats:
            first, second = chat.messages
            self.assertFalse(first.files)
            self.assertTrue(first.date)
            self.assertEqual(second.role, "assistant")
            self.assertTrue(second.files)

    def test_nested_lists_json_lines_and_utf16_text(self):
        data = [
            {"role": "user", "content": "Start"},
            {"role": "assistant", "content": [{"type": "text", "text": "Finish"}]},
        ]
        result = self.parse_zip({
            "a": {"data": {"conversations": [team_chat()]}},
            "b.log": "\n".join(map(json.dumps, data)),
            "c.bin": "用户：你好\n助手：欢迎".encode("utf-16"),
            "log.txt": "User: Process started",
            "notes.md": "```\nUser: A\nAssistant: B\n```",
        })
        self.assertCountEqual([[m.text for m in c.messages] for c in result.chats],
                              [["Question", "Answer"], ["Start", "Finish"], ["你好", "欢迎"]])

    def test_automatic_and_explicit_source(self):
        path = self.folder / "no-extension"
        path.write_text('{"messages":[{"role":"human","text":"Hello"}]}', encoding="utf-8-sig")
        self.assertEqual(read_archive(path, path.name).chats[0].source, "other")
        self.assertEqual(read_archive(path, path.name, "claude").chats[0].source, "claude")
        path.write_text(json.dumps(team_chat()), encoding="utf-8")
        self.assertFalse(read_archive(path, path.name, "gemini").chats)

    def test_same_stem_unrelated_json_does_not_hide_markdown(self):
        chat, = self.parse_zip({
            "a.json": {"settings": {"roles": ["user", "assistant"]}},
            "a.md": "**User:** First\n**Assistant:** Second",
        }).chats
        self.assertEqual([m.text for m in chat.messages], ["First", "Second"])

    def test_studio_attachments_and_thought_parts(self):
        chat, = self.parse_zip({"loose": {"chunkedPrompt": {"chunks": [
            {"role": "user", "driveImage": {"id": "file"}},
            {"role": "user", "text": "Describe"},
            {"role": "model", "parts": [{"text": "internal", "thought": True}, {"text": "Blue"}]},
        ]}}}).chats
        self.assertTrue(chat.messages[0].files)
        self.assertEqual([m.text for m in chat.messages[1:]], ["Describe", "Blue"])

    def test_duplicate_files_and_overlapping_snapshots(self):
        earlier = {"id": "thread", "messages": [{"role": "user", "text": "Hello"}]}
        later = {"id": "thread", "messages": [*earlier["messages"], {"role": "assistant", "text": "Hi"}]}
        result = self.parse_zip({"part1": earlier, "copy": earlier, "part2": later})
        self.assertEqual(len(result.chats), 2)
        library = Library(self.folder)
        counts = library.import_result(result)
        self.assertEqual((counts["added"], counts["updated"]), (1, 1))
        stored = library.chat(result.chats[0].id)
        self.assertEqual([m["text"] for m in stored["messages"]], ["Hello", "Hi"])

    def test_binary_probe_does_not_consume_full_budget(self):
        with patch("chat_archive.importer.MAX_SELECTED", 50_000):
            result = self.parse_zip({
                "binary": b"\x00" * 45_000,
                "chat": {"messages": [{"role": "assistant", "text": "Y" * 8_000}]},
                "too-large": b" " * 75_000,
            })
        self.assertEqual(len(result.chats), 1)
        self.assertEqual(result.skipped, 1)
        self.assertTrue(result.warnings)

    def test_legacy_embedded_copy_and_unrelated_html(self):
        data = json.dumps([team_chat()])
        result = self.parse_zip({
            "conversations.json": data,
            "chat.html": "<script>const jsonData = " + data + ";</script>",
            "loose/chat.html": '<div data-message-author-role="user">Different</div>',
        })
        self.assertCountEqual([chat.messages[0].text for chat in result.chats], ["Question", "Different"])
