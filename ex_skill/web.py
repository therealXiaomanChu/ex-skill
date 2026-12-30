"""Run the optional, loopback-only UI with python -m ex_skill.web."""

import argparse

from .errors import ExSkillError


def main():
    parser = argparse.ArgumentParser(description="ex-skill 本地网页，仅供此电脑访问")
    parser.add_argument("--base-dir", default="./exes", help="当前项目的角色目录，默认 ./exes")
    parser.add_argument("--port", type=int, default=0, help="本机端口，默认自动分配")
    parser.add_argument("--no-browser", action="store_true", help="仅输出地址，不自动打开浏览器")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("请输入 0–65535 之间的端口。")
    try:
        from .web_server import launch
        launch(args.base_dir, port=args.port, open_browser=not args.no_browser)
    except ModuleNotFoundError as exc:
        if exc.name not in ("uvicorn", "fastapi", "starlette"):
            raise
        parser.error("本地界面需要 FastAPI 和 Uvicorn。可用 python -m pip install fastapi uvicorn 安装。")
    except ExSkillError as exc:
        parser.error(str(exc))
    except OSError:
        parser.error("无法启动本机服务，请检查端口和目录权限。")


if __name__ == "__main__":
    main()
