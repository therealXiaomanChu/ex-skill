#!/usr/bin/env python3
"""照片元信息分析器

提取照片 EXIF 信息（拍摄时间、地点），构建关系时间线和常去地点。

Usage:
    python3 photo_analyzer.py --dir <photo_dir> --output <output_path>
"""

import argparse
import math
import os
import sys
from collections.abc import Mapping
from pathlib import Path


def _load_pillow():
    """按需导入 Pillow。未安装或导入被阻断时返回 None。"""
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS, GPSTAGS
    except ImportError:
        return None
    return Image, TAGS, GPSTAGS


def _photo_record(image_path: str, **extra) -> dict:
    """每条结果都带上与正常路径一致的文件名。"""
    record = {
        'file': os.path.basename(image_path),
        'path': image_path,
    }
    record.update(extra)
    return record


def _as_text(value) -> str:
    """把 EXIF 文本转成普通字符串。日期经常是 bytes。"""
    if isinstance(value, (bytes, bytearray, memoryview)):
        text = bytes(value).decode('utf-8', errors='replace')
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    return text.replace('\x00', '').strip()


def _component_to_float(component):
    """把度/分/秒或有理数转成 float。分母为 0 时抛出 ZeroDivisionError。"""
    if isinstance(component, (tuple, list)):
        if len(component) != 2:
            raise ValueError('malformed GPS rational')
        numerator, denominator = component
        denominator_value = float(denominator)
        if denominator_value == 0:
            raise ZeroDivisionError('GPS rational denominator is zero')
        value = float(numerator) / denominator_value
    else:
        try:
            value = float(component)
        except ZeroDivisionError:
            raise
        except (TypeError, ValueError) as exc:
            raise ValueError('malformed GPS component') from exc
    if not math.isfinite(value):
        raise ValueError('non-finite GPS component')
    return value


def _convert_to_degrees(value):
    """将 GPS 坐标转换为十进制度"""
    try:
        parts = list(value)
    except TypeError as exc:
        raise ValueError('malformed GPS coordinate') from exc
    if len(parts) < 3:
        raise ValueError('GPS coordinate requires three components')
    degrees = _component_to_float(parts[0])
    minutes = _component_to_float(parts[1])
    seconds = _component_to_float(parts[2])
    if degrees < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        raise ValueError('invalid degrees, minutes or seconds')
    return degrees + minutes / 60.0 + seconds / 3600.0


def _gps_ref_letter(value) -> str:
    if value is None:
        return ''
    return _as_text(value).upper()[:1]


def _read_exif_raw(img):
    """读取 EXIF。没有数据时返回 None；读取器全部失败时抛出最后的异常。"""
    last_error = None
    saw_empty = False
    for name in ('_getexif', 'getexif'):
        getter = getattr(img, name, None)
        if not callable(getter):
            continue
        try:
            raw = getter()
        except Exception as exc:
            last_error = exc
            continue
        if raw:
            return raw
        saw_empty = True
    if saw_empty:
        return None
    if last_error is not None:
        raise last_error
    return None


def _attach_gps(result: dict, gps_info, gpstags) -> None:
    """写入可用的 GPS。坏坐标只丢掉位置，保留拍摄时间。"""
    if not isinstance(gps_info, Mapping):
        return
    try:
        gps_data = {}
        for key, raw_value in gps_info.items():
            gps_data[gpstags.get(key, key)] = raw_value
        if 'GPSLatitude' not in gps_data or 'GPSLongitude' not in gps_data:
            return
        lat = _convert_to_degrees(gps_data['GPSLatitude'])
        lon = _convert_to_degrees(gps_data['GPSLongitude'])
        if lat > 90 or lon > 180:
            return
        if _gps_ref_letter(gps_data.get('GPSLatitudeRef')) == 'S':
            lat = -lat
        if _gps_ref_letter(gps_data.get('GPSLongitudeRef')) == 'W':
            lon = -lon
        if math.isfinite(lat) and math.isfinite(lon):
            result['gps'] = {'lat': lat, 'lon': lon}
    except (ArithmeticError, TypeError, ValueError, KeyError, AttributeError):
        return


def get_exif_data(image_path: str) -> dict:
    """提取单张图片的 EXIF 信息"""
    loaded = _load_pillow()
    if loaded is None:
        return _photo_record(image_path, error='Pillow 未安装，无法读取 EXIF')

    Image, TAGS, GPSTAGS = loaded
    try:
        with Image.open(image_path) as img:
            exif_raw = _read_exif_raw(img)
            if not exif_raw:
                return _photo_record(image_path)

            exif = {}
            for tag_id, value in exif_raw.items():
                tag = TAGS.get(tag_id, tag_id)
                exif[tag] = value

            result = _photo_record(image_path)

            # 拍摄时间
            date_taken = exif.get('DateTimeOriginal') or exif.get('DateTime')
            if date_taken:
                date_text = _as_text(date_taken)
                if date_text:
                    result['date_taken'] = date_text

            # GPS 信息
            _attach_gps(result, exif.get('GPSInfo'), GPSTAGS)
            return result
    except Exception as e:
        return _photo_record(image_path, error=str(e))


def _display_name(photo: dict) -> str:
    name = photo.get('file')
    if name:
        return str(name)
    path = photo.get('path')
    if path:
        return os.path.basename(str(path)) or str(path)
    return 'unknown'


def _format_gps(photo: dict) -> str:
    gps = photo.get('gps')
    if not isinstance(gps, dict):
        return ''
    try:
        lat = float(gps['lat'])
        lon = float(gps['lon'])
    except (KeyError, TypeError, ValueError):
        return ''
    if not math.isfinite(lat) or not math.isfinite(lon):
        return ''
    return f" (GPS: {lat:.4f}, {lon:.4f})"


def main():
    parser = argparse.ArgumentParser(description='照片元信息分析器')
    parser.add_argument('--dir', required=True, help='照片目录')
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
            if os.path.getsize(args.output) and header != '# 照片时间线分析'.encode('utf-8'):
                parser.error('已有文件不是本工具的报告，请更换输出路径。')
    has_pil = _load_pillow() is not None
    image_exts = {'.jpg', '.jpeg', '.png', '.heic', '.heif'}
    photos = []

    for root, dirs, files in os.walk(args.dir):
        dirs.sort()
        for fname in sorted(files):
            if Path(fname).suffix.lower() in image_exts:
                fpath = os.path.join(root, fname)
                if not os.path.islink(fpath) and os.path.isfile(fpath):
                    photos.append(get_exif_data(fpath))

    photos.sort(key=lambda p: (p.get('path') or '', p.get('file') or ''))

    # 按时间排序；同一时间再按路径，保证结果稳定
    dated_photos = [p for p in photos if p.get('date_taken')]
    dated_photos.sort(key=lambda p: (str(p.get('date_taken')), p.get('path') or '', p.get('file') or ''))
    undated_photos = [p for p in photos if not p.get('date_taken')]

    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)
    with open(args.output, 'w', encoding='utf-8') as f:
        f.write(f"# 照片时间线分析\n\n")
        f.write(f"扫描目录：{args.dir}\n")
        f.write(f"总照片数：{len(photos)}\n")
        f.write(f"有时间信息：{len(dated_photos)}\n")
        f.write(f"有位置信息：{len([p for p in photos if p.get('gps')])}\n\n")

        if dated_photos:
            f.write("## 时间线\n\n")
            for p in dated_photos:
                date_label = str(p.get('date_taken', ''))[:10]
                line = f"- **{date_label}** — {_display_name(p)}{_format_gps(p)}"
                f.write(line + "\n")
            f.write("\n")

        if undated_photos:
            f.write(f"## 无时间信息的照片（{len(undated_photos)} 张）\n\n")
            for p in undated_photos:
                f.write(f"- {_display_name(p)}\n")

        if not has_pil:
            f.write("\n⚠️ Pillow 未安装，仅列出文件。安装方法：pip3 install Pillow\n")

    print(f"分析完成，结果已写入 {args.output}")


if __name__ == '__main__':
    main()
