#!/usr/bin/env python3
"""Offline tests for QQ TXT encoding detection and MHT MIME decoding."""

import base64
import quopri
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import qq_parser  # noqa: E402


def make_transcript(last_line='加班到现在，想你了'):
    return (
        '消息记录（此消息记录为文本格式，不包含图片等多媒体消息）\n'
        '\n'
        '消息分组:我的好友\n'
        '================================================================\n'
        '消息对象:张三\n'
        '================================================================\n'
        '\n'
        '2024-01-15 20:30:45 张三(123456)\n'
        '今天好累\n'
        '\n'
        '2024-01-15 20:31:02 我(654321)\n'
        '怎么了\n'
        '\n'
        '2024-01-15 20:32:18 张三(123456)\n'
        f'{last_line}\n'
    )


QP_HTML = """<html xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta http-equiv="Content-Type" content="text/html; charset=gb2312">
<title>张三</title>
<style>
<!--
body { font-family: 宋体; color: red; }
-->
</style>
</head>
<body>
<table border="0" cellspacing="0" cellpadding="0" width="100%">
<tr>
<td>
<div><font color="#0000FF">张三</font>&nbsp;<font color="#808080">2024-01-15 20:30:45</font></div>
<div>今天好累喆</div>
</td>
</tr>
<tr>
<td>
<div><font color="#0000FF">我</font>&nbsp;<font color="#808080">2024-01-15 20:31:02</font></div>
<div>怎么了</div>
</td>
</tr>
<tr>
<td>
<div><font color="#0000FF">张三</font>&nbsp;<font color="#808080">2024-01-15 20:32:18</font></div>
<div>加班到现在，想你了</div>
</td>
</tr>
</table>
<script>var secret = "do-not-leak";</script>
</body>
</html>
"""


B64_HTML = """<html>
<head><meta charset="utf-8"><style>.x{display:none;color:red}</style></head>
<body>
<div>2024-01-15 20:30:45 张三(123456)</div>
<div>今天好累&amp;想你</div>
<div>2024-01-15 20:31:02 我(654321)</div>
<div>怎么了</div>
<script>alert("do-not-leak")</script>
</body>
</html>
"""


def build_qp_gbk_mht(html):
    """Quoted-printable GBK HTML part, labeled charset=gb2312 the way QQ does."""
    body = quopri.encodestring(html.encode('gbk')).replace(b'\n', b'\r\n')
    boundary = '----=_NextPart_000_QQ'
    head = (
        'From: <Saved by Tencent QQ>\r\n'
        'Subject: QQ Message\r\n'
        'Date: Mon, 15 Jan 2024 20:30:45 +0800\r\n'
        'MIME-Version: 1.0\r\n'
        'Content-Type: multipart/related;\r\n'
        '\ttype="text/html";\r\n'
        f'\tboundary="{boundary}"\r\n'
        '\r\n'
        f'--{boundary}\r\n'
        'Content-Type: text/html;\r\n'
        '\tcharset="gb2312"\r\n'
        'Content-Transfer-Encoding: quoted-printable\r\n'
        'Content-Location: file:///C:/Users/Public/Documents/msg.htm\r\n'
        '\r\n'
    ).encode('ascii')
    image = (
        f'\r\n--{boundary}\r\n'
        'Content-Type: image/gif\r\n'
        'Content-Transfer-Encoding: base64\r\n'
        'Content-Location: file:///C:/Users/Public/Documents/img.gif\r\n'
        '\r\n'
        'R0lGODlhAQABAAAAACw=\r\n'
        f'--{boundary}--\r\n'
    ).encode('ascii')
    return head + body + image


def build_b64_utf8_mht(html):
    payload = base64.encodebytes(html.encode('utf-8'))
    boundary = '----=_NextPart_B64_QQ'
    head = (
        'MIME-Version: 1.0\r\n'
        'Content-Type: multipart/related;\r\n'
        '\ttype="text/html";\r\n'
        f'\tboundary="{boundary}"\r\n'
        '\r\n'
        f'--{boundary}\r\n'
        'Content-Type: text/html; charset="utf-8"\r\n'
        'Content-Transfer-Encoding: base64\r\n'
        '\r\n'
    ).encode('ascii')
    tail = f'\r\n--{boundary}--\r\n'.encode('ascii')
    return head + payload + tail


class _TempCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def write(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return path


class ReadTextAutoTests(_TempCase):
    def test_encodings_roundtrip_and_txt_counts(self):
        text = make_transcript()
        gb_text = make_transcript('加班到现在，想你了𠂇')
        cases = {
            'utf-8': (text.encode('utf-8'), text),
            'utf-8-bom': (b'\xef\xbb\xbf' + text.encode('utf-8'), text),
            'gbk': (text.encode('gbk'), text),
            'gbk-crlf': (
                text.replace('\n', '\r\n').encode('gbk'),
                text.replace('\n', '\r\n'),
            ),
            'gb18030': (gb_text.encode('gb18030'), gb_text),
            'utf-16le': (b'\xff\xfe' + text.encode('utf-16-le'), text),
            'utf-16be': (b'\xfe\xff' + text.encode('utf-16-be'), text),
            'utf-16le-nobom': (text.encode('utf-16-le'), text),
        }
        for name, (data, expected) in cases.items():
            with self.subTest(encoding=name):
                path = self.write(f'{name}.txt', data)
                self.assertEqual(qq_parser.read_text_auto(path), expected)
                result = qq_parser.parse_qq_txt(str(path), '张三')
                self.assertEqual(result['total_messages'], 3, result)
                self.assertEqual(result['target_messages'], 2, result)
                self.assertEqual(result['sample_messages'][0], '今天好累')
                self.assertIn('想你了', result['sample_messages'][1])
                self.assertIn('今天好累', result['raw_text'])
                self.assertNotIn('怎么了', result['raw_text'])
                self.assertNotIn('\x00', result['raw_text'])
                self.assertNotIn('\ufffd', ''.join(result['sample_messages']))
                self.assertNotIn('\ufeff', result['raw_text'])
        gb_path = self.write('gb18030-check.txt', cases['gb18030'][0])
        gb_result = qq_parser.parse_qq_txt(str(gb_path), '张三')
        self.assertIn('𠂇', gb_result['sample_messages'][1])

    def test_last_resort_replaces_undecodable_bytes(self):
        path = self.write('bad.bin', b'\xff\xff')
        text = qq_parser.read_text_auto(path)
        self.assertIn('\ufffd', text)


class ParseMhtTests(_TempCase):
    def _assert_clean_chinese(self, result, raw_file):
        blob = '\n'.join([
            result.get('raw_text', ''),
            '\n'.join(result.get('sample_messages', [])),
            result.get('note', ''),
        ])
        self.assertNotIn('=D5=C5', blob)
        self.assertNotIn('=C8=FD', blob)
        self.assertNotIn('MIME-Version', blob)
        self.assertNotIn('Content-Type', blob)
        self.assertNotIn('Content-Transfer-Encoding', blob)
        self.assertNotIn('quoted-printable', blob.lower())
        self.assertNotIn('<div', blob.lower())
        self.assertNotIn('<font', blob.lower())
        self.assertNotIn('do-not-leak', blob)
        self.assertNotIn('GIF89', blob)
        compact = re.sub(br'=\r?\n', b'', raw_file)
        # The fixture itself is still quoted-printable GBK; the parser output is not.
        self.assertIn(b'=D5=C5=C8=FD', compact)

    def test_quoted_printable_gbk_mht(self):
        raw = build_qp_gbk_mht(QP_HTML)
        path = self.write('qq-gbk.mht', raw)
        result = qq_parser.parse_qq_mht(str(path), '张三')

        self.assertEqual(result['format'], 'mht')
        self.assertEqual(result['total_messages'], 3, result['raw_text'])
        self.assertEqual(result['target_messages'], 2, result['raw_text'])
        self.assertEqual(result['sample_messages'], ['今天好累喆', '加班到现在，想你了'])
        self.assertIn('张三', result['raw_text'])
        self.assertIn('今天好累喆', result['raw_text'])
        self.assertIn('怎么了', result['raw_text'])
        self.assertNotIn('宋体', result['raw_text'])
        self.assertNotIn('color: red', result['raw_text'])
        self._assert_clean_chinese(result, raw)

    def test_base64_utf8_mht(self):
        raw = build_b64_utf8_mht(B64_HTML)
        self.assertNotIn('今天好累'.encode('utf-8'), raw)
        path = self.write('qq-utf8.mht', raw)
        result = qq_parser.parse_qq_mht(str(path), '张三')

        self.assertEqual(result['total_messages'], 2, result['raw_text'])
        self.assertEqual(result['target_messages'], 1, result['raw_text'])
        self.assertEqual(result['sample_messages'], ['今天好累&想你'])
        self.assertIn('今天好累&想你', result['raw_text'])
        self.assertNotIn('=D5=C5', result['raw_text'])
        self.assertNotIn('MIME-Version', result['raw_text'])
        self.assertNotIn('Content-Transfer-Encoding', result['raw_text'])
        self.assertNotIn('do-not-leak', result['raw_text'])
        self.assertNotIn('<div', result['raw_text'])

    def test_plain_html_gbk_without_mime_headers(self):
        html = (
            '<html><body>'
            '<p>2024-01-15 20:30:45 张三(123456)</p>'
            '<p>今天好累</p>'
            '<p>2024-01-15 20:31:02 我(654321)</p>'
            '<p>怎么了</p>'
            '</body></html>'
        )
        path = self.write('plain-gbk.mht', html.encode('gbk'))
        result = qq_parser.parse_qq_mht(str(path), '张三')
        self.assertEqual(result['total_messages'], 2, result['raw_text'])
        self.assertEqual(result['target_messages'], 1, result['raw_text'])
        self.assertEqual(result['sample_messages'], ['今天好累'])
        self.assertNotIn('<p', result['raw_text'])
        self.assertNotIn('MIME-Version', result['raw_text'])

    def test_table_rows_join_time_and_sender(self):
        html = (
            '<html><body><table>'
            '<tr><td>2024-01-15 20:30:45</td><td>张三(123456)</td></tr>'
            '<tr><td colspan="2">今天好累</td></tr>'
            '<tr><td>2024-01-15 20:31:02</td><td>我(654321)</td></tr>'
            '<tr><td colspan="2">怎么了</td></tr>'
            '</table></body></html>'
        )
        path = self.write('table.mht', html.encode('utf-8'))
        result = qq_parser.parse_qq_mht(str(path), '张三')
        self.assertEqual(result['total_messages'], 2, result['raw_text'])
        self.assertEqual(result['target_messages'], 1, result['raw_text'])
        self.assertEqual(result['sample_messages'], ['今天好累'])

    def test_br_becomes_newline_inside_message(self):
        html = (
            '<html><body>'
            '<div>2024-01-15 20:30:45 张三(123456)</div>'
            '<div>第一行<br/>第二行</div>'
            '</body></html>'
        )
        path = self.write('br.mht', html.encode('utf-8'))
        result = qq_parser.parse_qq_mht(str(path), '张三')
        self.assertEqual(result['total_messages'], 1)
        self.assertEqual(result['target_messages'], 1)
        self.assertEqual(result['sample_messages'], ['第一行\n第二行'])

    def test_text_plain_part_used_when_html_is_absent(self):
        boundary = '----=_NextPart_PLAIN'
        body = (
            '2024-01-15 20:30:45 张三(123456)\n'
            '今天好累\n'
            '\n'
            '2024-01-15 20:31:02 我(654321)\n'
            '怎么了\n'
        ).encode('gbk')
        quoted = quopri.encodestring(body).replace(b'\n', b'\r\n')
        raw = (
            'MIME-Version: 1.0\r\n'
            f'Content-Type: multipart/mixed; boundary="{boundary}"\r\n'
            '\r\n'
            f'--{boundary}\r\n'
            'Content-Type: text/plain; charset="gbk"\r\n'
            'Content-Transfer-Encoding: quoted-printable\r\n'
            '\r\n'
        ).encode('ascii') + quoted + f'\r\n--{boundary}--\r\n'.encode('ascii')
        path = self.write('plain-part.mht', raw)
        result = qq_parser.parse_qq_mht(str(path), '张三')
        self.assertEqual(result['total_messages'], 2, result['raw_text'])
        self.assertEqual(result['target_messages'], 1, result['raw_text'])
        self.assertEqual(result['sample_messages'], ['今天好累'])
        self.assertNotIn('MIME-Version', result['raw_text'])
        self.assertNotIn('Content-Transfer-Encoding', result['raw_text'])

    def test_unstructured_html_returns_readable_chinese(self):
        html = (
            '<html><head><style>p{color:red}</style></head><body>'
            '<div>你好，最近怎么样</div><p>想你了</p>'
            '<script>alert(1)</script>'
            '</body></html>'
        )
        path = self.write('loose.mht', html.encode('utf-8'))
        result = qq_parser.parse_qq_mht(str(path), '张三')
        self.assertEqual(result['total_messages'], 0)
        self.assertEqual(result['target_messages'], 0)
        self.assertEqual(result['sample_messages'], [])
        self.assertIn('你好，最近怎么样', result['raw_text'])
        self.assertIn('想你了', result['raw_text'])
        self.assertNotIn('<div', result['raw_text'])
        self.assertNotIn('color:red', result['raw_text'])
        self.assertNotIn('alert(1)', result['raw_text'])


class CliTests(_TempCase):
    def _run(self, path):
        out = self.tmp / 'nested' / 'analysis.md'
        proc = subprocess.run(
            [
                'python3', 'tools/qq_parser.py',
                '--file', str(path),
                '--target', '张三',
                '--output', str(out),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
        )
        return proc, out

    def test_cli_gbk_txt(self):
        path = self.write('chat.txt', make_transcript().encode('gbk'))
        proc, out = self._run(path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('分析完成', proc.stdout)
        text = out.read_text(encoding='utf-8')
        self.assertIn('总消息数：3', text)
        self.assertIn('ta的消息数：2', text)
        self.assertIn('1. 今天好累', text)
        self.assertIn('2. 加班到现在，想你了', text)
        self.assertNotIn('N/A', text)
        self.assertNotIn('怎么了', text)

    def test_cli_utf16le_txt(self):
        data = b'\xff\xfe' + make_transcript().encode('utf-16-le')
        path = self.write('chat-utf16.txt', data)
        proc, out = self._run(path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = out.read_text(encoding='utf-8')
        self.assertIn('总消息数：3', text)
        self.assertIn('ta的消息数：2', text)
        self.assertIn('今天好累', text)

    def test_cli_quoted_printable_mht(self):
        raw = build_qp_gbk_mht(QP_HTML)
        path = self.write('chat.mht', raw)
        proc, out = self._run(path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('分析完成', proc.stdout)
        text = out.read_text(encoding='utf-8')
        self.assertIn('总消息数：3', text)
        self.assertIn('ta的消息数：2', text)
        self.assertIn('1. 今天好累喆', text)
        self.assertIn('2. 加班到现在，想你了', text)
        self.assertNotIn('N/A', text)
        self.assertNotIn('=D5=C5', text)
        self.assertNotIn('MIME-Version', text)
        self.assertNotIn('Content-Type', text)
        self.assertNotIn('do-not-leak', text)


if __name__ == '__main__':
    unittest.main()
