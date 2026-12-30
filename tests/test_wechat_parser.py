#!/usr/bin/env python3
"""微信聊天记录解析器的离线单元测试。只用标准库 unittest。"""

import csv
import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import wechat_parser as wp  # noqa: E402


UNIX_TS = 1705321845
UNIX_TS_NEXT = 1705321862
UNIX_MS = UNIX_TS * 1000


def _stamp(ts=UNIX_TS) -> str:
    return datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S')


def _run_cli(path: Path, output: Path, target='张三', fmt=None):
    cmd = [
        sys.executable,
        str(ROOT / 'tools' / 'wechat_parser.py'),
        '--file', str(path),
        '--target', target,
        '--output', str(output),
    ]
    if fmt:
        cmd.extend(['--format', fmt])
    return subprocess.run(cmd, capture_output=True, text=True)


class TimestampTests(unittest.TestCase):
    def test_string_timestamp(self):
        self.assertEqual(wp.normalize_timestamp('2024-01-15 20:30:45'), '2024-01-15 20:30:45')

    def test_unix_seconds_and_milliseconds_match(self):
        self.assertEqual(wp.normalize_timestamp(UNIX_TS), _stamp())
        self.assertEqual(wp.normalize_timestamp(str(UNIX_MS)), _stamp())
        self.assertEqual(wp.normalize_timestamp(UNIX_TS), wp.normalize_timestamp(UNIX_MS))

    def test_slash_and_chinese_dates(self):
        self.assertEqual(wp.normalize_timestamp('2024/01/15 20:30:45'), '2024-01-15 20:30:45')
        self.assertEqual(wp.normalize_timestamp('2024年01月15日 20:30:45'), '2024-01-15 20:30:45')

    def test_small_number_is_not_epoch(self):
        self.assertEqual(wp.normalize_timestamp('1'), '1')


class DispatchTests(unittest.TestCase):
    def test_parsers_registered(self):
        self.assertIs(wp.PARSERS['wechatmsg_txt'], wp.parse_wechatmsg_txt)
        self.assertIs(wp.PARSERS['wechatmsg_csv'], wp.parse_wechatmsg_csv)
        self.assertIs(wp.PARSERS['wechatmsg_html'], wp.parse_wechatmsg_html)
        self.assertIs(wp.PARSERS['pywxdump'], wp.parse_pywxdump)
        self.assertIs(wp.PARSERS['liuhen'], wp.parse_liuhen_json)
        self.assertIs(wp.PARSERS['plaintext'], wp.parse_plaintext)

    def test_detect_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'a.csv').write_text('a,b\n', encoding='utf-8')
            (directory / 'a.html').write_text('<html></html>', encoding='utf-8')
            (directory / 'a.htm').write_text('<html></html>', encoding='utf-8')
            (directory / 'a.db').write_bytes(b'not a database')
            (directory / 'a.sqlite').write_bytes(b'not a database')
            (directory / 'a.json').write_text('[]', encoding='utf-8')
            (directory / 'chat.txt').write_text(
                '2024-01-15 20:30:45 张三\n你好\n', encoding='utf-8'
            )
            (directory / 'plain.txt').write_text('我：在干嘛\nta：刚下班\n', encoding='utf-8')
            self.assertEqual(wp.detect_format(str(directory / 'a.csv')), 'wechatmsg_csv')
            self.assertEqual(wp.detect_format(str(directory / 'a.html')), 'wechatmsg_html')
            self.assertEqual(wp.detect_format(str(directory / 'a.htm')), 'wechatmsg_html')
            self.assertEqual(wp.detect_format(str(directory / 'a.db')), 'pywxdump')
            self.assertEqual(wp.detect_format(str(directory / 'a.sqlite')), 'pywxdump')
            self.assertEqual(wp.detect_format(str(directory / 'a.json')), 'liuhen')
            self.assertEqual(wp.detect_format(str(directory / 'chat.txt')), 'wechatmsg_txt')
            self.assertEqual(wp.detect_format(str(directory / 'plain.txt')), 'plaintext')


class CsvParserTests(unittest.TestCase):
    def test_wechatmsg_headers_bom_and_string_time(self):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow([
            'localId', 'TalkerId', 'Type', 'SubType', 'IsSender', 'CreateTime',
            'Status', 'StrContent', 'StrTime', 'Remark', 'NickName', 'Sender',
        ])
        writer.writerow([
            1, 1, 1, 0, 0, 1, 0, '哈哈好累😊', '2024-01-15 20:30:45',
            '张三', '张三', 'wxid_zhangsan',
        ])
        writer.writerow([
            2, 1, 1, 0, 1, 1, 0, '怎么了？', '2024-01-15 20:31:02',
            '小李', '小李', 'wxid_me',
        ])
        writer.writerow([
            3, 1, 3, 0, 0, 1, 0, '<msg>image</msg>', '2024-01-15 20:32:00',
            '张三', '张三', 'wxid_zhangsan',
        ])
        writer.writerow([
            4, 1, 10000, 0, 0, 1, 0, '你已添加了张三', '2024-01-15 19:00:00',
            '', '', '',
        ])
        writer.writerow([
            5, 1, 49, 57, 0, 1, 0, '<msg><title><![CDATA[晚安呀]]></title></msg>',
            '2024-01-15 21:00:00', '张三', '张三', 'wxid_zhangsan',
        ])
        writer.writerow([
            6, 1, 49, 6, 0, 1, 0, '<appmsg><title>文件</title></appmsg>',
            '2024-01-15 21:05:00', '张三', '张三', 'wxid_zhangsan',
        ])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'chat.csv'
            path.write_bytes(buffer.getvalue().encode('utf-8-sig'))
            result = wp.parse_wechatmsg_csv(str(path), '张三')

        self.assertEqual(result['total_messages'], 3)
        self.assertEqual(result['target_messages'], 2)
        self.assertEqual(result['user_messages'], 1)
        self.assertEqual(result['messages'][0]['sender'], '张三')
        self.assertEqual(result['messages'][0]['timestamp'], '2024-01-15 20:30:45')
        self.assertEqual(result['messages'][1]['sender'], '小李')
        self.assertEqual(result['messages'][2]['content'], '晚安呀')
        self.assertIn('哈哈好累😊', result['sample_messages'])
        self.assertEqual(result['analysis']['top_particles'][0][0], '哈哈')
        self.assertTrue(result['analysis']['top_emojis'])

    def test_unix_createtime_without_strtime(self):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['Type', 'IsSender', 'CreateTime', 'StrContent', 'StrTime', 'NickName', 'Sender'])
        writer.writerow([1, 0, UNIX_TS, '今天好累啊', '', '张三', 'wxid_zhangsan'])
        writer.writerow([1, 1, UNIX_MS, '怎么了？', '', '小李', 'wxid_me'])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'unix.csv'
            path.write_text(buffer.getvalue(), encoding='utf-8')
            result = wp.parse_wechatmsg_csv(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['messages'][0]['timestamp'], _stamp(UNIX_TS))
        self.assertEqual(result['messages'][1]['timestamp'], _stamp(UNIX_TS))

    def test_string_time_wins_over_createtime(self):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['IsSender', 'CreateTime', 'StrContent', 'StrTime', 'NickName'])
        writer.writerow([0, UNIX_TS, '今天好累啊', '2024-06-01 08:00:00', '张三'])
        writer.writerow([1, UNIX_TS_NEXT, '在的', '2024-06-01 08:01:00', '小李'])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'both.csv'
            path.write_text(buffer.getvalue(), encoding='utf-8')
            result = wp.parse_wechatmsg_csv(str(path), '张三')
        self.assertEqual(result['messages'][0]['timestamp'], '2024-06-01 08:00:00')
        self.assertNotEqual(result['messages'][0]['timestamp'], _stamp(UNIX_TS))

    def test_chinese_headers_gb18030_skip_non_text(self):
        text = (
            '发送者,时间,消息内容,类型\n'
            '张三,2024-01-15 20:30:45,今天好累啊,文本\n'
            '我,2024-01-15 20:31:02,怎么了？,文字\n'
            '张三,2024-01-15 20:32:00,不该出现,图片\n'
            '张三,2024年01月15日 21:00:00,晚安呀,文本\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cn.csv'
            path.write_bytes(text.encode('gb18030'))
            result = wp.parse_wechatmsg_csv(str(path), '张三')
        self.assertEqual(result['total_messages'], 3)
        self.assertEqual(result['target_messages'], 2)
        self.assertEqual(result['messages'][0]['sender'], '张三')
        self.assertEqual(result['messages'][0]['timestamp'], '2024-01-15 20:30:45')
        self.assertEqual(result['messages'][2]['timestamp'], '2024-01-15 21:00:00')
        self.assertNotIn('不该出现', result['sample_messages'])

    def test_issender_only_attributes_received_to_target(self):
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['IsSender', 'CreateTime', 'StrContent', 'Type'])
        writer.writerow([0, UNIX_TS, '今天好累啊', 1])
        writer.writerow([1, UNIX_TS_NEXT, '怎么了？', 1])
        writer.writerow([0, UNIX_TS_NEXT, '图片', 3])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'flag.csv'
            path.write_text(buffer.getvalue(), encoding='utf-8')
            result = wp.parse_wechatmsg_csv(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['messages'][0]['sender'], '张三')
        self.assertEqual(result['messages'][1]['sender'], '我')

    def test_constant_nickname_uses_issender(self):
        """每一行都写着联系人昵称时，用 IsSender 区分自己和对方。"""
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(['NickName', 'IsSender', 'StrTime', 'StrContent', 'Type'])
        writer.writerow(['张三', 0, '2024-01-15 20:30:45', '今天好累啊', 1])
        writer.writerow(['张三', 1, '2024-01-15 20:31:02', '怎么了？', 1])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'const.csv'
            path.write_text(buffer.getvalue(), encoding='utf-8')
            result = wp.parse_wechatmsg_csv(str(path), '张三')
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['messages'][1]['sender'], '我')

    def test_unknown_header_warns_and_falls_back_to_txt(self):
        text = '2024-01-15 20:30:45 张三\n今天好累啊\n\n2024-01-15 20:31:02 我\n怎么了？\n'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'odd.csv'
            path.write_text(text, encoding='utf-8')
            stderr = io.StringIO()
            old = sys.stderr
            sys.stderr = stderr
            try:
                result = wp.parse_wechatmsg_csv(str(path), '张三')
            finally:
                sys.stderr = old
        self.assertIn('警告', stderr.getvalue())
        self.assertIn('total_messages', result)
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertNotEqual(result.get('format'), 'plaintext')

    def test_unknown_columns_do_not_return_plaintext_na(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bad.csv'
            path.write_text('foo,bar\n1,2\n', encoding='utf-8')
            stderr = io.StringIO()
            old = sys.stderr
            sys.stderr = stderr
            try:
                result = wp.parse_wechatmsg_csv(str(path), '张三')
            finally:
                sys.stderr = old
        self.assertIn('警告', stderr.getvalue())
        self.assertEqual(result['total_messages'], 0)
        self.assertIn('total_messages', result)


class HtmlParserTests(unittest.TestCase):
    def test_wechatmsg_js_objects(self):
        html = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>张三</title></head><body><script>
var chatMessages = [
{ type:1, text: '今天好累啊哈哈',is_send:0,avatar_path:'',timestamp:%(ts)s,is_chatroom:0,displayname:'张三'},
{ type:1, text: '怎么了？',is_send:1,avatar_path:'avatar/me.png',timestamp:%(ts2)s,is_chatroom:0,displayname:'小李'},
{ type:1, text: '他说\\'晚安\\'呀',is_send:0,avatar_path:'',timestamp:%(ts2)s,is_chatroom:0,displayname:'张三'},
{ type:3, text: 'image/1.jpg',is_send:0,avatar_path:'',timestamp:%(ts2)s,is_chatroom:0,displayname:'张三'},
{ type:10000, text: '你已添加了张三',is_send:0,avatar_path:'',timestamp:%(ts)s,is_chatroom:0,displayname:''},
];
</script></body></html>
""" % {'ts': UNIX_TS, 'ts2': UNIX_TS_NEXT}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'chat.html'
            path.write_text(html, encoding='utf-8')
            result = wp.parse_wechatmsg_html(str(path), '张三')
        self.assertEqual(result['total_messages'], 3)
        self.assertEqual(result['target_messages'], 2)
        self.assertEqual(result['messages'][0]['sender'], '张三')
        self.assertEqual(result['messages'][0]['timestamp'], _stamp(UNIX_TS))
        self.assertEqual(result['messages'][1]['sender'], '小李')
        self.assertEqual(result['messages'][2]['content'], "他说'晚安'呀")
        self.assertNotIn('image/1.jpg', result['sample_messages'])

    def test_embedded_json_messages(self):
        html = """<html><body><script>
const data = [
  {"type": 1, "text": "今天好累啊", "is_send": 0, "timestamp": %d, "displayname": "张三"},
  {"type": 1, "text": "怎么了？", "is_send": 1, "timestamp": %d, "displayname": "我"},
  {"type": 34, "text": "voice.mp3", "is_send": 0, "timestamp": %d, "displayname": "张三"}
];
</script></body></html>
""" % (UNIX_TS, UNIX_TS_NEXT, UNIX_TS_NEXT)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'json.html'
            path.write_text(html, encoding='utf-8')
            result = wp.parse_wechatmsg_html(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['messages'][0]['timestamp'], _stamp(UNIX_TS))

    def test_message_blocks(self):
        html = """<html><body>
<div class="item">
  <p class="time"><span>2024-01-15 20:30:45</span></p>
  <p class="nickname">张三</p>
  <p class="content">今天好累啊<br>哈哈</p>
</div>
<div class="item">
  <div class="nickname">我</div>
  <div class="time">2024-01-15 20:31:02</div>
  <div class="msg">怎么了？</div>
</div>
</body></html>
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'blocks.htm'
            path.write_text(html, encoding='utf-8')
            result = wp.parse_wechatmsg_html(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['messages'][0]['sender'], '张三')
        self.assertEqual(result['messages'][0]['timestamp'], '2024-01-15 20:30:45')
        self.assertIn('今天好累啊', result['messages'][0]['content'])
        self.assertIn('哈哈', result['messages'][0]['content'])
        self.assertEqual(result['messages'][1]['sender'], '我')

    def test_strip_tags_falls_back_to_txt_lines(self):
        html = """<html><body>
<div>2024-01-15 20:30:45 张三</div>
<div>今天好累啊</div>
<p>2024-01-15 20:31:02 我</p>
<p>怎么了？</p>
</body></html>
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plain.html'
            path.write_text(html, encoding='utf-8')
            result = wp.parse_wechatmsg_html(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['messages'][0]['content'], '今天好累啊')
        self.assertEqual(result['messages'][0]['sender'], '张三')


class PyWxDumpTests(unittest.TestCase):
    def _build_named_db(self, path: Path):
        conn = sqlite3.connect(path)
        conn.execute(
            '''CREATE TABLE MSG (
                localId INTEGER,
                Type INTEGER,
                SubType INTEGER,
                IsSender INTEGER,
                CreateTime INTEGER,
                StrTime TEXT,
                StrContent TEXT,
                StrTalker TEXT,
                NickName TEXT
            )'''
        )
        conn.executemany(
            'INSERT INTO MSG VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [
                (1, 1, 0, 0, UNIX_TS, '', '今天好累啊哈哈', 'wxid_zhangsan', '张三'),
                (2, 1, 0, 1, UNIX_TS_NEXT, '2024-06-01 09:00:00', '怎么了？', 'wxid_zhangsan', '小李'),
                (3, 3, 0, 0, UNIX_TS_NEXT, '', '<img/>', 'wxid_zhangsan', '张三'),
                (4, 10000, 0, 0, UNIX_TS, '', '以上是打招呼的内容', 'wxid_zhangsan', '张三'),
                (5, 34, 0, 0, UNIX_TS_NEXT, '', '', 'wxid_zhangsan', '张三'),
            ],
        )
        conn.commit()
        conn.close()

    def test_decrypted_msg_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'MSG.db'
            self._build_named_db(path)
            result = wp.parse_pywxdump(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['user_messages'], 1)
        self.assertEqual(result['messages'][0]['sender'], '张三')
        self.assertEqual(result['messages'][0]['timestamp'], _stamp(UNIX_TS))
        self.assertEqual(result['messages'][1]['sender'], '小李')
        self.assertEqual(result['messages'][1]['timestamp'], '2024-06-01 09:00:00')
        self.assertIn('今天好累啊哈哈', result['sample_messages'])

    def test_contact_table_and_multiple_talkers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'merge.sqlite'
            conn = sqlite3.connect(path)
            conn.execute(
                '''CREATE TABLE MSG (
                    localId INTEGER PRIMARY KEY,
                    Type INTEGER,
                    IsSender INTEGER,
                    CreateTime INTEGER,
                    StrContent TEXT,
                    StrTalker TEXT
                )'''
            )
            conn.execute(
                '''CREATE TABLE Contact (
                    UserName TEXT,
                    NickName TEXT,
                    Remark TEXT
                )'''
            )
            conn.executemany(
                'INSERT INTO Contact VALUES (?, ?, ?)',
                [
                    ('wxid_zhangsan', '小张', '张三'),
                    ('wxid_lisi', '小李四', '李四'),
                ],
            )
            conn.executemany(
                'INSERT INTO MSG (Type, IsSender, CreateTime, StrContent, StrTalker) VALUES (?, ?, ?, ?, ?)',
                [
                    (1, 0, UNIX_TS, '今天好累啊', 'wxid_zhangsan'),
                    (1, 1, UNIX_TS_NEXT, '怎么了？', 'wxid_zhangsan'),
                    (1, 0, UNIX_TS_NEXT + 10, '我也是', 'wxid_lisi'),
                    (47, 0, UNIX_TS, '[动画表情]', 'wxid_zhangsan'),
                ],
            )
            conn.commit()
            conn.close()
            result = wp.parse_pywxdump(str(path), '张三')
        self.assertEqual(result['total_messages'], 3)
        self.assertEqual(result['target_messages'], 1)
        senders = [msg['sender'] for msg in result['messages']]
        self.assertEqual(senders, ['张三', '我', '李四'])

    def test_encrypted_db_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'encrypted.db'
            path.write_bytes(b'this is not a sqlite database, still encrypted')
            with self.assertRaises(wp.WeChatParseError) as caught:
                wp.parse_pywxdump(str(path), '张三')
        message = str(caught.exception)
        self.assertIn('解密', message)
        self.assertIn('txt', message)
        self.assertIn('csv', message)
        self.assertIn('html', message)

    def test_sqlite_without_msg_table_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'empty.db'
            conn = sqlite3.connect(path)
            conn.execute('CREATE TABLE Contact (UserName TEXT, NickName TEXT)')
            conn.execute("INSERT INTO Contact VALUES ('wxid_zhangsan', '张三')")
            conn.commit()
            conn.close()
            with self.assertRaises(wp.WeChatParseError) as caught:
                wp.parse_pywxdump(str(path), '张三')
        self.assertIn('MSG', str(caught.exception))
        self.assertIn('解密', str(caught.exception))
        self.assertIn('导出', str(caught.exception))


class RegressionTests(unittest.TestCase):
    def test_wechatmsg_txt(self):
        text = (
            '2024-01-15 20:30:45 张三\n'
            '今天好累啊\n'
            '哈哈\n'
            '\n'
            '2024-01-15 20:31:02 我\n'
            '怎么了？\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'chat.txt'
            path.write_text(text, encoding='utf-8')
            result = wp.parse_wechatmsg_txt(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['user_messages'], 1)
        self.assertEqual(result['messages'][0]['content'], '今天好累啊\n哈哈')
        self.assertEqual(result['messages'][0]['timestamp'], '2024-01-15 20:30:45')
        particles = dict(result['analysis']['top_particles'])
        self.assertEqual(particles.get('哈哈'), 1)
        self.assertEqual(particles.get('啊'), 1)
        self.assertEqual(result['analysis']['message_style'], 'short_burst')

    def test_liuhen_json_list_and_wrapper(self):
        wrapped = (
            '{"messages": ['
            '{"time": "2024-01-15 20:30:45", "sender": "张三", "content": "今天好累啊"},'
            '{"timestamp": "2024-01-15 20:31:02", "nickname": "我", "text": "怎么了？"}'
            ']}'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'liu.json'
            path.write_text(wrapped, encoding='utf-8')
            result = wp.parse_liuhen_json(str(path), '张三')
        self.assertEqual(result['total_messages'], 2)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['sample_messages'], ['今天好累啊'])

    def test_plaintext_has_no_numeric_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'paste.txt'
            path.write_text('我：在干嘛\nta：刚下班\n', encoding='utf-8')
            result = wp.parse_plaintext(str(path), '张三')
        self.assertEqual(result['format'], 'plaintext')
        self.assertEqual(result['message_count'], 0)
        self.assertNotIn('total_messages', result)
        self.assertIn('人工辅助', result['analysis']['note'])


class CliTests(unittest.TestCase):
    def test_cli_csv_html_txt_and_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            csv_path = directory / 'chat.csv'
            csv_path.write_bytes(
                'NickName,IsSender,StrTime,StrContent,Type\n'
                '张三,0,2024-01-15 20:30:45,今天好累啊,1\n'
                '小李,1,2024-01-15 20:31:02,怎么了？,1\n'
                '张三,0,2024-01-15 20:32:00,图片,3\n'.encode('utf-8-sig')
            )
            html_path = directory / 'chat.html'
            html_path.write_text(
                "<html><body><script>\n"
                "{ type:1, text: '今天好累啊',is_send:0,avatar_path:'',timestamp:%d,is_chatroom:0,displayname:'张三'},\n"
                "{ type:1, text: '怎么了？',is_send:1,avatar_path:'',timestamp:%d,is_chatroom:0,displayname:'我'},\n"
                "</script></body></html>\n" % (UNIX_TS, UNIX_TS_NEXT),
                encoding='utf-8',
            )
            txt_path = directory / 'chat.txt'
            txt_path.write_text(
                '2024-01-15 20:30:45 张三\n今天好累啊\n\n2024-01-15 20:31:02 我\n怎么了？\n',
                encoding='utf-8',
            )
            db_path = directory / 'msg.db'
            conn = sqlite3.connect(db_path)
            conn.execute(
                'CREATE TABLE MSG (Type INTEGER, IsSender INTEGER, CreateTime INTEGER, StrContent TEXT, StrTalker TEXT, NickName TEXT)'
            )
            conn.executemany(
                'INSERT INTO MSG VALUES (?, ?, ?, ?, ?, ?)',
                [
                    (1, 0, UNIX_TS, '今天好累啊', 'wxid_zhangsan', '张三'),
                    (1, 1, UNIX_TS_NEXT, '怎么了？', 'wxid_zhangsan', '小李'),
                ],
            )
            conn.commit()
            conn.close()

            expectations = [
                (csv_path, 'wechatmsg_csv', 2, 1),
                (html_path, 'wechatmsg_html', 2, 1),
                (txt_path, 'wechatmsg_txt', 2, 1),
                (db_path, 'pywxdump', 2, 1),
            ]
            for source, fmt, total, target in expectations:
                output = directory / f'{source.stem}.md'
                proc = _run_cli(source, output)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('分析完成', proc.stdout)
                report = output.read_text(encoding='utf-8')
                self.assertIn(f'检测格式：{fmt}', report)
                self.assertIn(f'总消息数：{total}', report)
                self.assertIn(f'ta的消息数：{target}', report)
                self.assertNotIn('N/A', report)
                self.assertIn('今天好累啊', report)

    def test_cli_encrypted_db_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            db_path = directory / 'locked.db'
            db_path.write_bytes(b'\x00\x01encrypted-wechat-db')
            output = directory / 'out.md'
            proc = _run_cli(db_path, output)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn('解密', proc.stderr)
            self.assertIn('导出', proc.stderr)
            self.assertIn('txt', proc.stderr)
            self.assertFalse(output.exists())
            self.assertNotIn('N/A', proc.stdout)

    def test_cli_plaintext_still_reports_na(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = directory / 'paste.txt'
            path.write_text('随便聊聊\n没有时间戳\n', encoding='utf-8')
            output = directory / 'out.md'
            proc = _run_cli(path, output)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = output.read_text(encoding='utf-8')
            self.assertIn('检测格式：plaintext', report)
            self.assertIn('总消息数：N/A', report)
            self.assertIn('ta的消息数：N/A', report)


if __name__ == '__main__':
    unittest.main()
