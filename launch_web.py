"""Prepare an isolated Web environment and run the project's local server."""

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
ISOLATED = ["-I", "-B", "-X", "utf8"]
BROKEN = ("venv 目录无法作为独立的 Python 3.10+ 环境使用。请关闭程序，"
          "将它移到别处备份，再启动以重建环境。")
WEB_FILES = (
    "requirements-web.txt", "ex_skill/web.py", "ex_skill/web_server.py", "ex_skill/web_api.py",
    "ex_skill/static/index.html", "ex_skill/static/app.js", "ex_skill/static/style.css",
    "ex_skill/static/i18n.js", "ex_skill/web_i18n.py", "ex_skill/web_messages.json",
    "ex_skill/__init__.py", "ex_skill/_legacy.py", "ex_skill/core.py", "ex_skill/errors.py",
    "ex_skill/intake.py", "ex_skill/provider.py", "ex_skill/sources.py", "ex_skill/storage.py",
    "ex_skill/web_avatars.py", "ex_skill/web_backgrounds.py", "ex_skill/web_contacts.py",
    "ex_skill/web_history.py", "ex_skill/web_materials.py", "ex_skill/web_people.py",
    "ex_skill/web_profiles.py", "ex_skill/web_settings.py",
    "tools/photo_analyzer.py", "tools/skill_writer.py",
    "tools/qq_parser.py", "tools/wechat_parser.py", "tools/social_parser.py",
    "prompts/memory_analyzer.md", "prompts/persona_analyzer.md",
    "prompts/memory_builder.md", "prompts/persona_builder.md",
)

# Run in the target interpreter, without importing the application or any
# credential backend. samefile also handles alternate Windows path spellings.
PROBE = """\
from importlib import import_module
from importlib.util import find_spec
import json, sys
from pathlib import Path
if sys.version_info < (3, 10):
    sys.exit(2)
if '--host' not in sys.argv:
    if sys.prefix == sys.base_prefix or not Path(sys.prefix).samefile(Path.cwd() / 'venv'):
        sys.exit(2)
missing = []
for name, module in [('fastapi', 'fastapi'), ('uvicorn', 'uvicorn'),
                     ('Pillow', 'PIL.Image'), ('pypdf', 'pypdf')]:
    try:
        import_module(module)
    except (ImportError, OSError):
        missing.append(name)
print(json.dumps(dict(python=sys.version.split()[0], missing=missing,
                      pip=find_spec('pip') is not None, keyring=find_spec('keyring') is not None)))
"""


def default_base(root):
    # Installed Skills keep their archives in the enclosing project.
    if root.parts[-3:] == (".claude", "skills", "create-ex"):
        return root.parents[2] / "exes"
    if root.parts[-4:] == (".openclaw", "workspace", "skills", "create-ex"):
        return root.parents[1] / "exes"
    return root / "exes"


def _venv_python(root):
    env = root / "venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not os.path.lexists(env):
        return None
    info = env.lstat()
    if (not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (env / "pyvenv.cfg").is_file() or not python.is_file()):
        raise RuntimeError(BROKEN)
    return str(python)


def _probe(root, python):
    command = [python or sys.executable, *ISOLATED, "-c", PROBE]
    if not python:
        command.append("--host")
    result = subprocess.run(command, cwd=root, stdout=subprocess.PIPE, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(BROKEN)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise RuntimeError(BROKEN) from None


def check_installation(root):
    missing = [path for path in WEB_FILES if not (root / path).is_file()]
    print("缺少项目文件：" + "、".join(missing) if missing else "网页、工具与模板文件齐全。")
    python = _venv_python(root)
    if not python:
        print("尚未创建 venv。以下仅显示当前 Python 的状态，正常启动时会创建独立环境。")
    status = _probe(root, python)
    print(("独立环境" if python else "当前环境") + " Python " + status["python"])
    print("pip 已安装。" if status["pip"] else "缺少 pip。正常启动时会尝试在 venv 内修复。")
    print("缺少依赖：" + "、".join(status["missing"]) if status["missing"] else "网页依赖齐全。")
    print("可选组件 keyring 已安装。" if status["keyring"] else "可选组件 keyring 未安装，不影响启动。")
    if missing or not python or not status["pip"] or status["missing"]:
        print("尚未就绪。本次未安装依赖或启动网页。")
        return 1
    return 0


def prepare(root):
    python = _venv_python(root)
    if not python:
        print("正在创建本地 Python 环境…", flush=True)
        subprocess.run([sys.executable, *ISOLATED, "-m", "venv", str(root / "venv")], cwd=root, check=True)
        python = _venv_python(root)
        if not python:
            raise RuntimeError(BROKEN)

    status = _probe(root, python)
    command = [python, *ISOLATED]
    if not status["pip"]:
        print("正在使用 Python 自带的安装包修复本地 pip…", flush=True)
        try:
            subprocess.run([*command, "-m", "ensurepip", "--upgrade"], cwd=root, check=True)
        except subprocess.CalledProcessError:
            raise RuntimeError("无法修复 pip，请安装与 Python 版本匹配的 venv 组件后重试。") from None
    if status["missing"]:
        print("正在联网安装网页依赖，首次启动可能需要几分钟…", flush=True)
        pip = [*command, "-m", "pip", "--require-virtualenv", "--disable-pip-version-check",
               "--no-input", "install"]
        subprocess.run([*pip, "-r", str(root / "requirements-web.txt")], cwd=root, check=True)
        # An unavailable optional package should neither block startup nor
        # cause another internet request every time the user opens the UI.
        if subprocess.run([*pip, "keyring>=25,<27"], cwd=root).returncode:
            print("可选组件 keyring 未安装，仍可使用网页。请勿勾选记住密钥。", file=sys.stderr)
    return python


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description="启动 ex-skill 本地网页")
    parser.add_argument("--check", action="store_true", help="仅离线检查本地文件和依赖，不安装、不启动网页")
    parser.add_argument("--base-dir", type=Path, help="已有项目的 exes 目录")
    parser.add_argument("--no-browser", action="store_true", help="仅打印地址，不自动打开浏览器")
    parser.add_argument("--port", type=int, default=0, help="本机端口，默认自动分配")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 10):
        parser.error("请先安装 Python 3.10 或更高版本。")
    if not 0 <= args.port <= 65535:
        parser.error("请输入 0–65535 之间的端口。")
    try:
        if args.check:
            return check_installation(root)
        base = args.base_dir.expanduser().absolute() if args.base_dir else default_base(root)
        python = prepare(root)
        # -I would hide the local package. -E -s ignores environment overrides
        # and user packages but keeps the explicitly selected working directory.
        command = [python, "-E", "-s", "-B", "-X", "utf8", "-m", "ex_skill.web",
                   "--base-dir", str(base), "--port", str(args.port)]
        if args.no_browser:
            command.append("--no-browser")
        return subprocess.run(command, cwd=root).returncode
    except KeyboardInterrupt:
        return 0
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
    except (OSError, subprocess.CalledProcessError):
        print("启动失败。请检查目录写入权限、Python venv 组件和首次安装所需的网络。"
              "可参考 START_HERE.md。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
