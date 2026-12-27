"""书源规则选择器引擎。

支持：
  - ``@json:<JSONPath>``   轻量 JSONPath：``$.a.b``、``$.list[*]``、``$['key']``、``$..name``
  - ``@css:<选择器>``      CSS 风格（tag / .class / #id / [attr=val] / 后代 / > / + / ~ / :first-child 等）
                           末尾可追加 ``@href`` ``@text`` ``@html`` ``@ownText`` ``@<属性名>``，
                           默认取文本；``.0`` 形式的数字类名表示索引（兼容 Legado 写法）
  - 裸选择器               文档是 JSON 时按 JSONPath 处理，是 HTML 时按 CSS 处理
  - ``@xpath:<表达式>``    直接写 XPath
  - ``@regex:<正则>``      在原始文本中搜索（有捕获组取第 1 组；列表模式下取所有匹配）
  - ``@raw`` / ``@html`` / ``@text``
  - ``tpl:...``            模板（含 ``{{...}}`` 时自动按模板处理）
  - ``A || B``             依次尝试，先得到非空结果的生效
  - ``选择器##正则##替换``  后处理（Legado 写法，可连续多组）
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from urllib.parse import quote, urljoin

from lxml import etree
from lxml import html as lxml_html

__all__ = [
    "SelectorError", "Doc", "json_query", "select_list", "extract_scalar",
    "extract_content", "render_template", "absolutize", "check_rule",
    "split_alt", "split_post", "html_to_text",
]


class SelectorError(Exception):
    """规则语法错误或规则无法求值。"""


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------

def _xq(s: str) -> str:
    """XPath 字符串字面量（自动选择引号）。"""
    if "'" not in s:
        return "'" + s + "'"
    if '"' not in s:
        return '"' + s + '"'
    parts = s.split("'")
    return "concat(" + ", \"'\", ".join("'" + p + "'" for p in parts) + ")"


def split_alt(rule: str) -> list[str]:
    """按顶层 ``||`` 拆分备选规则（忽略 ``{{ }}`` 内部）。"""
    s = str(rule or "")
    out, buf, i, n = [], [], 0, len(s)
    depth = 0
    while i < n:
        if s.startswith("{{", i):
            depth += 1
            buf.append("{{")
            i += 2
            continue
        if s.startswith("}}", i) and depth > 0:
            depth -= 1
            buf.append("}}")
            i += 2
            continue
        if depth == 0 and s.startswith("||", i):
            out.append("".join(buf))
            buf = []
            i += 2
            continue
        buf.append(s[i])
        i += 1
    out.append("".join(buf))
    return [x.strip() for x in out if x.strip()]


def split_post(rule: str) -> tuple[str, list[tuple[str, str]]]:
    """拆出 ``##正则##替换`` 后处理段。"""
    s = str(rule or "")
    idx = s.find("##")
    if idx < 0:
        return s.strip(), []
    base = s[:idx].strip()
    rest = s[idx + 2:]
    parts = rest.split("##")
    posts: list[tuple[str, str]] = []
    for i in range(0, len(parts), 2):
        pat = parts[i]
        rep = parts[i + 1] if i + 1 < len(parts) else ""
        posts.append((pat, rep))
    return base, posts


def _apply_post(text: str, posts: list[tuple[str, str]]) -> str:
    for pat, rep in posts:
        if pat == "":
            continue
        # 兼容 Legado 的 $1 / $0 分组引用写法（Python 使用 \\1 / \\g<1>）
        py_rep = re.sub(r"\$(\d+)", lambda m: f"\\g<{m.group(1)}>", rep)
        try:
            text = re.sub(pat, py_rep, text)
        except re.error as e:
            raise SelectorError(f"后处理正则错误 {pat!r}：{e}")
    return text


@lru_cache(maxsize=512)
def _compile_rx(pattern: str) -> re.Pattern:
    try:
        return re.compile(pattern, re.S)
    except re.error as e:
        raise SelectorError(f"正则表达式错误 {pattern!r}：{e}")


def absolutize(value: str, base: str) -> str:
    """把相对地址转成绝对地址。"""
    v = (value or "").strip()
    if not v:
        return ""
    if re.match(r"^[a-zA-Z][\w+.\-]*://", v) or v.startswith(("data:", "javascript:", "mailto:")):
        return v
    try:
        return urljoin(base or "", v)
    except Exception:
        return v


def _collapse(s: str) -> str:
    return re.sub(r"[\s\u00a0\u3000]+", " ", s or "").strip()


# ---------------------------------------------------------------------------
# 轻量 JSONPath
# ---------------------------------------------------------------------------

def _parse_json_path(path: str) -> list[tuple]:
    p = path.strip()
    if p in ("", "$", "."):
        return []
    if p.startswith("$"):
        p = p[1:]
    tokens: list[tuple] = []
    i, n = 0, len(p)
    while i < n:
        c = p[i]
        if c == ".":
            if p.startswith("..", i):
                i += 2
                m = re.match(r"[\w\u4e00-\u9fff\-\*]+", p[i:])
                if not m:
                    raise SelectorError(f"JSONPath 语法错误：{path}")
                tokens.append(("rec", m.group(0)))
                i += m.end()
            else:
                i += 1
                m = re.match(r"[\w\u4e00-\u9fff\-]+|\*", p[i:])
                if not m:
                    raise SelectorError(f"JSONPath 语法错误：{path}")
                tokens.append(("wild",) if m.group(0) == "*" else ("key", m.group(0)))
                i += m.end()
        elif c == "[":
            depth, j, q = 1, i + 1, None
            while j < n:
                ch = p[j]
                if q:
                    if ch == q:
                        q = None
                elif ch in "'\"":
                    q = ch
                elif ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= n:
                raise SelectorError(f"JSONPath 语法错误（括号未闭合）：{path}")
            inner = p[i + 1:j].strip()
            if inner == "*":
                tokens.append(("wild",))
            elif inner.startswith("?"):
                raise SelectorError("JSONPath 暂不支持过滤表达式 [?()]，请改用 @xpath / 模板或数组下标")
            elif len(inner) >= 2 and inner[0] in "'\"" and inner[-1] == inner[0]:
                tokens.append(("key", inner[1:-1]))
            elif re.fullmatch(r"-?\d+", inner):
                tokens.append(("index", int(inner)))
            elif "," in inner:
                union = []
                for x in inner.split(","):
                    x = x.strip()
                    if re.fullmatch(r"-?\d+", x):
                        union.append(int(x))
                    else:
                        union.append(x.strip("'\""))
                tokens.append(("union", union))
            else:
                tokens.append(("key", inner))
            i = j + 1
        else:
            raise SelectorError(f"JSONPath 语法错误：{path}")
    return tokens


@lru_cache(maxsize=512)
def _cached_json_path(path: str):
    return tuple(_parse_json_path(path))


def json_query(data, path: str) -> list:
    """执行 JSONPath 查询，返回所有匹配值组成的列表。"""
    tokens = _cached_json_path(path.strip())
    vals = [data]
    for tok in tokens:
        t = tok[0]
        out = []
        if t == "key":
            k = tok[1]
            for v in vals:
                if isinstance(v, dict) and k in v:
                    out.append(v[k])
        elif t == "index":
            idx = tok[1]
            for v in vals:
                if isinstance(v, (list, tuple)) and -len(v) <= idx < len(v):
                    out.append(v[idx])
        elif t == "wild":
            for v in vals:
                if isinstance(v, dict):
                    out.extend(v.values())
                elif isinstance(v, (list, tuple)):
                    out.extend(v)
        elif t == "rec":
            name = tok[1]

            def walk(x):
                if isinstance(x, dict):
                    for k, vv in x.items():
                        if name == "*" or k == name:
                            out.append(vv)
                        walk(vv)
                elif isinstance(x, (list, tuple)):
                    for vv in x:
                        walk(vv)

            for v in vals:
                walk(v)
        elif t == "union":
            for v in vals:
                for k in tok[1]:
                    if isinstance(k, int):
                        if isinstance(v, (list, tuple)) and -len(v) <= k < len(v):
                            out.append(v[k])
                    elif isinstance(v, dict) and k in v:
                        out.append(v[k])
        vals = out
        if not vals:
            return []
    return vals


# ---------------------------------------------------------------------------
# CSS-ish 选择器 -> XPath
# ---------------------------------------------------------------------------

def _split_groups(sel: str) -> list[str]:
    groups, buf, depth, q = [], [], 0, None
    for ch in sel:
        if q:
            buf.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
            buf.append(ch)
        elif ch in "[(":
            depth += 1
            buf.append(ch)
        elif ch in "])":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            groups.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    groups.append("".join(buf))
    return [g.strip() for g in groups if g.strip()]


def _split_chain(sel: str) -> list[tuple[str, str]]:
    """把单个选择器拆成 [(组合符, 复合选择器), ...]，首个组合符为 ''。"""
    parts: list[tuple[str, str]] = []
    i, n = 0, len(sel)
    buf: list[str] = []
    depth, q = 0, None
    comb = ""
    while i < n:
        ch = sel[i]
        if q:
            buf.append(ch)
            if ch == q:
                q = None
            i += 1
            continue
        if ch in "'\"":
            q = ch
            buf.append(ch)
        elif ch in "[(":
            depth += 1
            buf.append(ch)
        elif ch in "])":
            depth -= 1
            buf.append(ch)
        elif depth == 0 and ch in ">+~":
            if "".join(buf).strip():
                parts.append((comb, "".join(buf).strip()))
            comb = ch
            buf = []
        elif depth == 0 and ch.isspace():
            # 看后面是否是显式组合符
            j = i
            while j < n and sel[j].isspace():
                j += 1
            if j < n and sel[j] in ">+~":
                i = j
                continue
            if "".join(buf).strip():
                parts.append((comb, "".join(buf).strip()))
                comb = " "
                buf = []
            i = j
            continue
        else:
            buf.append(ch)
        i += 1
    if "".join(buf).strip():
        parts.append((comb, "".join(buf).strip()))
    return parts


_SIMPLE_TAG = re.compile(r"(\*|[A-Za-z][\w\-]*|[\u4e00-\u9fff][\w\-\u4e00-\u9fff]*)")


def _parse_compound(comp: str):
    """解析复合选择器 -> (标签, XPath 谓词列表, 结果集索引过滤器)。"""
    i, n = 0, len(comp)
    tag = "*"
    preds: list[str] = []
    pos_filter = None  # 单个索引 int，或 "inc:1,3" / "exc:0,1" 样式的字符串
    m = _SIMPLE_TAG.match(comp)
    if m:
        tag = m.group(1)
        i = m.end()
    while i < n:
        c = comp[i]
        if c == ".":
            m = re.match(r"\.([\w\-\u4e00-\u9fff]+)", comp[i:])
            if not m:
                raise SelectorError(f"CSS 语法错误（类名）：{comp}")
            cls = m.group(1)
            i += m.end()
            if cls.isdigit():
                if pos_filter is None:
                    pos_filter = int(cls)
                else:
                    raise SelectorError(f"CSS 语法错误（多个索引）：{comp}")
            else:
                preds.append(f"contains(concat(' ', normalize-space(@class), ' '), ' {cls} ')")
        elif c == "#":
            m = re.match(r"#([\w\-\u4e00-\u9fff]+)", comp[i:])
            if not m:
                raise SelectorError(f"CSS 语法错误（ID）：{comp}")
            preds.append(f"@id={_xq(m.group(1))}")
            i += m.end()
        elif c == "[":
            depth, j, q = 1, i + 1, None
            while j < n:
                ch = comp[j]
                if q:
                    if ch == q:
                        q = None
                elif ch in "'\"":
                    q = ch
                elif ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= n:
                raise SelectorError(f"CSS 语法错误（属性括号未闭合）：{comp}")
            inner = comp[i + 1:j].strip()
            am = re.fullmatch(
                r"([\w\-\u4e00-\u9fff:]+)\s*(?:([~*^$|]?=)\s*(?:\"([^\"]*)\"|'([^']*)'|([^\]\s]+)))?",
                inner,
            )
            if not am:
                raise SelectorError(f"CSS 属性语法错误：[{inner}]")
            attr = am.group(1)
            op = am.group(2)
            val = am.group(3) if am.group(3) is not None else (
                am.group(4) if am.group(4) is not None else am.group(5))
            if op is None:
                preds.append(f"@{attr}")
            elif op == "=":
                preds.append(f"@{attr}={_xq(val or '')}")
            elif op == "*=":
                preds.append(f"contains(@{attr}, {_xq(val or '')})")
            elif op == "^=":
                preds.append(f"starts-with(@{attr}, {_xq(val or '')})")
            elif op == "$=":
                preds.append(f"substring(@{attr}, string-length(@{attr}) - {len(val or '')} + 1)={_xq(val or '')}")
            elif op == "~=":
                preds.append(f"contains(concat(' ', normalize-space(@{attr}), ' '), {_xq(' ' + (val or '') + ' ')})")
            elif op == "|=":
                v = val or ""
                preds.append(f"(@{attr}={_xq(v)} or starts-with(@{attr}, {_xq(v + '-')}))")
            i = j + 1
        elif c == ":":
            m = re.match(r":([\w\-]+)(?:\(([^)]*)\))?", comp[i:])
            if not m:
                raise SelectorError(f"CSS 伪类语法错误：{comp}")
            name, arg = m.group(1).lower(), (m.group(2) or "").strip()
            i += m.end()
            if name == "first-child":
                preds.append("not(preceding-sibling::*)")
            elif name == "last-child":
                preds.append("not(following-sibling::*)")
            elif name == "only-child":
                preds.append("not(preceding-sibling::*) and not(following-sibling::*)")
            elif name in ("first-of-type", "last-of-type"):
                t = tag if tag not in ("*", "") else "*"
                if name == "first-of-type":
                    preds.append(f"not(preceding-sibling::{t})")
                else:
                    preds.append(f"not(following-sibling::{t})")
            elif name == "has":
                # :has(简单选择器) -> 存在匹配的后代（如 li:has(a) -> li[.//a]）
                inner = arg.strip()
                im = re.fullmatch(r"[A-Za-z][\w\-]*", inner)
                if im:
                    preds.append(f".//{inner}")
                else:
                    im = re.match(r"^\.([\w\-]+)$", inner)
                    if im:
                        preds.append(f".//*[contains(concat(' ', normalize-space(@class), ' '), ' {im.group(1)} ')]")
                    else:
                        raise SelectorError(f"不支持的 :has() 参数：{inner}")
            elif name in ("nth-child", "nth-of-type") and re.fullmatch(r"\d+", arg):
                k = int(arg)
                if k >= 1:
                    # lxml 的 XPath 1.0 没有 XSLT 的 current() 函数：
                    # nth-of-type 在已知标签名时用 preceding-sibling::tag 计数，否则退化为 nth-child
                    if name == "nth-of-type" and tag not in ("*", ""):
                        preds.append(f"count(preceding-sibling::{tag})= {k - 1}")
                    else:
                        preds.append(f"count(preceding-sibling::*)= {k - 1}")
            elif name == "contains":
                preds.append(f"contains(., {_xq(arg.strip(chr(34) + chr(39)))})")
            elif name == "empty":
                preds.append("not(node())")
            elif name in ("eq", "first", "last"):
                if name == "eq":
                    if not re.fullmatch(r"-?\d+", arg):
                        raise SelectorError(f":eq() 需要整数：{comp}")
                    pos_filter = int(arg)
                elif name == "first":
                    pos_filter = 0
                else:
                    pos_filter = -1
            elif name == "idx":
                # Legado 多索引写法：:idx(0:2) 取指定位置；:idx(!0:1:2) 排除指定位置（0 起始，可为负数）
                if pos_filter is not None:
                    raise SelectorError(f"CSS 语法错误（多个索引）：{comp}")
                raw_spec = arg.strip()
                exc = raw_spec.startswith("!")
                if exc:
                    raw_spec = raw_spec[1:]
                nums: list[int] = []
                for tok in re.split(r"[:,\s]+", raw_spec):
                    if tok == "":
                        continue
                    if not re.fullmatch(r"-?\d+", tok):
                        raise SelectorError(f":idx() 需要整数列表：{comp}")
                    nums.append(int(tok))
                if not nums:
                    raise SelectorError(f":idx() 缺少索引：{comp}")
                pos_filter = ("exc:" if exc else "inc:") + ",".join(str(k) for k in nums)
            elif name == "not":
                inner = arg
                im = re.match(r"^\.([\w\-\u4e00-\u9fff]+)$", inner)
                if im:
                    preds.append(f"not(contains(concat(' ', normalize-space(@class), ' '), ' {im.group(1)} '))")
                else:
                    im = re.match(r"^#([\w\-\u4e00-\u9fff]+)$", inner)
                    if im:
                        preds.append(f"not(@id={_xq(im.group(1))})")
                    elif re.match(r"^\[.*\]$", inner):
                        # 简化：取属性存在性判断
                        im = re.match(r"^\[\s*([\w\-]+)", inner)
                        if im:
                            preds.append(f"not(@{im.group(1)})")
                        else:
                            raise SelectorError(f"不支持的 :not()：{comp}")
                    elif re.fullmatch(r"[A-Za-z][\w\-]*", inner):
                        preds.append(f"not(self::{inner})")
                    else:
                        raise SelectorError(f"不支持的 :not() 参数：{inner}")
            else:
                raise SelectorError(f"不支持的选择器伪类 :{name}")
        else:
            raise SelectorError(f"CSS 语法错误：{comp}")
    if pos_filter is not None and not preds and tag == "*" and comp.strip() == f".{abs(pos_filter)}":
        pass
    return tag, preds, pos_filter


def _pf_predicate(pf) -> str:
    """把索引过滤器转为 XPath 谓词表达式。pf 为 int 或 "inc:.." / "exc:.." 字符串。"""
    def one(k: int) -> str:
        if k >= 0:
            return f"position()={k + 1}"
        return f"position()=last()" if k == -1 else f"position()=last()-{-k - 1}"

    if isinstance(pf, int):
        return one(pf)
    kind, _, rest = str(pf).partition(":")
    nums = [int(x) for x in rest.split(",") if x.strip()]
    if kind == "exc":
        return "not(" + " or ".join(one(k) for k in nums) + ")"
    return "(" + " or ".join(one(k) for k in nums) + ")"


def _compound_xpath(comp: str):
    tag, preds, pos_filter = _parse_compound(comp)
    expr = tag
    for p in preds:
        expr += f"[{p}]"
    return expr, pos_filter


@lru_cache(maxsize=512)
def _css_to_xpath(sel: str, relative: bool = False) -> str:
    """把 CSS 分组选择器转换为 XPath 表达式（支持任意步骤上的 .N 索引写法）。"""
    groups = _split_groups(sel)
    if not groups:
        raise SelectorError("空选择器")
    prefix = ".//" if relative else "//"
    group_exprs: list[str] = []
    for g in groups:
        chain = _split_chain(g)
        if not chain:
            continue
        first_comb, first_comp = chain[0]
        if first_comb:
            raise SelectorError(f"CSS 选择器不能以组合符开头：{g}")
        cx, pf = _compound_xpath(first_comp)
        cur = cx
        prefixed = False
        if pf is not None:
            cur = f"({prefix}{cur})[{_pf_predicate(pf)}]"
            prefixed = True
        for comb, comp in chain[1:]:
            cx, pf = _compound_xpath(comp)
            if comb == " ":
                sep = "//"
            elif comb == ">":
                sep = "/"
            elif comb == "+":
                sep = "/following-sibling::*[1]/self::"
            elif comb == "~":
                sep = "/following-sibling::"
            else:
                raise SelectorError(f"未知组合符：{comb}")
            if pf is not None:
                base = cur if prefixed else (prefix + cur)
                cur = f"({base}{sep}{cx})[{_pf_predicate(pf)}]"
                prefixed = True
            else:
                cur = cur + sep + cx
        group_exprs.append(cur if prefixed else (prefix + cur))
    return " | ".join(group_exprs)


def _split_css_attr(sel: str) -> tuple[str, str | None]:
    """拆出末尾的 ``@attr`` 后缀。"""
    s = sel.strip()
    # 找最后一个不在 [] / () 内的 @
    depth, q, idx = 0, None, -1
    for i, ch in enumerate(s):
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch in "[(":
            depth += 1
        elif ch in "])":
            depth -= 1
        elif ch == "@" and depth == 0:
            idx = i
    if idx > 0:
        attr = s[idx + 1:].strip()
        if re.fullmatch(r"[\w\-:.]+", attr):
            return s[:idx].strip(), attr
    return s, None


def _remove_scripts(root) -> None:
    try:
        for bad in root.xpath("//script|//style|//noscript|//template"):
            try:
                bad.drop_tree()
            except Exception:
                parent = bad.getparent()
                if parent is not None:
                    parent.remove(bad)
    except Exception:
        pass


def _css_select(root, sel: str, relative: bool):
    """执行 CSS 选择。root 为 Doc 的 html 根或元素。返回 (nodes, attr)。"""
    main, attr = _split_css_attr(sel)
    if not main:
        raise SelectorError(f"CSS 选择器为空：{sel}")
    xp = _css_to_xpath(main, relative)
    nodes = root.xpath(xp)
    nodes = [n for n in nodes if isinstance(n, etree._Element)]
    return nodes, attr


def _strip_decl(raw: str) -> str:
    """去掉可能让 lxml 报错的 XML 声明 / meta charset。"""
    s = raw
    s = re.sub(r"<\?xml[^>]*\?>", "", s, count=1, flags=re.I)
    s = re.sub(r"<meta[^>]+charset[^>]*>", "", s, flags=re.I)
    return s


# ---------------------------------------------------------------------------
# 文档对象
# ---------------------------------------------------------------------------

_UNSET = object()


class Doc:
    """一次请求得到的文档：可能是 JSON，也可能是 HTML / 纯文本。"""

    def __init__(self, raw: str, url: str = "", content_type: str = ""):
        raw = raw if isinstance(raw, str) else (raw or b"").decode("utf-8", "replace")
        self.raw = raw or ""
        self.url = url or ""
        self.content_type = (content_type or "").lower()
        self._json = _UNSET
        self._is_json = False
        self._html = None

    @property
    def is_json(self) -> bool:
        if self._json is _UNSET:
            self._json = None
            self._is_json = False
            t = self.raw.lstrip()
            if t[:1] in ("{", "["):
                try:
                    self._json = json.loads(self.raw)
                    self._is_json = True
                except Exception:
                    self._is_json = False
        return self._is_json

    def json_data(self):
        if not self.is_json:
            raise SelectorError("响应内容不是有效的 JSON（可能被重定向到验证页或接口已变化）")
        return self._json

    @property
    def html(self):
        if self._html is None:
            if not self.raw.strip():
                self._html = lxml_html.fromstring("<html><body></body></html>")
            else:
                try:
                    self._html = lxml_html.fromstring(_strip_decl(self.raw))
                except Exception as e:
                    raise SelectorError(f"HTML 解析失败：{e}")
                _remove_scripts(self._html)
        return self._html


# ---------------------------------------------------------------------------
# HTML -> 文本
# ---------------------------------------------------------------------------

_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "dl", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "blockquote", "tr", "td", "th", "table", "pre", "hr", "figure", "figcaption",
}


def html_to_text(el) -> str:
    """把 HTML 元素转成按段落分行的纯文本。"""
    parts: list[str] = []

    def walk(node):
        if not isinstance(node.tag, str):
            return
        tag = node.tag.lower()
        if tag in ("script", "style", "noscript"):
            if node.tail:
                parts.append(node.tail)
            return
        block = tag in _BLOCK_TAGS
        if block:
            parts.append("\n")
        if node.text:
            parts.append(node.text)
        for ch in node:
            walk(ch)
        if tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "blockquote", "tr", "dd", "pre"):
            parts.append("\n")
        if node.tail:
            parts.append(node.tail)

    walk(el)
    text = "".join(parts).replace("\xa0", " ").replace("\u3000", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def _html_string_to_text(raw: str) -> str:
    if not raw:
        return ""
    if "<" not in raw:
        return raw
    try:
        root = lxml_html.fromstring(_strip_decl(raw))
        _remove_scripts(root)
        return html_to_text(root)
    except Exception:
        return raw


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------

_TPL_RE = re.compile(r"\{\{\s*(.*?)\s*\}\}", re.S)


def _split_filters(expr: str) -> list[str]:
    return [p.strip() for p in re.split(r"(?<!\|)\|(?!\|)", expr) if p.strip()]


_ARITH_OK = re.compile(r"^[\d\s+\-*/().%_a-zA-Z]+$")


def _eval_simple_expr(expr: str, ctx: dict):
    """安全的简单算术表达式求值（支持 page-1 / (page-1)*20 这类写法）。

    只允许数字、上下文中的数值字段（page 等）与 + - * / ( ) 运算；不满足时返回 None。
    """
    e = (expr or "").strip()
    if not e or not re.search(r"\d", e) or not _ARITH_OK.match(e):
        return None
    if not re.search(r"[+\-*/()]", e) and e in ctx:
        return None  # 纯字段名，交给常规分支处理
    names: dict[str, int | float] = {}
    for name, v in (ctx or {}).items():
        if not re.fullmatch(r"[A-Za-z_]\w*", str(name)):
            continue
        try:
            names[str(name)] = float(v)
        except Exception:
            continue
    import ast as _ast

    def ev(node):
        if isinstance(node, _ast.Expression):
            return ev(node.body)
        if isinstance(node, _ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, _ast.Name):
            if node.id in names:
                return names[node.id]
            raise ValueError(node.id)
        if isinstance(node, _ast.UnaryOp) and isinstance(node.op, (_ast.UAdd, _ast.USub)):
            v = ev(node.operand)
            return v if isinstance(node.op, _ast.UAdd) else -v
        if isinstance(node, _ast.BinOp) and isinstance(node.op, (_ast.Add, _ast.Sub, _ast.Mult, _ast.Div, _ast.Mod)):
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, _ast.Add):
                return a + b
            if isinstance(node.op, _ast.Sub):
                return a - b
            if isinstance(node.op, _ast.Mult):
                return a * b
            if isinstance(node.op, _ast.Div):
                return a / b
            return a % b
        raise ValueError("unsupported")

    try:
        tree = _ast.parse(e, mode="eval")
        val = ev(tree)
    except Exception:
        return None
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return val


def render_template(tpl: str, ctx: dict | None = None, *, node=None, doc: Doc | None = None,
                    url_mode: bool = False) -> str:
    """渲染 ``{{表达式|过滤器}}`` 模板。

    表达式可以是上下文字段名（key / page / bookUrl / chapterUrl ...），
    也可以是以 ``@`` 或 ``$`` 开头的选择器（针对当前节点求值）。
    过滤器：url（URL 编码）、raw（不做自动编码）、lower、upper、trim。
    """
    ctx = ctx or {}
    if tpl is None:
        return ""

    def repl(m):
        expr = m.group(1).strip()
        parts = _split_filters(expr)
        if not parts:
            return ""
        base = parts[0]
        filters = [f.lower() for f in parts[1:]]
        if base.startswith("@") or base.startswith("$"):
            value = extract_scalar(node if node is not None else doc, base, doc=doc, ctx=ctx) if (node is not None or doc is not None) else ""
        else:
            v = ctx.get(base, "")
            value = "" if v is None else str(v)
            if base == "page" and not value:
                value = "1"
            if value == "" or base not in ctx:
                # 简单算术表达式：{{page-1}} / {{(page-1)*20}}
                cv = dict(ctx)
                if not str(cv.get("page", "")).strip():
                    cv["page"] = 1
                av = _eval_simple_expr(base, cv)
                if av is not None:
                    value = str(av)
        do_url = ("url" in filters) or (url_mode and base == "key" and "raw" not in filters)
        if do_url:
            value = quote(value, safe="")
        if "lower" in filters:
            value = value.lower()
        if "upper" in filters:
            value = value.upper()
        if "trim" in filters:
            value = value.strip()
        return value

    return _TPL_RE.sub(repl, str(tpl))


# ---------------------------------------------------------------------------
# 取值
# ---------------------------------------------------------------------------

def _val_to_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _raw_of(node) -> str:
    if isinstance(node, Doc):
        return node.raw
    if isinstance(node, etree._Element):
        return etree.tostring(node, encoding="unicode", method="html")
    if isinstance(node, str):
        return node
    return _val_to_str(node)


def _json_of(node):
    if isinstance(node, Doc):
        return node.json_data()
    if isinstance(node, etree._Element):
        raise SelectorError("当前节点是 HTML 元素，不能使用 @json: 选择器")
    if isinstance(node, str):
        try:
            return json.loads(node)
        except Exception:
            raise SelectorError("当前节点是纯文本，不能使用 @json: 选择器")
    return node


def _node_html(node):
    if isinstance(node, Doc):
        return node.html
    if isinstance(node, etree._Element):
        return node
    raise SelectorError("当前节点不是 HTML，不能使用 XPath 选择器")


def _own_text(el) -> str:
    t = el.text or ""
    t = _collapse(t)
    if t:
        return t
    # 取第一个有文本的子节点文本
    for ch in el:
        if isinstance(ch.tag, str) and ch.text and ch.text.strip():
            return _collapse(ch.text)
    return ""


def _extract_one(node, base: str, doc: Doc | None, ctx: dict | None, url_mode: bool) -> str | None:
    base = base.strip()
    if not base:
        return ""
    if base.startswith("tpl:"):
        return render_template(base[4:], ctx or {}, node=node, doc=doc, url_mode=url_mode)
    if "{{" in base and "}}" in base:
        return render_template(base, ctx or {}, node=node, doc=doc, url_mode=url_mode)
    if base in ("@raw", "@html", "@text"):
        if isinstance(node, etree._Element) and base == "@text":
            return _collapse(node.text_content())
        if isinstance(node, Doc) and base == "@text":
            return _collapse(node.raw)
        return _raw_of(node)
    # 元素节点上的属性书写（Legado 风格）：@href / @src / @text / @html / @ownText
    if isinstance(node, etree._Element) and re.fullmatch(r"@(?:text|html|ownText|[\w\-:.]+)", base):
        name = base[1:]
        if name == "text":
            return _collapse(node.text_content())
        if name == "ownText":
            return _own_text(node)
        if name == "html":
            return etree.tostring(node, encoding="unicode", method="html")
        return (node.get(name) or "").strip()
    if base.startswith("@json:"):
        vals = json_query(_json_of(node), base[6:].strip())
        return _val_to_str(vals[0]) if vals else ""
    if base.startswith("@xpath:"):
        root = _node_html(node)
        expr = base[7:].strip()
        try:
            res = root.xpath(expr)
        except Exception as e:
            raise SelectorError(f"XPath 执行失败 {expr!r}：{e}")
        if not res:
            return ""
        v = res[0]
        if isinstance(v, str):
            return v.strip()
        if isinstance(v, etree._Element):
            return _collapse(v.text_content())
        return _val_to_str(v)
    if base.startswith("@regex:"):
        pat = base[7:].strip()
        rx = _compile_rx(pat)
        if isinstance(node, Doc):
            text = node.raw
        elif isinstance(node, etree._Element):
            text = _raw_of(node)
        elif isinstance(node, str):
            text = node
        else:
            text = json.dumps(node, ensure_ascii=False)
        m = rx.search(text)
        if not m:
            return ""
        return m.group(1) if rx.groups else m.group(0)
    sel = base[5:].strip() if base.startswith("@css:") else base
    if sel.startswith("@"):
        raise SelectorError(f"未知的选择器前缀：{sel.split(':', 1)[0]}")
    if not sel:
        raise SelectorError("选择器为空")
    # 纯文本节点
    if isinstance(node, str):
        if node.lstrip()[:1] in ("{", "["):
            try:
                data = json.loads(node)
            except Exception:
                data = None
            if data is not None:
                vals = json_query(data, sel)
                return _val_to_str(vals[0]) if vals else ""
        raise SelectorError("当前节点是纯文本，不能使用 CSS/JSON 选择器；请改用 @regex: 或模板")
    if isinstance(node, Doc):
        if node.is_json and not base.startswith("@css:"):
            vals = json_query(node.json_data(), sel)
            return _val_to_str(vals[0]) if vals else ""
        if node.is_json and base.startswith("@css:"):
            raise SelectorError("JSON 文档不能使用 CSS 选择器")
        root, relative = node.html, False
    elif isinstance(node, etree._Element):
        root, relative = node, True
    else:  # dict / list
        vals = json_query(node, sel)
        return _val_to_str(vals[0]) if vals else ""
    nodes, attr = _css_select(root, sel, relative)
    if not nodes:
        return ""
    el = nodes[0]
    if attr in (None, "", "text"):
        return _collapse(el.text_content())
    if attr == "ownText":
        return _own_text(el)
    if attr == "html":
        return etree.tostring(el, encoding="unicode", method="html")
    return (el.get(attr) or "").strip()


def extract_scalar(node, rule: str, *, doc: Doc | None = None, ctx: dict | None = None,
                   url_mode: bool = False) -> str:
    """按规则取值（标量），返回字符串（未匹配返回空字符串）。"""
    if rule is None:
        return ""
    rule = str(rule).strip()
    if not rule:
        return ""
    for alt in split_alt(rule):
        base, posts = split_post(alt)
        try:
            val = _extract_one(node, base, doc, ctx, url_mode)
        except SelectorError:
            raise
        except Exception as e:  # 选择器执行时的意外错误
            raise SelectorError(f"规则执行出错 {alt!r}：{e}")
        if val is None:
            continue
        val = str(val)
        if posts:
            val = _apply_post(val, posts)
        val = val.strip()
        if val:
            return val
    return ""


def select_list(doc: Doc, rule: str) -> list:
    """按列表规则选出条目（dict / Element / str）。"""
    if rule is None:
        return []
    rule = str(rule).strip()
    if not rule:
        return []
    for alt in split_alt(rule):
        base, _posts = split_post(alt)
        base = base.strip()
        if not base:
            continue
        items = _select_list_one(doc, base)
        if items:
            return items
    return []


def _select_list_one(doc: Doc, sel: str) -> list:
    if sel.startswith("@json:"):
        return list(json_query(doc.json_data(), sel[6:].strip()))
    if sel.startswith("@xpath:"):
        try:
            res = doc.html.xpath(sel[7:].strip())
        except Exception as e:
            raise SelectorError(f"XPath 执行失败：{e}")
        return [r for r in res if r is not None]
    if sel.startswith("@regex:"):
        rx = _compile_rx(sel[7:].strip())
        if rx.groups:
            return [m.group(1) for m in rx.finditer(doc.raw) if m.group(1) is not None]
        return [m.group(0) for m in rx.finditer(doc.raw)]
    if sel.startswith("@css:"):
        sel = sel[5:].strip()
    elif sel.startswith("@"):
        raise SelectorError(f"列表规则不支持的前缀：{sel.split(':', 1)[0]}（可用 @json: / @css: / @xpath: / @regex:）")
    if not sel:
        return []
    if doc.is_json:
        return list(json_query(doc.json_data(), sel))
    nodes, attr = _css_select(doc.html, sel, relative=False)
    if attr:
        # 列表选择器带属性后缀时，把属性值作为字符串条目
        vals = []
        for el in nodes:
            if attr in ("text", "ownText"):
                vals.append(_collapse(el.text_content()) if attr == "text" else _own_text(el))
            elif attr == "html":
                vals.append(etree.tostring(el, encoding="unicode", method="html"))
            else:
                vals.append((el.get(attr) or "").strip())
        return vals
    return nodes


# ---------------------------------------------------------------------------
# 正文提取
# ---------------------------------------------------------------------------

def _paragraphs(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ").replace("\u3000", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def extract_content(doc: Doc, rule: str, ctx: dict | None = None) -> str:
    """按正文规则提取正文，返回按行分段的纯文本（未匹配返回空字符串）。"""
    if rule is None:
        return ""
    rule = str(rule).strip()
    if not rule:
        return ""
    for alt in split_alt(rule):
        base, posts = split_post(alt)
        base = base.strip()
        text = ""
        try:
            if base in ("", "@raw"):
                if doc.is_json:
                    data = doc.json_data()
                    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
                else:
                    text = doc.raw
                    low = text[:2000].lower()
                    if "<html" in low or "<body" in low or "<p" in low or "<div" in low:
                        text = _html_string_to_text(text)
            elif base.startswith("@json:"):
                vals = json_query(doc.json_data(), base[6:].strip())
                if vals:
                    v = vals[0]
                    text = v if isinstance(v, str) else (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else _val_to_str(v))
                    if "<" in text:
                        text = _html_string_to_text(text)
            elif base.startswith("@regex:"):
                rx = _compile_rx(base[7:].strip())
                ms = list(rx.finditer(doc.raw))
                if ms:
                    chunk = "\n".join((m.group(1) if (rx.groups and m.group(1) is not None) else m.group(0)) for m in ms)
                    text = _html_string_to_text(chunk) if "<" in chunk else chunk
            elif base.startswith("@xpath:") or base.startswith("@css:") or not base.startswith("@"):
                sel = base[7:].strip() if base.startswith("@xpath:") else (base[5:].strip() if base.startswith("@css:") else base)
                main, attr = _split_css_attr(sel)
                nodes = []
                if base.startswith("@xpath:"):
                    try:
                        res = doc.html.xpath(sel)
                    except Exception as e:
                        raise SelectorError(f"XPath 执行失败：{e}")
                    nodes = [r for r in res if isinstance(r, etree._Element)]
                    attr = None
                    if res and not nodes:
                        text = "\n".join(str(r) for r in res if isinstance(r, str))
                else:
                    if doc.is_json and not base.startswith("@css:"):
                        vals = json_query(doc.json_data(), sel)
                        if vals:
                            v = vals[0]
                            raw = v if isinstance(v, str) else _val_to_str(v)
                            text = _html_string_to_text(raw) if "<" in raw else raw
                        nodes = []
                    else:
                        nodes, attr = _css_select(doc.html, sel, relative=False)
                if nodes:
                    if attr == "html":
                        for el in nodes:
                            text += "\n" + html_to_text(el)
                    elif attr in (None, "", "text", "ownText"):
                        for el in nodes:
                            text += "\n" + html_to_text(el)
                    else:
                        text = ""
            else:
                raise SelectorError(f"正文规则不支持的前缀：{base.split(':', 1)[0]}")
        except SelectorError:
            raise
        except Exception as e:
            raise SelectorError(f"正文规则执行出错：{e}")
        if posts:
            text = _apply_post(text, posts)
        text = _paragraphs(text)
        if text:
            return text
    return ""


# ---------------------------------------------------------------------------
# 规则语法检查（保存书源时的静态校验）
# ---------------------------------------------------------------------------

def check_rule(rule: str, is_list: bool = False) -> list[str]:
    """静态检查规则字符串，返回问题列表（空列表表示通过）。"""
    problems: list[str] = []
    rule = str(rule or "").strip()
    if not rule:
        return problems
    try:
        alts = split_alt(rule)
    except Exception as e:
        return [str(e)]
    for alt in alts:
        base, _posts = split_post(alt)
        base = base.strip()
        if not base:
            continue
        try:
            if base.startswith("tpl:") or ("{{" in base and "}}" in base):
                tpl = base[4:] if base.startswith("tpl:") else base
                for expr in _TPL_RE.findall(tpl):
                    parts = _split_filters(expr)
                    if parts and parts[0].startswith(("@", "$")):
                        check_rule(parts[0])
                continue
            if base in ("@raw", "@html", "@text"):
                continue
            if re.fullmatch(r"@(?:ownText|[\w\-:.]+)", base):  # 元素属性后缀：@href / @src / @data-xx
                continue
            if base.startswith("@json:") or (base.startswith("$") and not base.startswith("@xpath:")):
                path = base[6:].strip() if base.startswith("@json:") else base
                _parse_json_path(path)
            elif base.startswith("@xpath:"):
                etree.XPath(base[7:].strip())
            elif base.startswith("@regex:"):
                _compile_rx(base[7:].strip())
            elif base.startswith("@css:") or not base.startswith("@"):
                sel = base[5:].strip() if base.startswith("@css:") else base
                main, _attr = _split_css_attr(sel)
                if is_list:
                    _css_to_xpath(main)
                elif main:
                    _css_to_xpath(main)
            else:
                problems.append(f"未知的选择器前缀：{base.split(':', 1)[0]}")
        except SelectorError as e:
            problems.append(str(e))
        except Exception as e:
            problems.append(f"规则语法错误 {alt!r}：{e}")
    return problems