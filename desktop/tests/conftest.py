"""测试夹具：启动本地演示服务器，提供两个演示书源。"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import demo_server  # noqa: E402


def make_demo_sources(base: str, *, retries: int = 2, timeout: float = 5.0, delay: float = 0.0) -> list[dict]:
    srcs = json.loads((ROOT / "examples" / "demo_sources.json").read_text(encoding="utf-8"))
    for s in srcs:
        s["baseUrl"] = base
        s["request"]["retries"] = retries
        s["request"]["timeout"] = timeout
        s["request"]["delay"] = delay
    return srcs


@pytest.fixture()
def demo():
    demo_server.reset_flaky()
    srv, base, th = demo_server.start_background(0)
    try:
        yield base
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture()
def sources(demo):
    return make_demo_sources(demo)