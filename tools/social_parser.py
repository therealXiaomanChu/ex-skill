#!/usr/bin/env python3
"""社交媒体内容解析器

解析朋友圈、微博、小红书、Instagram 等社交媒体截图或导出文件。
截图通过 Claude 的 Read 工具直接读取（支持图片），本工具处理文本导出。

Usage:
    python3 social_parser.py --dir <screenshot_dir> --output <output_path>
"""

import argparse
import codecs
import os
import sys
from pathlib import Path


def _is_reliable_text(text: str) -> bool:
    """文本里没有 NUL，也没有制表符/换行以外的 C0 控制符。"""
    if '\x00' in text:
        return False
    for ch in text:
        if ord(ch) < 32 and ch not in '\t\n\r':
            return False
    return True


def _decode_utf16_without_bom(data: bytes, *, partial=False):
    """字节明显是无 BOM 的 UTF-16 时返回解码结果，否则返回 None。

    严格 UTF-8 和 gb18030 都会“成功”吃掉一部分 UTF-16 字节（夹 NUL，
    或碰巧组成合法双字节），从而把中文解成乱码。只有某一端序明显占优
    时才认定是 UTF-16。
    """
    if len(data) < 4 or len(data) % 2 != 0:
        return None

    pairs = len(data) // 2
    even_zeros = 0
    odd_zeros = 0
    for i in range(0, len(data), 2):
        if data[i] == 0:
            even_zeros += 1
        if data[i + 1] == 0:
            odd_zeros += 1

    def _try(encoding: str):
        try:
            text = codecs.getincrementaldecoder(encoding)().decode(data, final=not partial)
        except UnicodeDecodeError:
            return None
        if _is_reliable_text(text):
            return text
        return None

    # ASCII 较多的 UTF-16：每个码元的高字节是 0，零字节集中在一侧。
    if odd_zeros >= pairs * 0.6 and even_zeros <= pairs * 0.1:
        text = _try('utf-16-le')
        if text is not None:
            return text
    if even_zeros >= pairs * 0.6 and odd_zeros <= pairs * 0.1:
        text = _try('utf-16-be')
        if text is not None:
            return text

    def _unit_score(big_endian: bool) -> float:
        good = 0
        for i in range(0, len(data), 2):
            if big_endian:
                hi, lo = data[i], data[i + 1]
            else:
                hi, lo = data[i + 1], data[i]
            unit = (hi << 8) | lo
            if unit in (9, 10, 13) or (hi == 0 and 32 <= lo < 127):
                good += 1
            elif 0x4E00 <= unit <= 0x9FFF or 0x3400 <= unit <= 0x4DBF:
                good += 1
            elif 0x3000 <= unit <= 0x303F or 0xFF00 <= unit <= 0xFFEF:
                good += 1
        return good / pairs

    le_score = _unit_score(False)
    be_score = _unit_score(True)
    if le_score >= 0.8 and le_score - be_score >= 0.2:
        return _try('utf-16-le')
    if be_score >= 0.8 and be_score - le_score >= 0.2:
        return _try('utf-16-be')
    return None


def read_text_auto(filepath: str, *, preview=False) -> str:
    """读取文本，避免中文在错误编码下被静默丢掉。

    顺序：UTF-8 BOM（utf-8-sig）-> UTF-16 BOM（utf-16）-> 严格 UTF-8
    -> gb18030（GBK 的超集）-> 无 BOM 的 UTF-16 启发式 -> UTF-8
    errors='replace'，并向 stderr 打印警告。

    解出来仍带 NUL 或其他 C0 控制符的结果不予采信，避免无 BOM 的
    UTF-16 被 UTF-8 / gb18030 吞掉。置信度足够的无 BOM UTF-16
    同样优先于“看起来干净”的 gb18030。调用方若要预览截断，应在
    拿到解码后的字符上截，而不是按原始字节截。
    """
    path = os.fspath(filepath)
    with open(path, 'rb') as fh:
        # 单码点至多 4 字节，留出 BOM。截在半个字符时，忽略不完整尾部。
        limit = 5000 * 4 + 4
        data = fh.read(limit + 1) if preview else fh.read()
    partial = preview and len(data) > limit
    if partial:
        data = data[:limit]

    def decode(encoding):
        return codecs.getincrementaldecoder(encoding)().decode(data, final=not partial)

    if data.startswith(b'\xef\xbb\xbf'):
        try:
            return decode('utf-8-sig')
        except UnicodeDecodeError:
            pass

    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        try:
            return decode('utf-16')
        except UnicodeDecodeError:
            pass

    utf8_text = None
    try:
        utf8_text = decode('utf-8')
    except UnicodeDecodeError:
        pass
    if utf8_text is not None and _is_reliable_text(utf8_text):
        return utf8_text

    utf16_text = _decode_utf16_without_bom(data, partial=partial)
    gb_text = None
    try:
        gb_text = decode('gb18030')
    except UnicodeDecodeError:
        pass
    if gb_text is not None and _is_reliable_text(gb_text) and utf16_text is None:
        return gb_text

    if utf16_text is not None:
        return utf16_text

    if gb_text is not None:
        return gb_text
    if utf8_text is not None:
        return utf8_text

    print(
        f'警告：无法可靠识别 {path} 的编码，已按 UTF-8 替换无法解码的字节',
        file=sys.stderr,
    )
    return data.decode('utf-8', errors='replace')


def scan_directory(dir_path: str, *, output=None) -> dict:
    """扫描目录，按类型分类文件"""
    files = {'images': [], 'texts': [], 'other': []}
    
    image_exts = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp'}
    text_exts = {'.txt', '.md', '.json', '.csv'}

    def _warn_walk(err):
        print(f'警告：无法访问 {err.filename}：{err}', file=sys.stderr)

    for root, dirs, filenames in os.walk(dir_path, onerror=_warn_walk):
        # 目录项顺序随文件系统变化，排序后报告才稳定。
        dirs.sort()
        filenames.sort()
        for fname in filenames:
            fpath = os.path.join(root, fname)
            if os.path.islink(fpath) or not os.path.isfile(fpath):
                continue
            if output is not None and os.path.abspath(fpath) == os.path.abspath(output):
                continue
            ext = Path(fname).suffix.lower()
            if ext in image_exts:
                files['images'].append(fpath)
            elif ext in text_exts:
                files['texts'].append(fpath)
            else:
                files['other'].append(fpath)
    
    return files


def main():
    parser = argparse.ArgumentParser(description='社交媒体内容解析器')
    parser.add_argument('--dir', required=True, help='截图/文件目录')
    parser.add_argument('--output', required=True, help='输出文件路径')
    
    args = parser.parse_args()
    
    if not os.path.isdir(args.dir):
        print(f"错误：目录不存在 {args.dir}", file=sys.stderr)
        sys.exit(1)
    
    if os.path.islink(args.output):
        parser.error('输出路径不能是符号链接。')
    if os.path.exists(args.output):
        if not os.path.isfile(args.output) or os.stat(args.output).st_nlink != 1:
            parser.error('请指定独立的报告文件。')
        with open(args.output, 'rb') as previous:
            header = previous.readline(128).rstrip(b'\r\n')
            if os.path.getsize(args.output) and header != '# 社交媒体内容扫描结果'.encode('utf-8'):
                parser.error('已有文件不是本工具的报告，请更换输出路径。')
    files = scan_directory(args.dir, output=args.output)
    
    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)
    with open(args.output, 'w', encoding='utf-8') as f:
        f.write("# 社交媒体内容扫描结果\n\n")
        f.write(f"扫描目录：{args.dir}\n\n")
        
        f.write(f"## 文件统计\n")
        f.write(f"- 图片文件：{len(files['images'])} 个\n")
        f.write(f"- 文本文件：{len(files['texts'])} 个\n")
        f.write(f"- 其他文件：{len(files['other'])} 个\n\n")
        
        if files['images']:
            f.write("## 图片列表（需用 Read 工具逐一查看）\n")
            for img in sorted(files['images']):
                f.write(f"- {img}\n")
            f.write("\n")
        
        if files['texts']:
            f.write("## 文本内容\n")
            for txt in sorted(files['texts']):
                f.write(f"\n### {os.path.basename(txt)}\n")
                try:
                    # 5000 是解码后的字符上限，不在多字节字符中间截断。
                    content = read_text_auto(txt, preview=True)[:5000]
                    f.write(f"```\n{content}\n```\n")
                except Exception as e:
                    print(f"警告：无法读取 {txt}：{e}", file=sys.stderr)
                    f.write(f"读取失败：{e}\n")
    
    print(f"扫描完成，结果已写入 {args.output}")
    print(f"提示：图片截图需使用 Read 工具查看，本工具仅列出文件路径")


if __name__ == '__main__':
    main()
