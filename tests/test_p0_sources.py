"""Synthetic sources only. The tests never contact a model or read user files."""

import json
import sqlite3
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

from ex_skill.errors import ExSkillError
from ex_skill.sources import MAX_CHARS, MAX_FILE_BYTES, read_source


class SourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def source(self, name, text, encoding="utf-8"):
        path = self.folder / name
        path.write_bytes(text.encode(encoding))
        return path

    def test_notes_keep_chinese_and_line_breaks(self):
        for encoding in ("utf-8-sig", "utf-16", "gb18030"):
            with self.subTest(encoding=encoding):
                body = "周五去了书店\n午饭吃了面。"
                path = self.source("中文 资料.md", body, encoding)
                self.assertEqual(read_source(path, "notes"), body)

    def test_bounded_input_never_silently_truncated(self):
        path = self.source("test.txt", "字" * MAX_CHARS)
        self.assertEqual(len(read_source(path, "notes")), MAX_CHARS)
        for prefix, kind in (("", "notes"), ("2024-01-01 01:02:03 张三\n", "wechat")):
            path = self.source("test.txt", prefix + "字" * (MAX_CHARS + 1))
            with self.assertRaisesRegex(ExSkillError, "节选"):
                read_source(path, kind, "张三")
        with path.open("wb") as f:
            f.truncate(MAX_FILE_BYTES + 1)
        with self.assertRaisesRegex(ExSkillError, "8 MiB"):
            read_source(path, "notes")

    def test_unreadable_or_invalid_input(self):
        for path in (self.folder, self.folder / "missing.txt",
                     self.source("empty.txt", " \n"), self.source("nul.txt", "\x00")):
            with self.subTest(path=path), self.assertRaises(ExSkillError):
                read_source(path, "notes")
        with self.assertRaises(ExSkillError):
            read_source(self.folder, "unsupported")

    def test_symlink_rejected(self):
        source = self.source("original.txt", "保留")
        link = self.folder / "alias.txt"
        try:
            link.symlink_to(source)
        except (NotImplementedError, OSError):
            self.skipTest("No symlink support")
        with self.assertRaises(ExSkillError):
            read_source(link, "notes")

    def test_only_selected_sender_in_text_exports(self):
        for kind, suffix, encoding in (("wechat", "", "utf-8"), ("qq", "(123456)", "gb18030")):
            with self.subTest(kind=kind):
                path = self.source("测试对话.txt", (
                    f"2024-01-01 01:02:03 张三丰{suffix}\n甲\n"
                    f"2024-01-01 01:02:05 张三{suffix}\n乙\n"
                    f"2024-01-01 01:02:07 张三{suffix}\n丙\n"
                    f"2024-01-01 01:02:09 我{suffix}\n丁\n"), encoding)
                self.assertEqual(read_source(path, kind, " 张三 "), "乙\n丙")
                for target in ("", "我", "张", "李四"):
                    with self.assertRaises(ExSkillError):
                        read_source(path, kind, target)

    def test_unattributed_wechat_text_not_sent(self):
        path = self.source("chat.txt", "张三：你好\n李四：不能发送\n")
        with self.assertRaises(ExSkillError):
            read_source(path, "wechat", "张三")

    def test_wechat_bom_and_invalid_sender_bytes(self):
        path = self.source("chat.txt", "2024-01-01 01:02:03 A\n消息", "utf-8-sig")
        self.assertEqual(read_source(path, "wechat", "A"), "消息")
        path.write_bytes(b"2024-01-01 01:02:03 A\xff\nother sender")
        with self.assertRaisesRegex(ExSkillError, "UTF-8"):
            read_source(path, "wechat", "A")

    def test_direction_only_wechat_records_not_assigned_to_arbitrary_name(self):
        csv = self.source("chat.csv", "IsSender,StrContent\n0,未知联系人\n")
        db = self.folder / "chat.db"
        conn = sqlite3.connect(db)
        try:
            with conn:
                conn.execute("CREATE TABLE MSG (IsSender INTEGER, StrContent TEXT)")
                conn.execute("INSERT INTO MSG VALUES (0, '未知联系人')")
        finally:
            conn.close()
        for path in (csv, db):
            with self.subTest(path=path), self.assertRaisesRegex(ExSkillError, "方向"):
                read_source(path, "wechat", "任意联系人")

    def test_wechat_csv_filters_self_sent_and_others(self):
        path = self.source("a.csv", "NickName,IsSender,StrContent\n张三,1,自己\n张三,0,目标\n李四,0,他人\n")
        self.assertEqual(read_source(path, "wechat", "张三"), "目标")

    def test_wechat_json_excludes_nontext_and_outgoing_messages(self):
        records = [{"sender": "张三", "content": "我发送的", "is_send": 1},
                   {"from": "张三", "message": "目标"},
                   {"sender": "张三", "content": {"url": "附件地址"}},
                   {"sender": "张三", "type": 3, "content": "图片"},
                   {"sender": "李四", "text": "他人"}]
        for version in (records, {"messages": records}, {"data": records}):
            path = self.source("a.json", json.dumps(version))
            self.assertEqual(read_source(path, "wechat", "张三"), "目标")

    def test_html_sample_omits_unmatched_records_and_scripts(self):
        page = ('<script>const msgs = [{"displayname":"小林","text":"这条可以"},'
                '{"displayname":"小林子","text":"不可以"}];</script>')
        self.assertEqual(read_source(self.source("chat.html", page), "wechat", "小林"), "这条可以")

    def test_chat_sampling_does_not_fall_back_to_full_messages(self):
        lines = ["NickName,StrContent"] + [f"小林,行{i}" for i in range(51)]
        path = self.source("一月.csv", "\n".join(lines))
        self.assertEqual(read_source(path, "wechat", "小林").splitlines(),
                         [f"行{i}" for i in range(50)])

    def test_malformed_json_does_not_echo_private_data(self):
        path = self.source("private.json", '["secret"}')
        with self.assertRaises(ExSkillError) as caught:
            read_source(path, "wechat", "张三")
        for forbidden in ("secret", "private.json", str(self.folder)):
            self.assertNotIn(forbidden, str(caught.exception))

    def test_qq_mht_omits_raw_body_others_and_attachments(self):
        message = EmailMessage()
        header = "<div>2024-01-01 12:00:00 张三(123456)</div>"
        message.set_content(header + "<div>选中</div>"
                            "<div>2024-01-01 12:01:00 李四(654321)</div><div>他人</div>",
                            subtype="html")
        message.add_attachment(header + "<div>附件</div>", subtype="html", filename="extra.html")
        path = self.folder / "聊天.mht"
        path.write_bytes(message.as_bytes())
        self.assertEqual(read_source(path, "qq", "张三"), "选中")
