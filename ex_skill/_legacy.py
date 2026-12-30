"""Resolve bundled legacy scripts independently of any installed 'tools' package."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

from .errors import ExSkillError


def _load(name):
    path = Path(__file__).resolve().parents[1] / "tools" / (name + ".py")
    spec = spec_from_file_location(__name__ + "." + name, path)
    module = module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ImportError, OSError):
        raise ExSkillError(f"无法加载随 Skill 安装的工具 {name}，请检查安装目录。") from None
    return module


if getattr(sys, "frozen", False):
    # A packaged executable's import table contains the original tools directly.
    from tools import photo_analyzer, qq_parser, skill_writer, social_parser, wechat_parser
else:
    photo_analyzer = _load("photo_analyzer")
    qq_parser = _load("qq_parser")
    skill_writer = _load("skill_writer")
    social_parser = _load("social_parser")
    wechat_parser = _load("wechat_parser")
