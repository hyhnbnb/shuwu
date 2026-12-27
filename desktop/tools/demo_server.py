#!/usr/bin/env python
"""书屋 · 本地演示服务器（仅监听 127.0.0.1）。

提供一套原生的演示书库（虚构公版风格示例书），同时暴露两类接口：
  * JSON 接口  /api/search  /api/book/<id>  /api/book/<id>/chapter/<n>
  * HTML 站点  /html/search /html/book/<id>.html /html/book/<id>/toc.html /html/book/<id>/chapter/<n>.html

用于离线演示与自动化测试“搜索 → 详情 → 目录 → 正文 → 下载”的完整流程。
另外故意内置了异常场景（便于验证容错）：
  * 搜索关键词为 timeout / error500 / badjson / 403 / empty 时的异常响应
  * 《山城旧事》第 5 章（下标 4）前两次请求返回 500，之后成功（验证自动重试）
  * 《山城旧事》第 8 章（下标 7）始终返回 503（验证失败记录 / 重试 / 跳过并完成）

用法： python tools/demo_server.py [端口]
"""

from __future__ import annotations

import io
import json
import os
import random
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("DEMO_PORT", "8765"))

# ---------------------------------------------------------------------------
# 演示书库
# ---------------------------------------------------------------------------

BOOKS = [
    {
        "id": 1, "title": "星海拾遗", "author": "林见鹿", "status": "完结", "words": "3.6 万字",
        "intro": "海边小镇的灯塔看守人，在潮水退去后捡到一只刻着陌生星图的玻璃瓶。循着瓶子里的航线，她驶向了一座只在夜里浮出海面的岛屿。",
        "chapters": ["第一章 潮声", "第二章 灯塔", "第三章 漂流瓶", "第四章 星图", "第五章 回声", "第六章 归港"],
        "pool": [
            "潮水在凌晨四点退到最远的地方，露出一条通向礁石的、湿漉漉的石子路。",
            "灯塔的光每隔十二秒扫过一次海面，像一根安静的手指，把黑夜轻轻翻过去一页。",
            "她把手电咬在嘴里，蹲下身，看见沙里埋着一只瓶子，瓶塞上缠着褪色的蓝线。",
            "远处有船鸣了一声笛，声音被雾吞掉一半，剩下的那一半落在她的肩上。",
            "玻璃瓶里卷着一张薄纸，纸上的墨迹没有化开，画着七颗连成弧线的星。",
            "老人说，这片海每年只肯让人看见一次它藏起来的东西。",
            "风从岛的方向吹来，带着一点铁锈味，还有说不清的、刚刚割过的青草气息。",
            "她把星图摊在膝头，用铅笔在空白处描了一遍，又在最南端画了一个小小的问号。",
            "夜里的海不吵，只有浪尖偶尔碰到船舷，发出像翻书一样的轻响。",
            "天亮之前，海面浮起一层奶白色的雾，岛就从雾里慢慢长出轮廓来。",
        ],
    },
    {
        "id": 2, "title": "山城旧事", "author": "顾南舟", "status": "完结", "words": "5.2 万字",
        "intro": "一条上坡又下坡的老街，一间总有人在喝茶的铺子。三代人的日子叠在石阶上，被雨水一遍遍读旧。",
        "chapters": ["第一章 石阶", "第二章 茶馆", "第三章 雨巷", "第四章 老厂", "第五章 渡口", "第六章 灯会", "第七章 远行", "第八章 重逢"],
        "pool": [
            "石阶一共一百零八级，走到第三十级的时候，能闻到茶馆里蒸笼揭盖的白气。",
            "老街的早晨是从一把竹扫帚开始的，刷刷地扫过青石板，把昨夜落下的叶子赶到墙角。",
            "茶馆的伙计习惯把搪瓷杯在桌沿上磕两下，声音清脆，像给一天的开场敲了个板。",
            "雨落在瓦檐上，顺着滴水线串成一条条亮闪闪的帘子，帘子后面有人在喊孩子回家吃饭。",
            "老厂的烟囱不冒烟很多年了，墙上的标语却还在，红漆剥落得像一封没写完的信。",
            "渡船靠岸的时候会先响一声短笛，然后慢慢地、像一位老人弯腰那样贴上码头。",
            "灯会那晚，整条街的灯笼都换成了新的，红光落在每个人的脸上，把皱纹也照得温柔。",
            "他背着一只洗得发白的帆布包站在巷口，忽然发现自己记得每一块石板的缺口。",
            "有人搬走了，有人又搬回来，老街什么也不问，只在原地把日子一天天地过下去。",
            "很多年以后他才明白，所谓故乡，就是一条你闭着眼睛也能走完的下坡路。",
        ],
    },
    {
        "id": 3, "title": "量子花园", "author": "白露", "status": "连载", "words": "2.1 万字",
        "intro": "一位植物学家在温室里种下了一粒“同时发芽与不发芽”的种子。从那天起，她的花园开始按照另一套规则生长。",
        "chapters": ["第一章 种子", "第二章 叠加", "第三章 观测", "第四章 纠缠", "第五章 花开"],
        "pool": [
            "温室的门一推开，一股潮湿的暖意就迎面扑来，玻璃顶上凝着细细的水珠。",
            "种子被放在培养皿中央，黑得像一小块夜，边缘却隐隐透着一层蓝光。",
            "记录本上写着：既发芽，也未发芽。她盯着这行字看了很久，最后在旁边补了一个问号。",
            "观测的那天下午，花园里所有的叶子都朝着同一个方向偏过去，像在听什么。",
            "两株隔着一整个温室的幼苗，在同一秒钟舒展开了各自的第二片叶子。",
            "她给它们分别系上红线和蓝线，红线一颤，蓝线也跟着轻轻动了一下。",
            "夜里温度降下来，雾气在玻璃上写了一层朦胧的字，天亮时又自己擦掉了。",
            "花开的那个清晨，她数了三遍花瓣——每一遍的数目都不一样。",
            "她合上记录本，忽然觉得，所谓规律，也许只是大多数时候恰好如此。",
            "温室外面在下雨，里面却安静得像一粒刚刚被种下的早晨。",
        ],
    },
    {
        "id": 4, "title": "旧书店的猫", "author": "苏木", "status": "完结", "words": "1.6 万字",
        "intro": "旧书店的老板养了一只橘猫，它每天只做三件事：晒太阳、趴在书上睡觉、以及在有人要买走某本书时，恰好挡在那本书前面。",
        "chapters": ["第一章 午后", "第二章 书脊", "第三章 夜客", "第四章 告别"],
        "pool": [
            "午后的阳光斜斜地照进书店，把书架顶层的灰照成一粒粒浮动的金粉。",
            "橘猫选定了最厚的那本词典作为枕头，尾巴垂在书脊外面，随着呼吸一起一伏。",
            "老板用鸡毛掸子轻轻扫过一排旧书，纸页发出干燥而温柔的沙沙声。",
            "有人推门进来，门上的铜铃响了半声就哑了，猫抬起一只眼睛，又慢慢合上。",
            "书的扉页上留着一行旧字：赠给阿宁，愿你永远有书可读，有路可走。",
            "夜里打烊之后，猫从书架最高处跳下来，在门口蹲了一会儿，像在等一个迟到的人。",
            "那个穿灰外套的客人每个星期四都来，只翻同一排书，从不买，也从不空手离开。",
            "老板说，旧书不是被卖掉的，是被托付出去的，所以得替它们看清楚接手的人。",
            "最后一天，猫没有挡在任何一本书前面，它只是安静地把自己挪到了窗台上。",
            "门铃又响了一声，这一次很清脆，很长，像一句终于说出口的再见。",
        ],
    },
]
BOOK_BY_ID = {b["id"]: b for b in BOOKS}
JSON_BOOK_IDS = [1, 2, 3]
HTML_BOOK_IDS = [1, 2, 4]

_flaky_lock = threading.Lock()
_flaky_counts: dict[tuple, int] = {}


def reset_flaky() -> None:
    """重置故障计数（测试用）。"""
    with _flaky_lock:
        _flaky_counts.clear()


def _flaky_fail(book_id: int, idx: int, html: bool = False):
    """返回 None 表示正常；返回 (status, message) 表示故意失败。"""
    if book_id == 2 and idx == 4:
        key = (book_id, idx, "html" if html else "json")
        with _flaky_lock:
            n = _flaky_counts.get(key, 0)
            _flaky_counts[key] = n + 1
        if n < 2:
            return 500, "服务器开小差了（模拟临时故障，重试即可恢复）"
    if book_id == 2 and idx == 7:
        return 503, "章节源站维护中（模拟永久故障）"
    return None


def _chapter_content(book: dict, idx: int) -> str:
    rnd = random.Random(f"{book['id']}-{idx}")
    pool = book["pool"]
    chosen = rnd.sample(pool, k=min(len(pool), 7))
    title = book["chapters"][idx]
    paras = []
    for i in range(0, len(chosen) - 1, 2):
        a, b = chosen[i], chosen[i + 1]
        if i == 0:
            a = a + f"（{title}）"
        paras.append(f"{a}{b}")
    return "\n".join(paras)


def _book_json(book: dict) -> dict:
    return {
        "id": book["id"], "title": book["title"], "author": book["author"], "status": book["status"],
        "words": book["words"], "intro": book["intro"], "latestChapter": book["chapters"][-1],
        "cover": f"/covers/{book['id']}.png",
    }


def _book_detail_json(book: dict) -> dict:
    d = _book_json(book)
    d["chapters"] = [
        {"index": i, "title": t, "url": f"/api/book/{book['id']}/chapter/{i}"}
        for i, t in enumerate(book["chapters"])
    ]
    return d


def _filter_books(ids: list[int], q: str) -> list[dict]:
    q = (q or "").strip().lower()
    out = []
    for bid in ids:
        b = BOOK_BY_ID[bid]
        if not q or q in b["title"].lower() or q in b["author"].lower() or q in b["intro"].lower():
            out.append(b)
    return out


def _esc(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


# ---------------------------------------------------------------------------
# 封面图（Pillow 生成；不可用时退化为 1x1 像素）
# ---------------------------------------------------------------------------

_COVER_CACHE: dict[int, bytes] = {}
_TINY_PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
             b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82")

_PALETTES = [
    ((24, 46, 78), (58, 112, 148)),
    ((68, 34, 40), (132, 72, 66)),
    ((22, 62, 58), (60, 124, 100)),
    ((58, 40, 82), (118, 84, 138)),
]


def _font(size: int):
    from PIL import ImageFont
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc", "arialbd.ttf"):
        for folder in (r"C:\Windows\Fonts", "/usr/share/fonts", "/System/Library/Fonts"):
            p = os.path.join(folder, name)
            if os.path.exists(p):
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _wrap_chars(draw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if draw.textlength(cur + ch, font=font) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def _make_cover(book: dict) -> bytes:
    try:
        from PIL import Image, ImageDraw
        w, h = 300, 420
        c1, c2 = _PALETTES[book["id"] % len(_PALETTES)]
        img = Image.new("RGB", (w, h), c1)
        px = img.load()
        for y in range(h):
            t = y / (h - 1)
            row = (int(c1[0] + (c2[0] - c1[0]) * t), int(c1[1] + (c2[1] - c1[1]) * t),
                   int(c1[2] + (c2[2] - c1[2]) * t))
            for x in range(w):
                px[x, y] = row
        draw = ImageDraw.Draw(img)
        draw.rectangle([18, 18, w - 19, h - 19], outline=(255, 255, 255), width=1)
        title_font = _font(34)
        author_font = _font(17)
        small_font = _font(12)
        lines = _wrap_chars(draw, book["title"], title_font, w - 70) if title_font else [book["title"]]
        ty = 96
        for ln in lines[:3]:
            tw = draw.textlength(ln, font=title_font) if title_font else 0
            draw.text(((w - tw) / 2, ty), ln, font=title_font, fill=(255, 255, 255))
            ty += 46
        draw.line([(70, ty + 16), (w - 70, ty + 16)], fill=(255, 255, 255), width=1)
        a = f"{book['author']} 著"
        aw = draw.textlength(a, font=author_font) if author_font else 0
        draw.text(((w - aw) / 2, ty + 34), a, font=author_font, fill=(240, 240, 240))
        foot = "SHUWU · DEMO"
        fw = draw.textlength(foot, font=small_font) if small_font else 0
        draw.text(((w - fw) / 2, h - 48), foot, font=small_font, fill=(210, 210, 210))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return _TINY_PNG


def _cover(book_id: int) -> bytes:
    if book_id not in _COVER_CACHE:
        _COVER_CACHE[book_id] = _make_cover(BOOK_BY_ID[book_id])
    return _COVER_CACHE[book_id]


# ---------------------------------------------------------------------------
# HTTP 处理
# ---------------------------------------------------------------------------

class DemoHandler(BaseHTTPRequestHandler):
    server_version = "ShuWuDemo/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003 - 静默日志
        pass

    # ---- 响应工具 ----
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, status: int, obj, extra: dict | None = None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, data, "application/json; charset=utf-8", extra)

    def _html(self, status: int, html: str):
        self._send(status, html.encode("utf-8"), "text/html; charset=utf-8")

    def _plain(self, status: int, text: str):
        self._send(status, text.encode("utf-8"), "text/plain; charset=utf-8")

    # ---- 入口 ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        qs = parse_qs(parsed.query)
        q = (qs.get("q") or qs.get("key") or [""])[0]
        try:
            page = int((qs.get("page") or ["1"])[0] or 1)
        except ValueError:
            page = 1

        try:
            if path == "/":
                return self._html(200, _INDEX_HTML)
            if path == "/api/search":
                return self._api_search(q, page)
            m = re.fullmatch(r"/api/book/(\d+)", path)
            if m:
                return self._api_book(int(m.group(1)))
            m = re.fullmatch(r"/api/book/(\d+)/chapter/(\d+)", path)
            if m:
                return self._api_chapter(int(m.group(1)), int(m.group(2)))
            m = re.fullmatch(r"/covers/(\d+)\.png", path)
            if m and int(m.group(1)) in BOOK_BY_ID:
                return self._send(200, _cover(int(m.group(1))), "image/png")
            if path == "/html/search":
                return self._html_search(q, page)
            m = re.fullmatch(r"/html/book/(\d+)\.html", path)
            if m:
                return self._html_book(int(m.group(1)))
            m = re.fullmatch(r"/html/book/(\d+)/toc\.html", path)
            if m:
                return self._html_toc(int(m.group(1)))
            m = re.fullmatch(r"/html/book/(\d+)/chapter/(\d+)\.html", path)
            if m:
                return self._html_chapter(int(m.group(1)), int(m.group(2)))
            return self._json(404, {"error": "not found", "path": path})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # 兜底
            try:
                self._json(500, {"error": f"demo server error: {e}"})
            except Exception:
                pass

    # ---- JSON 接口 ----
    def _special(self, q: str, html: bool) -> bool:
        """处理故意制造异常的关键词。返回 True 表示已响应。"""
        key = (q or "").strip().lower()
        if key == "timeout":
            time.sleep(30)
            return False
        if key == "error500":
            if html:
                self._html(500, "<html><body><h1>500 Internal Server Error</h1></body></html>")
            else:
                self._json(500, {"error": "internal error"})
            return True
        if key == "badjson":
            self._send(200, b"<html><body>gateway page, not json {{{</body></html>",
                       "application/json; charset=utf-8")
            return True
        if key == "403":
            if html:
                self._html(403, "<html><body><h1>403 Forbidden</h1><p>访问被拒绝</p></body></html>")
            else:
                self._json(403, {"error": "forbidden"})
            return True
        if key == "empty":
            if html:
                self._html(200, "<html><body><ul class='book-list'></ul></body></html>")
            else:
                self._json(200, {"books": [], "page": 1, "hasMore": False})
            return True
        return False

    def _api_search(self, q: str, page: int):
        if self._special(q, html=False):
            return
        books = _filter_books(JSON_BOOK_IDS, q)
        if page > 1:
            books = []
        self._json(200, {"books": [_book_json(b) for b in books], "page": page,
                         "hasMore": False, "total": len(books)})

    def _api_book(self, book_id: int):
        b = BOOK_BY_ID.get(book_id)
        if not b or book_id not in JSON_BOOK_IDS:
            return self._json(404, {"error": "book not found"})
        self._json(200, _book_detail_json(b))

    def _api_chapter(self, book_id: int, idx: int):
        b = BOOK_BY_ID.get(book_id)
        if not b or book_id not in JSON_BOOK_IDS or idx < 0 or idx >= len(b["chapters"]):
            return self._json(404, {"error": "chapter not found"})
        fail = _flaky_fail(book_id, idx, html=False)
        if fail:
            return self._json(fail[0], {"error": fail[1]})
        self._json(200, {"index": idx, "title": b["chapters"][idx], "content": _chapter_content(b, idx)})

    # ---- HTML 站点 ----
    def _html_search(self, q: str, page: int):
        if self._special(q, html=True):
            return
        books = _filter_books(HTML_BOOK_IDS, q)
        if page > 1:
            books = []
        items = []
        for b in books:
            items.append(f"""<li class="book-item">
  <div class="cover"><img class="cover" src="/covers/{b['id']}.png" alt="{_esc(b['title'])}"></div>
  <h3 class="title"><a href="/html/book/{b['id']}.html">《{_esc(b['title'])}》</a></h3>
  <p class="author">作者：{_esc(b['author'])}</p>
  <p class="intro">{_esc(b['intro'])}</p>
  <span class="latest">最新：{_esc(b['chapters'][-1])}</span>
</li>""")
        html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>演示书站 · 搜索「{_esc(q)}」</title></head><body>
<div class="header"><h1>青柠书站（本地演示）</h1></div>
<ul class="book-list">
{''.join(items)}
</ul>
<div class="pager">第 {page} 页</div>
</body></html>"""
        self._html(200, html)

    def _html_book(self, book_id: int):
        b = BOOK_BY_ID.get(book_id)
        if not b or book_id not in HTML_BOOK_IDS:
            return self._html(404, "<html><body><h1>404 书籍不存在</h1></body></html>")
        html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>《{_esc(b['title'])}》</title></head><body>
<div class="book-detail">
  <img class="cover" src="/covers/{b['id']}.png" alt="封面">
  <h1 id="book-name">《{_esc(b['title'])}》</h1>
  <span class="author">作者：{_esc(b['author'])}</span>
  <div class="intro">{_esc(b['intro'])}</div>
  <ul class="info">
    <li class="status">状态：{_esc(b['status'])}</li>
    <li class="words">字数：{_esc(b['words'])}</li>
    <li class="latest">最新：{_esc(b['chapters'][-1])}</li>
  </ul>
  <a class="toc-link" href="/html/book/{b['id']}/toc.html">查看目录</a>
</div>
</body></html>"""
        self._html(200, html)

    def _html_toc(self, book_id: int):
        b = BOOK_BY_ID.get(book_id)
        if not b or book_id not in HTML_BOOK_IDS:
            return self._html(404, "<html><body><h1>404 目录不存在</h1></body></html>")
        dds = "\n".join(
            f'<dd><a href="/html/book/{b["id"]}/chapter/{i}.html">{_esc(t)}</a></dd>'
            for i, t in enumerate(b["chapters"]))
        html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>目录</title></head><body>
<h1>《{_esc(b['title'])}》目录</h1>
<div id="list"><dl>
{dds}
</dl></div>
</body></html>"""
        self._html(200, html)

    def _html_chapter(self, book_id: int, idx: int):
        b = BOOK_BY_ID.get(book_id)
        if not b or book_id not in HTML_BOOK_IDS or idx < 0 or idx >= len(b["chapters"]):
            return self._html(404, "<html><body><h1>404 章节不存在</h1></body></html>")
        fail = _flaky_fail(book_id, idx, html=True)
        if fail:
            return self._html(fail[0], f"<html><body><h1>{fail[0]} 出错了</h1><p>{_esc(fail[1])}</p></body></html>")
        paras = "\n".join(f"<p>{_esc(p)}</p>" for p in _chapter_content(b, idx).split("\n"))
        html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>{_esc(b['chapters'][idx])}</title></head><body>
<div class="chapter">
  <h1 class="chapter-title">{_esc(b['chapters'][idx])}</h1>
  <div id="content">
{paras}
  </div>
  <div class="footer">本章完 · 青柠书站演示内容</div>
</div>
</body></html>"""
        self._html(200, html)


_INDEX_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>书屋 · 演示服务器</title>
<style>body{font-family:'Microsoft YaHei UI',sans-serif;max-width:720px;margin:48px auto;padding:0 20px;color:#1f2430;line-height:1.8}
code{background:#eef1f8;padding:2px 6px;border-radius:4px}h1{font-size:22px}</style></head><body>
<h1>书屋 · 本地演示服务器</h1>
<p>这是一个只监听 <code>127.0.0.1</code> 的演示书库，供「书屋」桌面应用演示与测试使用，书籍内容均为程序生成的虚构示例文本。</p>
<ul>
<li>JSON 接口：<code>/api/search?q=星海</code>、<code>/api/book/1</code>、<code>/api/book/1/chapter/0</code></li>
<li>HTML 站点：<code>/html/search?q=星海</code>、<code>/html/book/1.html</code>、<code>/html/book/1/toc.html</code></li>
</ul>
<p>异常演示：关键词 <code>timeout</code> / <code>error500</code> / <code>badjson</code> / <code>403</code> / <code>empty</code>；《山城旧事》第 5 章前两次失败后成功、第 8 章始终失败。</p>
</body></html>"""


# ---------------------------------------------------------------------------
# 启动辅助
# ---------------------------------------------------------------------------

class DemoServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(port: int = 0, host: str = HOST) -> tuple[DemoServer, str]:
    srv = DemoServer((host, port), DemoHandler)
    base = f"http://{host}:{srv.server_address[1]}"
    return srv, base


def start_background(port: int = 0) -> tuple[DemoServer, str, threading.Thread]:
    srv, base = create_server(port)
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True,
                          name="demo-server")
    th.start()
    return srv, base, th


def main() -> None:
    global DEFAULT_PORT
    if len(sys.argv) > 1:
        try:
            DEFAULT_PORT = int(sys.argv[1])
        except ValueError:
            pass
    try:
        srv, base = create_server(DEFAULT_PORT)
    except OSError as e:
        print(f"[demo] 无法监听 {HOST}:{DEFAULT_PORT}：{e}")
        print("[demo] 端口可能已被占用（也许演示服务已在运行）。")
        sys.exit(1)
    print(f"[demo] 书屋演示书源服务器已启动：{base}")
    print(f"[demo] JSON 接口示例：{base}/api/search?q=星海")
    print(f"[demo] HTML 站点示例：{base}/html/search?q=星海")
    print("[demo] 按 Ctrl+C 停止。")
    try:
        srv.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n[demo] 已停止。")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()