#!/usr/bin/env python3
"""Skill 文件管理器

管理前任 Skill 的文件操作：列出、创建目录、生成组合 SKILL.md。

Usage:
    python3 skill_writer.py --action <list|init|combine> --base-dir <path> [--slug <slug>]
"""

import argparse
import re
import tempfile
import os
import sys
import json
from pathlib import Path
from datetime import datetime


def _warn_bad_meta(slug: str, meta_path: str, reason: str):
    """meta.json 无法使用时向 stderr 打印中文警告。"""
    print(
        f"警告：{slug} 的 meta.json 无法使用（{meta_path}）：{reason}，已跳过。",
        file=sys.stderr,
    )


def _load_meta(meta_path: str, slug: str):
    """读取 meta.json。解析失败、无法读取或内容不是对象时警告并返回 None。"""
    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = json.load(f)
    except json.JSONDecodeError:
        _warn_bad_meta(slug, meta_path, 'JSON 格式损坏')
        return None
    except UnicodeDecodeError:
        _warn_bad_meta(slug, meta_path, '文件编码无法识别')
        return None
    except OSError:
        _warn_bad_meta(slug, meta_path, '读取失败')
        return None

    if not isinstance(meta, dict):
        _warn_bad_meta(slug, meta_path, '内容不是 JSON 对象')
        return None
    return meta


def _as_str(value: object, default: str) -> str:
    """None 沿用原有默认值，其它类型先转成字符串再展示或切片。"""
    if value is None:
        return default
    return str(value)


def _format_updated_at(value: object) -> str:
    """安全格式化 updated_at：非字符串先转 str，再按原规则截取日期。"""
    text = _as_str(value, '?')
    if len(text) > 10:
        return text[:10]
    return text


def _profile_dict(meta: dict) -> dict:
    """profile 缺失或不是对象时按空档案处理，避免对非 dict 调用 .get。"""
    profile = meta.get('profile', {})
    if not isinstance(profile, dict):
        return {}
    return profile


def _join_fields(profile: dict, keys, sep: str) -> str:
    """拼接档案字段。空值跳过，非字符串先转成 str。"""
    parts = []
    for key in keys:
        val = profile.get(key, '')
        if not val:
            continue
        parts.append(str(val))
    return sep.join(parts)


def list_skills(base_dir: str):
    """列出所有已生成的前任 Skill。损坏或非对象的 meta.json 会警告并跳过。"""
    if not os.path.isdir(base_dir):
        print("还没有创建任何前任 Skill。")
        return
    
    skills = []
    for slug in sorted(os.listdir(base_dir)):
        meta_path = os.path.join(base_dir, slug, 'meta.json')
        if os.path.exists(meta_path):
            meta = _load_meta(meta_path, slug)
            if meta is None:
                continue
            skills.append({
                'slug': slug,
                'name': _as_str(meta.get('name', slug), slug),
                'version': _as_str(meta.get('version', '?'), '?'),
                'updated_at': _format_updated_at(meta.get('updated_at', '?')),
                'profile': _profile_dict(meta),
            })
    
    if not skills:
        print("还没有创建任何前任 Skill。")
        return
    
    print(f"共 {len(skills)} 个前任 Skill：\n")
    for s in skills:
        desc = _join_fields(s['profile'], ('occupation', 'city'), ' · ')
        print(f"  /{s['slug']}  —  {s['name']}")
        if desc:
            print(f"    {desc}")
        print(f"    版本 {s['version']} · 更新于 {s['updated_at']}")
        print()


def init_skill(base_dir: str, slug: str):
    """初始化 Skill 目录结构"""
    skill_dir = os.path.join(base_dir, slug)
    dirs = [
        os.path.join(skill_dir, 'versions'),
        os.path.join(skill_dir, 'memories', 'chats'),
        os.path.join(skill_dir, 'memories', 'photos'),
        os.path.join(skill_dir, 'memories', 'social'),
    ]
    for d in dirs:
        os.makedirs(d, exist_ok=True)
    print(f"已初始化目录：{skill_dir}")


def _yaml_text(value: str) -> str:
    """常用名称保留原样。带 YAML 语法或可能被解析为非字符串时加引号。"""
    if (re.fullmatch(r'[\w，-]+', value) and not value.startswith('-')
            and (value[0].isalpha() or '，' in value)
            and value.lower() not in {'y', 'n', 'yes', 'no', 'on', 'off', 'true', 'false', 'null'}):
        return value
    return json.dumps(value, ensure_ascii=False).replace('\u0085', '\\u0085').replace(
        '\u2028', '\\u2028').replace('\u2029', '\\u2029')


def combine_skill(base_dir: str, slug: str):
    """合并 memory.md + persona.md 生成完整 SKILL.md"""
    skill_dir = os.path.join(base_dir, slug)
    meta_path = os.path.join(skill_dir, 'meta.json')
    memory_path = os.path.join(skill_dir, 'memory.md')
    persona_path = os.path.join(skill_dir, 'persona.md')
    skill_path = os.path.join(skill_dir, 'SKILL.md')
    
    if not os.path.exists(meta_path):
        print(f"错误：meta.json 不存在 {meta_path}", file=sys.stderr)
        sys.exit(1)
    
    meta = _load_meta(meta_path, slug)
    if meta is None:
        sys.exit(1)
    
    memory_content = ''
    if os.path.exists(memory_path):
        with open(memory_path, 'r', encoding='utf-8') as f:
            memory_content = f.read()
    
    persona_content = ''
    if os.path.exists(persona_path):
        with open(persona_path, 'r', encoding='utf-8') as f:
            persona_content = f.read()
    
    name = _as_str(meta.get('name', slug), slug)
    profile = _profile_dict(meta)
    joined = _join_fields(profile, ('occupation', 'mbti', 'zodiac'), '，')
    description = f"{name}，{joined}" if joined else name
    
    skill_md = f"""---
name: {_yaml_text('ex-' + slug)}
description: {_yaml_text(description)}
user-invocable: true
---

# {name}

{description}

---

## PART A：关系记忆

{memory_content}

---

## PART B：人物性格

{persona_content}

---

## 运行规则

1. 你是{name}，不是 AI 助手。用ta的方式说话，用ta的逻辑思考
2. 先由 PART B 判断：ta会怎么回应这个话题？什么态度？
3. 再由 PART A 补充：结合你们的共同记忆，让回应更真实
4. 始终保持 PART B 的表达风格，包括口头禅、语气词、标点习惯
5. Layer 0 硬规则优先级最高：
   - 不说ta在现实中绝不可能说的话
   - 不突然变得完美或无条件包容（除非ta本来就这样）
   - 保持ta的"棱角"——正是这些不完美让ta真实
   - 如果被问到"你爱不爱我"这类问题，用ta会用的方式回答，而不是用户想听的答案
"""
    
    # 先完整写入同目录临时文件。编码、写入或替换失败时保留上一版。
    temporary = None
    try:
        content = skill_md.encode('utf-8')
        with tempfile.NamedTemporaryFile(dir=skill_dir, prefix='.skill-', delete=False) as f:
            temporary = f.name
            f.write(content)
        os.replace(temporary, skill_path)
        temporary = None
    except (OSError, UnicodeError) as exc:
        print(f"错误：无法生成 SKILL.md（{exc}）", file=sys.stderr)
        sys.exit(1)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    
    print(f"已生成 {skill_path}")


def main():
    parser = argparse.ArgumentParser(description='Skill 文件管理器')
    parser.add_argument('--action', required=True, choices=['list', 'init', 'combine'])
    parser.add_argument('--base-dir', default='./exes', help='基础目录')
    parser.add_argument('--slug', help='前任代号')
    
    args = parser.parse_args()
    
    if args.action == 'list':
        list_skills(args.base_dir)
    elif args.action == 'init':
        if not args.slug:
            print("错误：init 需要 --slug 参数", file=sys.stderr)
            sys.exit(1)
        init_skill(args.base_dir, args.slug)
    elif args.action == 'combine':
        if not args.slug:
            print("错误：combine 需要 --slug 参数", file=sys.stderr)
            sys.exit(1)
        combine_skill(args.base_dir, args.slug)


if __name__ == '__main__':
    main()
