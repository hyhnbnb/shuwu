#!/usr/bin/env python
"""书屋 —— 桌面电子书下载器入口。

用法：
    python main.py              启动图形界面
    python main.py --demo-server [端口]   仅启动本地演示书源服务器（exe 也支持）
数据目录默认为 %APPDATA%/ShuWuBooks（可用环境变量 SHUWU_BOOKS_HOME 覆盖）。
"""

from __future__ import annotations

import os
import sys
import traceback


def _run_demo_server(argv: list[str]) -> None:
    """在独立进程里运行本地演示服务器（打包成 exe 后由自身带参数启动）。"""
    if not getattr(sys, "frozen", False):
        tools = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
        if tools not in sys.path:
            sys.path.insert(0, tools)
    port = os.environ.get("DEMO_PORT", "8765")
    for a in argv:
        if a.isdigit():
            port = a
            break
    import demo_server  # noqa: E402  （顶层 tools/demo_server.py，打包时作为隐藏导入）

    sys.argv = [sys.argv[0], str(port)]
    demo_server.main()


def main() -> None:
    if "--demo-server" in sys.argv:
        idx = sys.argv.index("--demo-server")
        _run_demo_server(sys.argv[idx + 1:])
        return
    if not getattr(sys, "frozen", False):
        root = os.path.dirname(os.path.abspath(__file__))
        if root not in sys.path:
            sys.path.insert(0, root)
    if sys.version_info < (3, 10):
        print("书屋需要 Python 3.10 或更高版本。")
        sys.exit(1)
    try:
        from ebook_downloader.ui.app import run

        run()
    except Exception:
        traceback.print_exc()
        try:
            import tkinter.messagebox as mb

            mb.showerror("书屋 启动失败", "启动时出现错误：\n\n" + traceback.format_exc())
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()