"""Interactive, terminal-only front end to the shared local workflows."""

import argparse
import getpass
import os
import sys
import unicodedata
import warnings
from urllib.parse import urlsplit

from .core import Conversation, Creation, HISTORY_PAIRS, MODES
from .errors import ExSkillError
from .provider import Provider
from .sources import read_source
from .storage import Store


KEYS = {
    "openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY",
    "qwen": "DASHSCOPE_API_KEY", "glm": "ZHIPUAI_API_KEY",
    "gemini": "GEMINI_API_KEY", "mistral": "MISTRAL_API_KEY",
    "custom": "EX_SKILL_API_KEY",
}


def _display(value):
    # Never interpret terminal control sequences or direction overrides from files.
    return "".join(ch if ch in "\n\t" or unicodedata.category(ch) not in {"Cc", "Cs", "Cf"}
                   else ascii(ch)[1:-1] for ch in str(value))


def _confirm(message):
    return input(message + " [y/N] ").strip().casefold() in {"y", "yes", "是", "确认"}


def _parser():
    dirs = argparse.ArgumentParser(add_help=False)
    dirs.add_argument("--base-dir", default=argparse.SUPPRESS, help="档案根目录，默认当前项目的 ./exes")
    parser = argparse.ArgumentParser(
        parents=[dirs],
        prog="python -m ex_skill",
        description="ex-skill 2.0 · 本地创建和使用兼容原 Skill 的角色档案",
        epilog="示例：python -m ex_skill create demo --name 小满 --provider deepseek",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", parents=[dirs], help="只读列出本地档案")
    model = argparse.ArgumentParser(add_help=False)
    model.add_argument("slug", help="档案代号，如 xiaoman")
    model.add_argument("--provider", choices=[*KEYS, "ollama"],
                       help="选择服务商。密钥从对应环境变量或终端隐藏输入读取。")
    model.add_argument("--model", default="", help="覆盖默认模型名，custom 必填")
    model.add_argument("--base-url", default="", help="兼容接口的基础地址，custom 必填")
    model.add_argument("--preview", action="store_true", help="仅在本机预览，不读密钥、不发送、不保存")
    new = commands.add_parser("create", parents=[dirs, model], help="导入材料、预览、生成并确认新角色")
    new.add_argument("--name", help="显示昵称，默认使用代号")
    new.add_argument("--source", choices=["notes", "wechat", "qq"], default="notes",
                     help="人工节选笔记或聊天导出，默认 notes")
    new.add_argument("--file", help="本机输入文件，省略时交互录入笔记")
    new.add_argument("--target", default="", help="微信或 QQ 导出中对方的完整名称")
    chat = commands.add_parser("chat", parents=[dirs, model], help="开启不写入档案的模拟会话")
    chat.add_argument("--mode", choices=MODES, default="full", help="完整角色、仅记忆或仅性格")
    return parser


def _provider(args):
    if not args.provider:
        raise ExSkillError("请用 --provider 选择模型服务，或加 --preview 仅预览。")
    key = ""
    env = KEYS.get(args.provider)
    if env:
        try:
            local = (args.provider == "custom" and urlsplit(args.base_url).hostname in
                     ("localhost", "127.0.0.1", "::1"))
        except ValueError:
            raise ExSkillError("模型服务地址格式有误。") from None
        key = os.environ.get(env, "")
        if not key and not local:
            if not sys.stdin.isatty():
                raise ExSkillError(f"请在自己的终端配置 {env}。")
            # getpass would otherwise fall back to echoing a key on some terminals.
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                try:
                    key = getpass.getpass(f"{args.provider} API Key（不保存）：")
                except getpass.GetPassWarning:
                    raise ExSkillError(f"无法隐藏输入，请使用 {env}。") from None
    return Provider(args.provider, api_key=key, model=args.model, base_url=args.base_url)


def _connection(args):
    client = _provider(args)
    print(f"服务地址：{_display(client.base_url)}  模型：{_display(client.model)}")
    print("服务商会收到下列预览中的资料和提示词，云端调用可能计费。仅使用有权分享的材料。")
    return client


def _material(args):
    if args.source != "notes":
        if not args.file or not args.target.strip():
            raise ExSkillError("导入聊天记录需要 --file 及 --target。")
        print("仅选取前 50 条匹配样本。请核对同名联系人和样本归属。")
    elif args.target:
        raise ExSkillError("notes 会使用所选文件的全文。筛选联系人请指定 --source wechat 或 qq。")
    if args.file:
        return read_source(args.file, args.source, args.target)
    print("输入经过筛选的回忆或性格描述，单独一行输入 . 结束。")
    lines = []
    while True:
        line = input()
        if line == ".":
            return "\n".join(lines)
        lines.append(line)


def _create(store, args):
    store.check_new(args.slug)
    request = Creation((args.name or args.slug).strip(), _material(args))
    client = None if args.preview else _connection(args)
    print("待发送的个人资料：\n" + _display(request.preview()))
    if not client or not _confirm("允许向以上服务发送这份资料并生成一次草稿吗？"):
        print("未发送，未保存。")
        return
    draft = request.generate(client, confirmed=True)
    print("\n关系记忆\n" + _display(draft.memory))
    print("\n人物画像\n" + _display(draft.persona))
    print("\n本地保存位置：" + _display(store.base_dir / args.slug))
    print("保存前请检查生成内容及项目的 .gitignore，避免将个人档案上传。")
    if not _confirm("确认保存新档案吗？"):
        print("未保存。")
        return
    draft.save(store, args.slug, request.name, confirmed=True)
    print("已保存，可用原 Skill 工具读取。")


def _chat(store, args):
    profile = store.read(args.slug)
    for issue in profile["issues"]:
        print(_display(issue), file=sys.stderr)
    session = Conversation(profile, args.mode)
    client = None if args.preview else _connection(args)
    print("本次 AI 模拟所用档案：\n" + _display(session.preview))
    print(f"每次请求会发送上述内容、新消息及最近 {HISTORY_PAIRS} 轮对话。本程序不保存会话。")
    if not client or not _confirm("允许本次会话向以上服务发送这些内容吗？"):
        print("未启动会话。")
        return
    print("输入 /reset 清空本地会话上下文，/quit 退出。")
    while True:
        message = input("你 > ").strip()
        if message in ("/quit", "/exit"):
            return
        if message == "/reset":
            session.reset()
            print("已清空本地会话上下文。")
        elif message:
            print("模拟 > " + _display(session.reply(client, message, confirmed=True)))


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        store = Store(getattr(args, "base_dir", "./exes"))
        if args.command == "list":
            rows = store.list()
            if not rows:
                print("此目录没有角色档案。")
            for row in rows:
                print(_display(" · ".join([row["slug"], row["name"] or "未命名",
                                           row["version"] or "未标版本", *row["issues"]])))
        elif args.command == "create":
            _create(store, args)
        else:
            _chat(store, args)
    except ExSkillError as exc:
        print("操作中止：" + _display(exc), file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\n已退出。", file=sys.stderr)
        return 130
    except (OSError, UnicodeError, RuntimeError):
        print("操作中止，请检查终端编码、路径和文件权限。", file=sys.stderr)
        return 1
    return 0
