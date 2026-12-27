#!/usr/bin/env python
"""把「书屋」打包成单文件 Windows exe（PyInstaller）。

用法：
    python tools/build_exe.py
产物：
    dist/书屋.exe

说明：
  * 单文件（--onefile）、无控制台窗口（--windowed）；
  * 把 examples/（示例书源）和 assets/app.ico（窗口/程序图标）打进包里；
  * tools/demo_server.py 作为隐藏模块打进包里，exe 用 `--demo-server [端口]` 启动演示服务；
  * 排除本机环境里与本应用无关的大库，减小体积。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "书屋"
VERSION = "1.10.0"
SEP = os.pathsep


def _q(s: str) -> str:
    """生成纯 ASCII 的 Python 字符串字面量（避免版本信息文件编码问题）。"""
    return json.dumps(s, ensure_ascii=True)


def write_version_file(path: Path) -> None:
    strings = [
        ("CompanyName", "书屋"),
        ("FileDescription", "书屋 · 桌面电子书下载器"),
        ("FileVersion", VERSION),
        ("InternalName", "ShuWuBooks"),
        ("LegalCopyright", "© 书屋"),
        ("OriginalFilename", f"{APP_NAME}.exe"),
        ("ProductName", "书屋"),
        ("ProductVersion", VERSION),
    ]
    table = ", ".join(f"StringStruct({_q(k)}, {_q(v)})" for k, v in strings)
    text = (
        "# UTF-8\n"
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(filevers=(1, 0, 0, 0), prodvers=(1, 0, 0, 0), mask=0x3f, flags=0x0,\n"
        "                   OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        "  kids=[\n"
        f"    StringFileInfo([StringTable('080404b0', [{table}])]),\n"
        "    VarFileInfo([VarStruct('Translation', [2052, 1200])]),\n"
        "  ],\n"
        ")\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    icon = ROOT / "assets" / "app.ico"
    if not icon.exists():
        subprocess.check_call([sys.executable, str(ROOT / "tools" / "make_icon.py")])

    build_dir = ROOT / "build" / "pyinstaller"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    version_file = build_dir / "version_info.txt"
    write_version_file(version_file)

    excludes = [
        "numpy", "matplotlib", "pandas", "cv2", "scipy", "sklearn", "sympy",
        "duckdb", "openpyxl", "xlsxwriter", "pptx", "docx", "pdfplumber", "pypdf",
        "pypdfium2", "reportlab", "IPython", "jupyter", "PyQt5", "PyQt6", "PySide2",
        "PySide6", "wx", "pytest", "_pytest",
    ]
    args = [
        str(ROOT / "main.py"),
        "--name", APP_NAME,
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        f"--icon={icon}",
        f"--version-file={version_file}",
        f"--paths={ROOT / 'tools'}",
        "--hidden-import=demo_server",
        "--collect-submodules=anyio",
        "--collect-submodules=httpcore",
        "--collect-submodules=httpx",
        "--collect-submodules=charset_normalizer",
        f"--add-data={ROOT / 'examples'}{SEP}examples",
        f"--add-data={icon}{SEP}assets",
        f"--distpath={ROOT / 'dist'}",
        f"--workpath={build_dir}",
        f"--specpath={build_dir}",
    ]
    for m in excludes:
        args.append(f"--exclude-module={m}")

    print("[build] PyInstaller", " ".join(args[:6]), "...")
    r = subprocess.run([sys.executable, "-m", "PyInstaller", *args])
    if r.returncode != 0:
        print("[build] 失败")
        return r.returncode
    exe = ROOT / "dist" / f"{APP_NAME}.exe"
    if not exe.exists():
        print("[build] 未找到产物：", exe)
        return 1
    print(f"[build] 完成：{exe}  ({exe.stat().st_size / 1024 / 1024:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())