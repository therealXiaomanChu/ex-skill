from email.message import EmailMessage
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sqlite3
import sys
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import qq_parser as qq
import wechat_parser as wx


class ImportBoundaries(TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder = Path(td.name)

    def test_wechat_multi_talker_csv(self):
        p = self.folder / 'demo.csv'
        p.write_text('StrTalker,IsSender,Type,StrContent\n张三,0,1,你好\n李四,0,1,其他联系人\n', encoding='utf-8')
        result = wx.parse_wechatmsg_csv(str(p), '张三')
        self.assertEqual(result['sample_messages'], ['你好'])

    def test_wechat_ambiguous_sqlite_name(self):
        p = self.folder / 'demo.db'
        conn = sqlite3.connect(p)
        with conn:
            conn.execute('CREATE TABLE MSG (StrTalker TEXT, IsSender INTEGER, Type INTEGER, StrContent TEXT)')
            conn.execute("INSERT INTO MSG VALUES ('李四', 0, 1, '其他联系人')")
        conn.close()
        result = wx.parse_pywxdump(str(p), '张三')
        self.assertEqual(result['sample_messages'], [])

    def test_qq_multipart_attachments_are_not_messages(self):
        p = self.folder / 'demo.mht'
        m = EmailMessage()
        m.set_content('<div>2024-01-15 20:30:45 张三(123456)</div><div>你好</div>', subtype='html')
        m.add_attachment('<div>2024-01-15 20:31:00 张三(123456)</div><div>附件</div>', subtype='html', filename='report.html')
        p.write_bytes(m.as_bytes())
        result = qq.parse_qq_mht(str(p), '张三')
        self.assertEqual(result['sample_messages'], ['你好'])

    def test_qq_nonmatching_target_does_not_export_others(self):
        p = self.folder / 'demo.mht'
        out = self.folder / 'out.md'
        p.write_text('<div>2024-01-15 20:30:45 李四(123456)</div><div>其他联系人</div>', encoding='utf-8')
        subprocess.run(
            [sys.executable, qq.__file__, '--file', str(p), '--target', '张三', '--output', str(out)],
            capture_output=True, check=True,
        )
        report = out.read_text(encoding='utf-8')
        self.assertIn('ta的消息数：0', report)
        self.assertNotIn('其他联系人', report)

    def test_qq_bomless_utf16(self):
        for code in ('utf-16le', 'utf-16be'):
            p = self.folder / 'demo.txt'
            p.write_bytes('2024-01-15 20:30:45 张三(123456)\n你好'.encode(code))
            self.assertEqual(qq.parse_qq_txt(str(p), '张三')['sample_messages'], ['你好'])

    def test_wechat_multiple_wxids_without_contacts(self):
        p = self.folder / 'mixed.csv'
        p.write_text('StrTalker,IsSender,StrContent\nwxid_1,0,甲\nwxid_2,0,乙\n', encoding='utf-8')
        self.assertEqual(wx.parse_wechatmsg_csv(str(p), '张三')['target_messages'], 0)
        self.assertEqual(wx.parse_wechatmsg_csv(str(p), 'wxid_1')['sample_messages'], ['甲'])

    def test_wechat_self_sent_not_counted_as_target(self):
        p = self.folder / 'mixed.csv'
        p.write_text('NickName,IsSender,StrContent\n张三,1,我发送的\n李四,0,其他人\n张三,0,收到的\n', encoding='utf-8')
        self.assertEqual(wx.parse_wechatmsg_csv(str(p), '张三')['sample_messages'], ['收到的'])

    def test_wechat_unnamed_group_member(self):
        p = self.folder / 'anonymous.html'
        p.write_text(
            '<script>const msgs = [{"is_send":0,"is_chatroom":1,"text":"其他消息"},'
            '{"is_send":0,"displayname":"张三","text":"你好"}]</script>',
            encoding='utf-8',
        )
        self.assertEqual(wx.parse_wechatmsg_html(str(p), '张三')['sample_messages'], ['你好'])

    def test_whole_nickname(self):
        p = self.folder / 'chat.txt'
        p.write_text('2024-01-15 20:30:45 张三丰\n其他联系人\n2024-01-15 20:31:45 张三\n你好\n', encoding='utf-8')
        for parse in (qq.parse_qq_txt, wx.parse_wechatmsg_txt):
            self.assertEqual(parse(str(p), '张三')['sample_messages'], ['你好'])
            self.assertEqual(parse(str(p), '')['target_messages'], 0)

    def test_cli_never_overwrites_input(self):
        p = self.folder / 'chat.txt'
        original = '2024-01-15 20:30:45 张三\n你好'
        p.write_text(original, encoding='utf-8')
        for parser in (qq, wx):
            proc = subprocess.run(
                [sys.executable, parser.__file__, '--file', str(p), '--target', '张三', '--output', str(p)],
                capture_output=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(p.read_text(encoding='utf-8'), original)

    def test_qq_attachment_only_never_becomes_body(self):
        p = self.folder / 'attachment.mht'
        m = EmailMessage()
        m.add_attachment('<div>2024-01-15 20:31:00 张三(123456)</div><div>附件</div>',
                         subtype='html', filename='att.html')
        p.write_bytes(m.as_bytes())
        result = qq.parse_qq_mht(str(p), '张三')
        self.assertEqual(result['target_messages'], 0)
        self.assertEqual(result['raw_text'], '')

    def test_wechat_no_persona_inference_without_a_match(self):
        p = self.folder / 'data.csv'
        p.write_text('StrTalker,IsSender,StrContent\n李四,0,其他消息\n', encoding='utf-8')
        report = self.folder / 'out.md'
        subprocess.run([sys.executable, wx.__file__, '--file', str(p),
                        '--target', '张三', '--output', str(report)], check=True, capture_output=True)
        text = report.read_text(encoding='utf-8')
        self.assertIn('无可归属的目标消息', text)
        self.assertNotIn('短句连发型', text)
        self.assertNotIn('其他消息', text)
