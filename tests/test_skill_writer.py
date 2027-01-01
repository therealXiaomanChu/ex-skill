#!/usr/bin/env python3
"""skill_writer.py 的离线单元测试，只使用标准库。"""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools' / 'skill_writer.py'


def load_skill_writer():
    spec = importlib.util.spec_from_file_location('skill_writer_under_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SkillWriterCliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def run_writer(self, *args, cwd=None):
        env = os.environ.copy()
        env['PYTHONIOENCODING'] = 'utf-8'
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=str(cwd or self.base),
            capture_output=True,
            text=True,
            encoding='utf-8',
            env=env,
            timeout=30,
        )

    def write_meta(self, slug, payload):
        skill_dir = self.base / slug
        skill_dir.mkdir(parents=True, exist_ok=True)
        path = skill_dir / 'meta.json'
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        return path

    def write_meta_text(self, slug, text):
        skill_dir = self.base / slug
        skill_dir.mkdir(parents=True, exist_ok=True)
        path = skill_dir / 'meta.json'
        path.write_text(text, encoding='utf-8')
        return path

    def write_meta_bytes(self, slug, data):
        skill_dir = self.base / slug
        skill_dir.mkdir(parents=True, exist_ok=True)
        path = skill_dir / 'meta.json'
        path.write_bytes(data)
        return path

    def write_meta_directory(self, slug):
        path = self.base / slug / 'meta.json'
        path.mkdir(parents=True)
        return path

    def write_text(self, slug, name, content):
        path = self.base / slug / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def assert_no_traceback(self, result):
        combined = result.stdout + result.stderr
        self.assertNotIn('Traceback', combined)
        self.assertNotIn('TypeError', combined)
        self.assertNotIn('AttributeError', combined)

    def assert_warned(self, result, slug, reason):
        self.assert_no_traceback(result)
        path = str(self.base / slug / 'meta.json')
        self.assertIn('警告', result.stderr)
        self.assertIn(slug, result.stderr)
        self.assertIn(path, result.stderr)
        self.assertIn(reason, result.stderr)
        self.assertIn('已跳过', result.stderr)
        self.assertNotIn('警告', result.stdout)
        self.assertNotIn(f'/{slug}', result.stdout)

    def test_list_warns_on_corrupt_json_and_lists_valid_skills(self):
        self.write_meta_text('aaa-corrupt', '{bad')
        self.write_meta('zzz-ok', {
            'name': '小明',
            'version': 'v3',
            'updated_at': '2024-06-01T08:30:00',
            'profile': {'occupation': '设计师', 'city': '上海'},
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_warned(result, 'aaa-corrupt', 'JSON 格式损坏')
        self.assertIn('共 1 个前任 Skill', result.stdout)
        self.assertIn('  /zzz-ok  —  小明', result.stdout)
        self.assertIn('    设计师 · 上海', result.stdout)
        self.assertIn('    版本 v3 · 更新于 2024-06-01', result.stdout)
        self.assertNotIn('T08:30:00', result.stdout)

    def test_list_skips_non_object_json(self):
        self.write_meta('aaa-list', [])
        self.write_meta('bbb-str', 'str')
        self.write_meta('ccc-num', 123)
        self.write_meta('mmm-ok', {
            'name': '有效',
            'version': 'v1',
            'updated_at': '2024-01-02',
        })
        self.write_meta('zzz-null', None)

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_traceback(result)
        for slug in ('aaa-list', 'bbb-str', 'ccc-num', 'zzz-null'):
            self.assert_warned(result, slug, '内容不是 JSON 对象')
        self.assertIn('共 1 个前任 Skill', result.stdout)
        self.assertIn('  /mmm-ok  —  有效', result.stdout)
        self.assertIn('    版本 v1 · 更新于 2024-01-02', result.stdout)
        self.assertEqual(result.stderr.count('内容不是 JSON 对象'), 4)

    def test_list_renders_non_string_updated_at(self):
        self.write_meta('num-date', {
            'name': '数字日期',
            'version': 'v-num',
            'updated_at': 12345,
        })
        self.write_meta('null-date', {
            'name': '空日期',
            'version': 'v-null',
            'updated_at': None,
        })
        self.write_meta('empty-date', {
            'name': '空字符串',
            'version': 'v-empty',
            'updated_at': '',
        })
        self.write_meta('long-num', {
            'name': '长数字',
            'version': 'v-long',
            'updated_at': 1234567890123,
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_no_traceback(result)
        self.assertIn('共 4 个前任 Skill', result.stdout)
        self.assertIn('    版本 v-num · 更新于 12345\n', result.stdout)
        self.assertIn('    版本 v-null · 更新于 ?\n', result.stdout)
        self.assertIn('    版本 v-empty · 更新于 \n', result.stdout)
        self.assertIn('    版本 v-long · 更新于 1234567890\n', result.stdout)
        self.assertNotIn('1234567890123', result.stdout)

    def test_list_uses_defaults_for_missing_and_null_name_version(self):
        self.write_meta('blank', {})
        self.write_meta('nulls', {
            'name': None,
            'version': None,
            'updated_at': None,
        })
        self.write_meta('nums', {
            'name': 100,
            'version': 8,
            'updated_at': 20240101,
            'profile': {'occupation': 3, 'city': '杭州'},
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_no_traceback(result)
        self.assertIn('  /blank  —  blank', result.stdout)
        self.assertIn('    版本 ? · 更新于 ?', result.stdout)
        self.assertIn('  /nulls  —  nulls', result.stdout)
        self.assertIn('  /nums  —  100', result.stdout)
        self.assertIn('    3 · 杭州', result.stdout)
        self.assertIn('    版本 8 · 更新于 20240101', result.stdout)
        long_name = '小明' * 20
        self.write_meta('long-fields', {
            'name': long_name,
            'version': 'v1234567890',
            'updated_at': '2024-07-01T00:00:00',
        })
        again = self.run_writer('--action', 'list', '--base-dir', str(self.base))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn(long_name, again.stdout)
        self.assertIn('v1234567890', again.stdout)
        self.assertIn('更新于 2024-07-01', again.stdout)
        self.assertNotIn('2024-07-01T00:00:00', again.stdout)

    def test_list_tolerates_non_dict_profile(self):
        self.write_meta('text-profile', {
            'name': '档案坏了',
            'version': 'v1',
            'updated_at': '2024-03-03',
            'profile': '设计师',
        })
        self.write_meta('null-profile', {
            'name': '空档案',
            'version': 'v2',
            'updated_at': '2024-03-04',
            'profile': None,
        })
        self.write_meta('list-profile', {
            'name': '列表档案',
            'version': 'v3',
            'updated_at': '2024-03-05',
            'profile': ['a'],
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assert_no_traceback(result)
        self.assertIn('共 3 个前任 Skill', result.stdout)
        self.assertIn('  /text-profile  —  档案坏了', result.stdout)
        self.assertIn('    版本 v1 · 更新于 2024-03-03', result.stdout)
        self.assertNotIn('设计师', result.stdout)
        self.assertIn('  /null-profile  —  空档案', result.stdout)
        self.assertIn('  /list-profile  —  列表档案', result.stdout)

    def test_list_missing_base_directory(self):
        missing = self.base / 'does-not-exist'
        result = self.run_writer('--action', 'list', '--base-dir', str(missing))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('还没有创建任何前任 Skill。', result.stdout)
        self.assert_no_traceback(result)

        not_dir = self.base / 'not-a-dir'
        not_dir.write_text('x', encoding='utf-8')
        as_file = self.run_writer('--action', 'list', '--base-dir', str(not_dir))
        self.assertEqual(as_file.returncode, 0, as_file.stderr)
        self.assertEqual(as_file.stderr, '')
        self.assertIn('还没有创建任何前任 Skill。', as_file.stdout)

    def test_list_empty_directory(self):
        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('还没有创建任何前任 Skill。', result.stdout)
        self.assertNotIn('共 ', result.stdout)

    def test_list_default_exes_missing_or_empty(self):
        missing = self.run_writer('--action', 'list')
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.assertEqual(missing.stderr, '')
        self.assertIn('还没有创建任何前任 Skill。', missing.stdout)

        (self.base / 'exes').mkdir()
        empty = self.run_writer('--action', 'list')
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertEqual(empty.stderr, '')
        self.assertIn('还没有创建任何前任 Skill。', empty.stdout)
        self.assertNotIn('共 ', empty.stdout)

    def test_list_warns_on_undecodable_meta_and_continues(self):
        self.write_meta_bytes('aaa-badenc', b'\xff\xfe{"name": "x"}')
        self.write_meta('zzz-ok', {
            'name': '还能用',
            'version': 'v2',
            'updated_at': '2023-12-31',
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_warned(result, 'aaa-badenc', '文件编码无法识别')
        self.assertIn('  /zzz-ok  —  还能用', result.stdout)
        self.assertIn('共 1 个前任 Skill', result.stdout)

    def test_list_warns_on_unreadable_meta_and_continues(self):
        self.write_meta_directory('aaa-dirmeta')
        self.write_meta('zzz-ok', {
            'name': '目录旁边',
            'version': 'v1',
            'updated_at': '2022-02-02',
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_warned(result, 'aaa-dirmeta', '读取失败')
        self.assertIn('  /zzz-ok  —  目录旁边', result.stdout)

    def test_list_only_invalid_meta_exits_zero(self):
        self.write_meta_text('broken', '{bad')
        self.write_meta('empty-list', [])
        self.write_meta('null-meta', None)

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_traceback(result)
        self.assertIn('还没有创建任何前任 Skill。', result.stdout)
        self.assertNotIn('共 ', result.stdout)
        self.assertIn('JSON 格式损坏', result.stderr)
        self.assertEqual(result.stderr.count('内容不是 JSON 对象'), 2)
        self.assertNotIn('/broken', result.stdout)
        self.assertNotIn('/empty-list', result.stdout)
        self.assertNotIn('/null-meta', result.stdout)

    def test_list_ignores_stray_files_and_dirs_without_meta(self):
        (self.base / 'notes.txt').write_text('hello', encoding='utf-8')
        (self.base / 'meta.json').write_text('{bad', encoding='utf-8')
        (self.base / 'empty-skill').mkdir()
        self.write_meta('xiaoming', {
            'name': '小明',
            'version': 'v1',
            'updated_at': '2024-06-01',
        })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('共 1 个前任 Skill', result.stdout)
        self.assertIn('  /xiaoming  —  小明', result.stdout)
        self.assertNotIn('/notes.txt', result.stdout)
        self.assertNotIn('/empty-skill', result.stdout)
        self.assertNotIn('/meta.json', result.stdout)

    def test_list_output_is_sorted_by_slug(self):
        for slug in ('c-skill', 'a-skill', 'b-skill'):
            self.write_meta(slug, {
                'name': slug,
                'version': 'v1',
                'updated_at': '2024-01-01',
            })

        result = self.run_writer('--action', 'list', '--base-dir', str(self.base))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        out = result.stdout
        self.assertLess(out.index('/a-skill'), out.index('/b-skill'))
        self.assertLess(out.index('/b-skill'), out.index('/c-skill'))

    def test_list_sorts_even_if_listdir_is_reversed(self):
        self.write_meta('b-person', {
            'name': '乙',
            'version': 'v1',
            'updated_at': '2024-02-02',
        })
        self.write_meta('a-person', {
            'name': '甲',
            'version': 'v1',
            'updated_at': '2024-01-01',
        })
        module = load_skill_writer()
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(module.os, 'listdir', return_value=['b-person', 'a-person']):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                module.list_skills(str(self.base))
        out = stdout.getvalue()
        self.assertLess(out.index('/a-person'), out.index('/b-person'))
        self.assertEqual(stderr.getvalue(), '')
        self.assertIn('共 2 个前任 Skill', out)

    def test_init_creates_skill_directories(self):
        base = self.base / 'new-exes'
        result = self.run_writer(
            '--action', 'init', '--base-dir', str(base), '--slug', 'xiaoming',
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn(str(base / 'xiaoming'), result.stdout)
        self.assertIn('已初始化目录', result.stdout)
        for rel in (
            'versions',
            'memories/chats',
            'memories/photos',
            'memories/social',
        ):
            self.assertTrue((base / 'xiaoming' / rel).is_dir(), rel)
        self.assertFalse((base / 'xiaoming' / 'meta.json').exists())

        again = self.run_writer(
            '--action', 'init', '--base-dir', str(base), '--slug', 'xiaoming',
        )
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertTrue((base / 'xiaoming' / 'versions').is_dir())

    def test_init_requires_slug(self):
        result = self.run_writer('--action', 'init', '--base-dir', str(self.base))
        self.assertEqual(result.returncode, 1)
        self.assertIn('init 需要 --slug', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_init_then_list_without_meta_is_empty(self):
        init = self.run_writer(
            '--action', 'init', '--base-dir', str(self.base), '--slug', 'xiaoming',
        )
        self.assertEqual(init.returncode, 0, init.stderr)
        listed = self.run_writer('--action', 'list', '--base-dir', str(self.base))
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(listed.stderr, '')
        self.assertIn('还没有创建任何前任 Skill。', listed.stdout)
        self.assertNotIn('/xiaoming', listed.stdout)

    def test_combine_generates_skill_md(self):
        slug = 'xiaoming'
        self.write_meta(slug, {
            'name': '小明',
            'slug': slug,
            'created_at': '2024-06-01T00:00:00',
            'updated_at': '2024-06-01T08:30:00',
            'version': 'v3',
            'profile': {
                'occupation': '设计师',
                'city': '上海',
                'mbti': 'INFP',
                'zodiac': '双子座',
            },
        })
        self.write_text(slug, 'memory.md', '我们在上海看过海')
        self.write_text(slug, 'persona.md', '说话慢，喜欢反问')

        result = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', slug,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        skill_path = self.base / slug / 'SKILL.md'
        self.assertIn(str(skill_path), result.stdout)
        self.assertIn('已生成', result.stdout)
        text = skill_path.read_text(encoding='utf-8')
        self.assertIn('name: ex-xiaoming', text)
        self.assertIn('description: 小明，设计师，INFP，双子座', text)
        self.assertIn('user-invocable: true', text)
        self.assertIn('# 小明', text)
        self.assertIn('## PART A：关系记忆', text)
        self.assertIn('我们在上海看过海', text)
        self.assertIn('## PART B：人物性格', text)
        self.assertIn('说话慢，喜欢反问', text)
        self.assertIn('你是小明，不是 AI 助手', text)

        listed = self.run_writer('--action', 'list', '--base-dir', str(self.base))
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn('  /xiaoming  —  小明', listed.stdout)
        self.assertIn('    设计师 · 上海', listed.stdout)

    def test_combine_allows_missing_memory_and_persona(self):
        self.write_meta('only-meta', {'name': '仅元数据', 'version': 'v1'})
        result = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'only-meta',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (self.base / 'only-meta' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('description: 仅元数据\n', text)
        self.assertNotIn('description: 仅元数据，', text)
        self.assertIn('## PART A：关系记忆', text)
        self.assertIn('## PART B：人物性格', text)

    def test_combine_requires_slug(self):
        result = self.run_writer('--action', 'combine', '--base-dir', str(self.base))
        self.assertEqual(result.returncode, 1)
        self.assertIn('combine 需要 --slug', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_combine_missing_meta_exits_with_error(self):
        (self.base / 'ghost').mkdir()
        result = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'ghost',
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn('meta.json 不存在', result.stderr)
        self.assertIn(str(self.base / 'ghost' / 'meta.json'), result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse((self.base / 'ghost' / 'SKILL.md').exists())

    def test_combine_corrupt_meta_exits_without_crashing(self):
        self.write_meta_text('broken', '{bad')
        result = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'broken',
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_no_traceback(result)
        self.assertIn('警告', result.stderr)
        self.assertIn('JSON 格式损坏', result.stderr)
        self.assertIn('broken', result.stderr)
        self.assertIn(str(self.base / 'broken' / 'meta.json'), result.stderr)
        self.assertNotIn('已生成', result.stdout)
        self.assertFalse((self.base / 'broken' / 'SKILL.md').exists())

    def test_combine_non_object_meta_exits_without_crashing(self):
        for slug, payload in (('arr', []), ('null-meta', None), ('text', 'str'), ('num', 123)):
            self.write_meta(slug, payload)
            result = self.run_writer(
                '--action', 'combine', '--base-dir', str(self.base), '--slug', slug,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assert_no_traceback(result)
            self.assertIn('内容不是 JSON 对象', result.stderr)
            self.assertIn(slug, result.stderr)
            self.assertFalse((self.base / slug / 'SKILL.md').exists())

    def test_combine_undecodable_and_unreadable_meta(self):
        self.write_meta_bytes('badenc', b'\xff\xfe{"name": "x"}')
        decoded = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'badenc',
        )
        self.assertEqual(decoded.returncode, 1, decoded.stderr)
        self.assert_no_traceback(decoded)
        self.assertIn('文件编码无法识别', decoded.stderr)
        self.assertIn('badenc', decoded.stderr)
        self.assertFalse((self.base / 'badenc' / 'SKILL.md').exists())

        self.write_meta_directory('dirmeta')
        unreadable = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'dirmeta',
        )
        self.assertEqual(unreadable.returncode, 1, unreadable.stderr)
        self.assert_no_traceback(unreadable)
        self.assertIn('读取失败', unreadable.stderr)
        self.assertIn('dirmeta', unreadable.stderr)
        self.assertFalse((self.base / 'dirmeta' / 'SKILL.md').exists())

    def test_combine_tolerates_non_string_fields(self):
        self.write_meta('nums', {
            'name': 5,
            'profile': {'occupation': 9, 'mbti': None, 'zodiac': '白羊座'},
        })
        self.write_text('nums', 'memory.md', '记忆正文')
        self.write_text('nums', 'persona.md', '性格正文')
        result = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'nums',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_traceback(result)
        text = (self.base / 'nums' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('description: 5，9，白羊座', text)
        self.assertIn('# 5', text)
        self.assertIn('记忆正文', text)
        self.assertIn('性格正文', text)
        self.assertIn('你是5，不是 AI 助手', text)

        self.write_meta('noname', {'name': None, 'profile': {'occupation': '设计师'}})
        named = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'noname',
        )
        self.assertEqual(named.returncode, 0, named.stderr)
        named_text = (self.base / 'noname' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('description: noname，设计师', named_text)
        self.assertIn('# noname', named_text)

        self.write_meta('bad-profile', {'name': '小明', 'profile': None})
        profile = self.run_writer(
            '--action', 'combine', '--base-dir', str(self.base), '--slug', 'bad-profile',
        )
        self.assertEqual(profile.returncode, 0, profile.stderr)
        profile_text = (self.base / 'bad-profile' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('description: 小明\n', profile_text)
        self.assertNotIn('description: 小明，', profile_text)


class SkillWriterHelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_skill_writer()

    def test_format_updated_at_and_as_str(self):
        fmt = self.mod._format_updated_at
        as_str = self.mod._as_str
        self.assertEqual(fmt(None), '?')
        self.assertEqual(fmt(''), '')
        self.assertEqual(fmt(12345), '12345')
        self.assertEqual(fmt('2024-06-01'), '2024-06-01')
        self.assertEqual(fmt('2024-06-011'), '2024-06-01')
        self.assertEqual(fmt('2024-06-01T08:30:00'), '2024-06-01')
        self.assertEqual(fmt(1234567890123), '1234567890')
        self.assertEqual(as_str(None, 'slug'), 'slug')
        self.assertEqual(as_str(7, '?'), '7')
        self.assertEqual(as_str('', '?'), '')
        self.assertEqual(as_str('v1', '?'), 'v1')

    def test_profile_and_join_fields(self):
        self.assertEqual(self.mod._profile_dict({}), {})
        self.assertEqual(self.mod._profile_dict({'profile': None}), {})
        self.assertEqual(self.mod._profile_dict({'profile': []}), {})
        self.assertEqual(self.mod._profile_dict({'profile': 'x'}), {})
        self.assertEqual(
            self.mod._profile_dict({'profile': {'city': '上海'}}),
            {'city': '上海'},
        )
        self.assertEqual(
            self.mod._join_fields(
                {'occupation': 3, 'city': '', 'mbti': None, 'zodiac': '白羊座'},
                ('occupation', 'city', 'mbti', 'zodiac'),
                '，',
            ),
            '3，白羊座',
        )
        self.assertEqual(self.mod._join_fields({}, ('occupation', 'city'), ' · '), '')

    def test_load_meta_reports_each_failure(self):
        mod = self.mod
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def capture(slug):
                err = io.StringIO()
                with redirect_stderr(err):
                    meta = mod._load_meta(str(base / slug / 'meta.json'), slug)
                return meta, err.getvalue()

            broken = base / 'broken'
            broken.mkdir()
            (broken / 'meta.json').write_text('{bad', encoding='utf-8')
            meta, err = capture('broken')
            self.assertIsNone(meta)
            self.assertIn('JSON 格式损坏', err)
            self.assertIn('broken', err)

            for slug, payload in (
                ('arr', []),
                ('nulls', None),
                ('text', 'str'),
                ('num', 123),
            ):
                skill = base / slug
                skill.mkdir()
                (skill / 'meta.json').write_text(
                    json.dumps(payload), encoding='utf-8',
                )
                meta, err = capture(slug)
                self.assertIsNone(meta)
                self.assertIn('内容不是 JSON 对象', err)
                self.assertIn(slug, err)

            badenc = base / 'badenc'
            badenc.mkdir()
            (badenc / 'meta.json').write_bytes(b'\xff{"name": "x"}')
            meta, err = capture('badenc')
            self.assertIsNone(meta)
            self.assertIn('文件编码无法识别', err)

            (base / 'dirmeta' / 'meta.json').mkdir(parents=True)
            meta, err = capture('dirmeta')
            self.assertIsNone(meta)
            self.assertIn('读取失败', err)

            ok = base / 'ok'
            ok.mkdir()
            (ok / 'meta.json').write_text(
                json.dumps({'name': '小明', 'version': 'v1'}),
                encoding='utf-8',
            )
            meta, err = capture('ok')
            self.assertEqual(meta, {'name': '小明', 'version': 'v1'})
            self.assertEqual(err, '')


if __name__ == '__main__':
    unittest.main()
