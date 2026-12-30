#!/usr/bin/env python3
"""版本存档与回滚管理器

Usage:
    python3 version_manager.py --action <backup|rollback|list> --slug <slug> --base-dir <path> [--version <v>]
"""

import argparse
import os
import re
import sys
import shutil
import json
from datetime import datetime


def backup(base_dir: str, slug: str):
    """备份当前版本"""
    skill_dir = os.path.join(base_dir, slug)
    versions_dir = os.path.join(skill_dir, 'versions')
    meta_path = os.path.join(skill_dir, 'meta.json')
    
    if not os.path.exists(meta_path):
        print(f"错误：meta.json 不存在", file=sys.stderr)
        sys.exit(1)
    
    with open(meta_path, 'r', encoding='utf-8') as f:
        meta = json.load(f)
    
    current_version = meta.get('version', 'v0')
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    # 同一秒内的多次备份必须各用独立目录，避免回滚前覆盖目标快照。
    os.makedirs(versions_dir, exist_ok=True)
    stem = f"{current_version}_{timestamp}"
    if os.path.basename(stem) != stem:
        print("错误：版本号不能包含路径", file=sys.stderr)
        sys.exit(1)
    index = 0
    while True:
        backup_name = stem if index == 0 else f"{stem}_{index:06d}"
        backup_dir = os.path.join(versions_dir, backup_name)
        try:
            os.mkdir(backup_dir)
            break
        except FileExistsError:
            index += 1

    # 备份核心文件
    for fname in ['memory.md', 'persona.md', 'SKILL.md', 'meta.json']:
        src = os.path.join(skill_dir, fname)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(backup_dir, fname))
    
    print(f"已备份版本 {backup_name} 到 {backup_dir}")
    return backup_name


def rollback(base_dir: str, slug: str, version: str):
    """回滚到指定版本"""
    skill_dir = os.path.join(base_dir, slug)
    versions_dir = os.path.join(skill_dir, 'versions')

    if not os.path.isdir(versions_dir):
        print(f"错误：找不到版本：{version}（尚未创建任何历史版本）", file=sys.stderr)
        sys.exit(1)

    # 只匹配完整目录名或指定版本的时间戳快照，避免 v1 误选 v10 或 v1_beta。
    snapshot = re.compile(re.escape(version) + r"_[0-9]{8}_[0-9]{6}(?:_[0-9]{6})?")
    matches = [
        name for name in os.listdir(versions_dir)
        if (name == version or snapshot.fullmatch(name))
        and os.path.isdir(os.path.join(versions_dir, name))
    ]

    if not matches:
        print(f"错误：找不到版本 {version}", file=sys.stderr)
        list_versions(base_dir, slug)
        sys.exit(1)

    target_dir = os.path.join(versions_dir, max(matches))

    # 先备份当前版本
    backup(base_dir, slug)
    
    # 恢复文件
    for fname in ['memory.md', 'persona.md', 'SKILL.md', 'meta.json']:
        src = os.path.join(target_dir, fname)
        dst = os.path.join(skill_dir, fname)
        if os.path.exists(src):
            shutil.copy2(src, dst)
    
    print(f"已回滚到版本 {version}")


def list_versions(base_dir: str, slug: str):
    """列出所有版本"""
    versions_dir = os.path.join(base_dir, slug, 'versions')
    
    if not os.path.isdir(versions_dir):
        print("没有历史版本。")
        return
    
    versions = sorted(os.listdir(versions_dir), reverse=True)
    if not versions:
        print("没有历史版本。")
        return
    
    print(f"历史版本（共 {len(versions)} 个）：\n")
    for v in versions:
        print(f"  {v}")


def main():
    parser = argparse.ArgumentParser(description='版本管理器')
    parser.add_argument('--action', required=True, choices=['backup', 'rollback', 'list'])
    parser.add_argument('--slug', required=True, help='前任代号')
    parser.add_argument('--base-dir', default='./exes', help='基础目录')
    parser.add_argument('--version', help='回滚目标版本')
    
    args = parser.parse_args()
    
    if args.action == 'backup':
        backup(args.base_dir, args.slug)
    elif args.action == 'rollback':
        if not args.version:
            print("错误：rollback 需要 --version 参数", file=sys.stderr)
            sys.exit(1)
        rollback(args.base_dir, args.slug, args.version)
    elif args.action == 'list':
        list_versions(args.base_dir, args.slug)


if __name__ == '__main__':
    main()
