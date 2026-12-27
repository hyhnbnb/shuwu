"""书源配置：规范化、校验、模板、导入导出解析、Legado（阅读）书源字段转换。"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field

from .errors import SourceConfigError
from .selectors import SelectorError, check_rule, split_alt, split_post

SCHEMA_VERSION = 1
SOURCE_FIELDS = ("schema", "id", "name", "version", "group", "enabled", "lang", "description",
                 "baseUrl", "updateUrl", "testKeyword", "request", "search", "detail", "toc", "content")

_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{2,48}$")


class UnsupportedRule(Exception):
    """Legado 规则使用了暂不支持的写法（如 JavaScript）。"""


def _num(v, lo, hi, default):
    try:
        x = float(v)
    except Exception:
        return default
    x = max(lo, min(hi, x))
    return int(x) if float(x).is_integer() else x


# ---------------------------------------------------------------------------
# 规范化
# ---------------------------------------------------------------------------

def make_source_id(name: str, base_url: str = "") -> str:
    return "src-" + hashlib.sha1(f"{name}|{base_url}".encode("utf-8")).hexdigest()[:8]


def normalize_source(raw: dict) -> dict:
    """补齐默认值并做类型清理，返回新的书源配置（不修改原对象）。"""
    if not isinstance(raw, dict):
        raise SourceConfigError("书源必须是一个 JSON 对象")
    s = copy.deepcopy(raw)
    s["schema"] = SCHEMA_VERSION

    name = str(s.get("name") or "").strip()
    s["name"] = name
    sid = str(s.get("id") or "").strip()
    if not sid:
        sid = make_source_id(name, str(s.get("baseUrl") or ""))
    s["id"] = sid
    s["version"] = str(s.get("version") or "1.0.0").strip()
    s["group"] = str(s.get("group") or "").strip()
    s["description"] = str(s.get("description") or "").strip()
    s["lang"] = str(s.get("lang") or "zh").strip() or "zh"
    s["enabled"] = bool(s.get("enabled", True))
    s["baseUrl"] = str(s.get("baseUrl") or "").strip().rstrip("/")
    s["updateUrl"] = str(s.get("updateUrl") or "").strip()
    s["testKeyword"] = str(s.get("testKeyword") or "").strip()

    req = s.get("request")
    if not isinstance(req, dict):
        req = {}
    headers = req.get("headers")
    if not isinstance(headers, dict):
        headers = {}
    s["request"] = {
        "headers": {str(k): str(v) for k, v in headers.items()},
        "timeout": _num(req.get("timeout", 15), 1, 120, 15),
        "retries": _num(req.get("retries", 2), 0, 5, 2),
        "delay": _num(req.get("delay", 0), 0, 10, 0),
        "encoding": str(req.get("encoding") or "auto"),
    }
    for key in ("search", "detail", "toc", "content"):
        v = s.get(key)
        if not isinstance(v, dict):
            s[key] = {}
            continue
        v = dict(v)
        fields = v.get("fields")
        if not isinstance(fields, dict):
            fields = {}
        v["fields"] = {str(k): ("" if val is None else str(val)) for k, val in fields.items()}
        for k in ("url", "list", "content", "method", "body"):
            if k in v and v[k] is None:
                v[k] = ""
        s[key] = v
    return s


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

_RULE_FIELDS = {
    "search": {"url": False, "list": True, "fields.name": False, "fields.author": False,
               "fields.bookUrl": False, "fields.coverUrl": False, "fields.intro": False,
               "fields.latest": False},
    "detail": {"url": False, "fields.name": False, "fields.author": False, "fields.coverUrl": False,
               "fields.intro": False, "fields.status": False, "fields.wordCount": False,
               "fields.lastChapter": False, "fields.tocUrl": False, "fields.contentUrl": False},
    "toc": {"url": False, "list": True, "fields.title": False, "fields.url": False},
    "content": {"url": False, "content": False},
}


def _get_dotted(d: dict, path: str):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict):
            return ""
        cur = cur.get(part)
    return cur if isinstance(cur, str) else ""


def validate_source(spec: dict) -> list[str]:
    """校验书源配置，返回问题列表（中文）。空列表表示通过。"""
    errs: list[str] = []
    if not isinstance(spec, dict):
        return ["书源必须是一个 JSON 对象"]
    if not _ID_RE.match(str(spec.get("id") or "")):
        errs.append("id 需为 2–48 位字母、数字、下划线、短横线或点（用于持久化标识）")
    if not str(spec.get("name") or "").strip():
        errs.append("缺少书源名称 name")
    base = str(spec.get("baseUrl") or "")
    if not re.match(r"^https?://[^\s/]+", base):
        errs.append("baseUrl 必须以 http:// 或 https:// 开头")
    if spec.get("updateUrl") and not re.match(r"^https?://", str(spec.get("updateUrl"))):
        errs.append("updateUrl 必须为空或以 http(s):// 开头")

    search = spec.get("search") if isinstance(spec.get("search"), dict) else {}
    if not str(search.get("url") or "").strip():
        errs.append("缺少搜索地址 search.url")
    if not str(search.get("list") or "").strip():
        errs.append("缺少搜索结果列表规则 search.list")
    sf = search.get("fields") if isinstance(search.get("fields"), dict) else {}
    if not sf.get("name"):
        errs.append("缺少书名规则 search.fields.name")
    if not sf.get("bookUrl"):
        errs.append("缺少书籍地址规则 search.fields.bookUrl")

    content = spec.get("content") if isinstance(spec.get("content"), dict) else {}
    if not str(content.get("content") or "").strip():
        errs.append("缺少正文规则 content.content（抓取整本纯文本可用 @raw 或 @json:$.content）")

    eng = str(spec.get("engine") or "").strip().lower()
    if eng and eng != "fanqie":
        errs.append(f"未知的内置引擎 engine={eng!r}（目前只支持 fanqie）")

    toc = spec.get("toc") if isinstance(spec.get("toc"), dict) else {}
    if str(toc.get("list") or "").strip():
        tf = toc.get("fields") if isinstance(toc.get("fields"), dict) else {}
        if not tf.get("url"):
            errs.append("已配置目录列表规则，但缺少章节地址字段 toc.fields.url")

    # 选择器语法静态检查
    for section, fields in _RULE_FIELDS.items():
        cfg = spec.get(section)
        if not isinstance(cfg, dict):
            continue
        for path, is_list in fields.items():
            if path == "url":
                continue  # url 是地址模板（不一定是选择器规则），不按选择器语法检查
            rule = _get_dotted(cfg, path)
            if not rule:
                continue
            for prob in check_rule(rule, is_list=is_list):
                errs.append(f"{section}.{path} 规则语法错误：{prob}")
    return errs


# ---------------------------------------------------------------------------
# Legado（阅读）书源转换
# ---------------------------------------------------------------------------

def looks_like_legado(obj: dict) -> bool:
    return isinstance(obj, dict) and ("bookSourceName" in obj or "bookSourceUrl" in obj) and (
        "ruleSearch" in obj or "searchUrl" in obj or "bookSourceType" in obj)


def _strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


_LEGADO_TAGS = frozenset("""a abbr article aside audio b big blockquote body br button canvas caption
center cite code col colgroup dd del div dl dt em embed fieldset figcaption figure font footer form
frame h1 h2 h3 h4 h5 h6 head header hr html i iframe img input ins label legend li link main map
mark meta nav noscript object ol optgroup option p param pre q s samp script section select small
source span strike strong style sub summary sup table tbody td textarea tfoot th thead time tr
track tt u ul var video wbr""".split())

# Legado 末段「提取器」关键字 -> 本引擎的属性名（空串表示默认取文本）
_LEGADO_EXTRACTORS = {
    "text": "", "textnodes": "text", "owntext": "ownText", "html": "html", "all": "html",
    "outerhtml": "html", "innerhtml": "html", "texthtml": "html",
}

# 常见「末段是属性名」的写法（避免与同名 HTML 标签混淆，如 @title）
_LEGADO_ATTRS = frozenset("""href src content value title alt poster style class id rel type name
placeholder action onclick target width height colspan rowspan data-src data-original data-lazy-src
data-echo data-original-src""".split())

_LEGADO_IDX = (
    (re.compile(r"^(.*?)?!(-?\d+(?::-?\d+)*)$"), True),
    (re.compile(r"^(.*?)?\.(-?\d+(?::-?\d+)*)$"), False),
    (re.compile(r"^(.*?)?:(-?\d+(?::-?\d+)*)$"), False),
)


def _split_legado_at(s: str) -> list[str]:
    """按顶层 @ 拆分 Legado 规则（忽略 [] () {} 与引号内部）。"""
    parts, buf, depth, q = [], [], 0, None
    for ch in s:
        if q:
            buf.append(ch)
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
            buf.append(ch)
        elif ch in "[({":
            depth += 1
            buf.append(ch)
        elif ch in "])}":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "@" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p.strip() for p in parts]


def _take_legado_index(step: str) -> tuple[str, str | None, bool]:
    """拆出步骤末尾的 Legado 索引写法（.0 / .-1 / !0:1:2 / 1:3:5）。返回 (前缀, 索引串, 是否排除)。"""
    for rx, exc in _LEGADO_IDX:
        m = rx.match(step)
        if not m:
            continue
        pre, spec = (m.group(1) or "").strip(), m.group(2)
        if not pre or "(" in spec:
            continue
        if pre.endswith(("class.", "tag.", "id.", "text.", ".", "#", "!")):
            continue
        return pre, spec, exc
    return step, None, False


def _legado_step_to_css(step: str) -> str:
    """把一个 Legado 步骤（class.xxx / tag.xxx / id.xxx / text.xxx / 原生 CSS + 索引）转成 CSS 选择器。"""
    step = step.strip()
    if not step:
        raise UnsupportedRule("空的选择器步骤")
    pre, spec, exc = _take_legado_index(step)
    m = re.match(r"^(class|tag|id|text)\.(.+)$", pre)
    if m:
        kind, rest = m.group(1), m.group(2).strip()
        if kind == "class":
            css = "." + rest.replace(" ", ".")
        elif kind == "tag":
            css = rest.replace(" ", ".")
        elif kind == "id":
            css = "#" + rest
        else:  # text.xxx：取包含指定文本的元素
            css = "*:contains(%s)" % rest
    elif pre == "children":
        css = "*"
    else:
        css = pre
    if spec:
        nums = [int(x) for x in spec.split(":") if x not in ("", "-")]
        if not nums:
            raise UnsupportedRule(f"无法解析的索引写法 {step!r}")
        css += (":idx(!" if exc else ":idx(") + ",".join(str(k) for k in nums) + ")"
    return css


def _legado_one(alt: str) -> str:
    """把一条 Legado 选择器（单个备选，含 ## 后处理）转成本引擎规则。"""
    post_suffix = ""
    first = alt.find("##")
    if first >= 0:
        post_suffix = alt[first:]
        base = alt[:first].strip()
    else:
        base = alt.strip()
    if not base:
        return "" + post_suffix
    if "<js>" in base or base.startswith(("@js:", "JS:")):
        raise UnsupportedRule("包含 JavaScript 规则")
    if "@get:" in base or "@put:" in base or "{{" in base:
        raise UnsupportedRule("含 @put/@get 变量或模板，暂不支持")
    if "&&" in base:
        raise UnsupportedRule("含 && 交集规则")
    out = ""
    low_base = base.lower()
    if low_base.startswith("@css:"):
        out = "@css:" + base[5:].strip()          # 兼容 @CSS: 大写写法
    elif low_base.startswith("@json:") or base.startswith("$.") or base.startswith("$["):
        out = "@json:" + (base[6:].strip() if low_base.startswith("@json:") else base)
    elif low_base.startswith("@xpath:"):
        out = "@xpath:" + base[7:].strip()        # 兼容 @XPath: 写法
    elif base.startswith("//") or base.startswith("./") or base.startswith("/html"):
        out = "@xpath:" + base
    else:
        if re.search(r"<[A-Za-z/]", base):
            raise UnsupportedRule("包含 HTML 片段拼接")
        steps = [p for p in _split_legado_at(base) if p != ""]  # 允许以 @ 开头（前导空步骤）
        if not steps:
            raise UnsupportedRule("缺少元素选择部分")
        # 末段：提取器 / 属性名 / 仍是元素步骤
        last = steps[-1]
        low = last.lower()
        attr: str | None = None
        if low in _LEGADO_EXTRACTORS:
            attr = _LEGADO_EXTRACTORS[low]
            steps = steps[:-1]
        elif re.match(r"^(class|tag|id|text|children)(\.|$)", last) or any(c in last for c in ".#[]:! "):
            pass  # 含 CSS 语法 / Legado 前缀：末段本身就是元素步骤（如 li!0:1:2:3:4@a、tag.li.book-item）
        elif re.fullmatch(r"[A-Za-z_][\w\-]*", last):
            if low in _LEGADO_TAGS and low not in _LEGADO_ATTRS:
                pass  # 纯标签名（如 h4 / a）：元素步骤
            else:
                attr = last  # href / src / content / data-src / _src / title ...
                steps = steps[:-1]
        # 其余情况：末段本身是元素步骤
        if not steps:
            # 只有属性：相对当前节点取值
            if attr in (None, "", "text"):
                return "@text" + post_suffix
            return "@" + attr + post_suffix
        css = " ".join(_legado_step_to_css(s) for s in steps)
        out = "@css:" + css + ("@" + attr if attr else "")
    return out + post_suffix


def _legado_rule(sel, label: str, warnings: list[str], *, critical: bool = False) -> str:
    if sel is None:
        return ""
    s = str(sel).strip()
    if not s:
        return ""
    if "<js>" in s or "@js:" in s:
        if critical:
            raise SourceConfigError(f"{label} 使用了暂不支持的 JavaScript 规则，无法导入")
        warnings.append(f"{label}：含 JavaScript 规则，未转换")
        return ""
    out = []
    for alt in split_alt(s):
        try:
            r = _legado_one(alt)
            if r:
                out.append(r)
        except UnsupportedRule as e:
            if critical:
                raise SourceConfigError(f"{label} 无法转换（{e}），该字段为必需项")
            warnings.append(f"{label}：部分规则未转换（{e}）")
    return " || ".join(out)


def _legado_bool(v, default: bool = True) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("false", "0", "no", "off", ""):
            return False
        return True
    return default


def _parse_legado_opts(text: str) -> dict | None:
    """解析 Legado searchUrl 末尾的请求选项（JSON / JS 对象字面量 / Python 字典写法都尽量兼容）。"""
    import ast
    t = (text or "").strip()
    if not t.startswith("{"):
        return None
    try:
        v = json.loads(t)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    try:
        v = ast.literal_eval(t)
        if isinstance(v, dict):
            return {str(k): val for k, val in v.items()}
    except Exception:
        pass
    # 裸键：{ method: "post", body: "..." } -> 给键补上双引号
    t2 = re.sub(r'([{,]\s*)([A-Za-z_][\w\-]*)(\s*:)', r'\1"\2"\3', t)
    t2 = t2.replace("'", '"') if '"' not in t2 else t2
    try:
        v = json.loads(t2)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    return None


def convert_legado_source(src: dict) -> tuple[dict, list[str]]:
    """把 Legado（阅读）书源对象转换为本应用的书源配置。返回 (spec, warnings)。"""
    if not looks_like_legado(src):
        raise SourceConfigError("不是 Legado 书源格式")
    warnings: list[str] = []
    btype = str(src.get("bookSourceType", 0) or 0).strip()
    if btype not in ("0", "None", ""):
        kind_txt = {"1": "音频/听书", "2": "图片/漫画", "3": "文件", "4": "文件"}.get(btype, btype)
        raise SourceConfigError(f"该 Legado 书源的类型是「{kind_txt}」（bookSourceType={btype}），本应用只支持文本类书源")
    name = str(src.get("bookSourceName") or "未命名书源").strip()
    url = str(src.get("bookSourceUrl") or "").strip().split("#")[0].rstrip("/")
    sid = "legado-" + hashlib.sha1(f"{name}|{url}".encode("utf-8")).hexdigest()[:8]

    # 搜索地址与请求选项
    raw_search_url = str(src.get("searchUrl") or "").strip()
    if not raw_search_url:
        raise SourceConfigError("Legado 书源缺少 searchUrl")
    method, body, charset, extra_headers = "GET", "", "", {}
    m = re.search(r",\s*(\{.*\})\s*$", raw_search_url, re.S)
    if m:
        opts = _parse_legado_opts(m.group(1))
        if opts is None:
            warnings.append("searchUrl 末尾的请求选项无法解析，已按 GET 处理")
        else:
            method = str(opts.get("method") or "GET").upper()
            body = str(opts.get("body") or "")
            charset = str(opts.get("charset") or "")
            if isinstance(opts.get("headers"), dict):
                extra_headers = {str(k): str(v) for k, v in opts["headers"].items()}
        raw_search_url = raw_search_url[:m.start()].strip()

    # Legado 顶层 header（JSON 字符串）：并入请求头，供搜索/详情/目录/正文共用
    raw_header = src.get("header")
    if raw_header:
        hdr = None
        if isinstance(raw_header, dict):
            hdr = raw_header
        else:
            try:
                hdr = json.loads(str(raw_header))
            except Exception:
                hdr = None
        if isinstance(hdr, dict):
            merged = {str(k).strip(): str(v) for k, v in hdr.items() if str(k).strip()}
            merged.update(extra_headers)
            extra_headers = merged
        else:
            warnings.append("书源 header 字段不是有效的 JSON，已忽略")

    def conv_url(u: str) -> str:
        return (u.replace("{{searchKey}}", "{{key|url}}")
                 .replace("{{key}}", "{{key|url}}")
                 .replace("{{searchPage}}", "{{page}}")
                 .replace("{{searchPage-1}}", "{{page-1}}")
                 .replace("{{searchKey|url}}", "{{key|url}}"))

    search_url = conv_url(raw_search_url)
    search_body = conv_url(body)

    rs = src.get("ruleSearch") if isinstance(src.get("ruleSearch"), dict) else {}
    ri = src.get("ruleBookInfo") if isinstance(src.get("ruleBookInfo"), dict) else {}
    rt = src.get("ruleToc") if isinstance(src.get("ruleToc"), dict) else {}
    rc = src.get("ruleContent") if isinstance(src.get("ruleContent"), dict) else {}

    search_list = _legado_rule(rs.get("bookList"), "ruleSearch.bookList", warnings, critical=True)
    search_fields = {
        "name": _legado_rule(rs.get("name"), "ruleSearch.name", warnings, critical=True),
        "author": _legado_rule(rs.get("author"), "ruleSearch.author", warnings),
        "bookUrl": _legado_rule(rs.get("bookUrl"), "ruleSearch.bookUrl", warnings, critical=True),
        "coverUrl": _legado_rule(rs.get("coverUrl"), "ruleSearch.coverUrl", warnings),
        "intro": _legado_rule(rs.get("intro"), "ruleSearch.intro", warnings),
        "latest": _legado_rule(rs.get("lastChapter"), "ruleSearch.lastChapter", warnings),
    }

    detail_fields = {}
    for k_src, k_dst in (("name", "name"), ("author", "author"), ("coverUrl", "coverUrl"),
                         ("intro", "intro"), ("wordCount", "wordCount"), ("lastChapter", "lastChapter"),
                         ("tocUrl", "tocUrl")):
        r = _legado_rule(ri.get(k_src), f"ruleBookInfo.{k_src}", warnings)
        if r:
            detail_fields[k_dst] = r
    if rc.get("content") is None:
        raise SourceConfigError("Legado 书源缺少正文规则 ruleContent.content")
    content_rule = _legado_rule(rc.get("content"), "ruleContent.content", warnings, critical=True)

    toc_list = _legado_rule(rt.get("chapterList"), "ruleToc.chapterList", warnings)
    toc_fields = {}
    if toc_list:
        toc_fields["title"] = _legado_rule(rt.get("chapterName"), "ruleToc.chapterName", warnings)
        toc_fields["url"] = _legado_rule(rt.get("chapterUrl"), "ruleToc.chapterUrl", warnings, critical=True)

    encoding = charset or "auto"
    spec = {
        "schema": SCHEMA_VERSION,
        "id": sid,
        "name": name,
        "version": str(src.get("bookSourceVersion") or "1.0.0"),
        "group": str(src.get("bookSourceGroup") or "Legado 导入").replace(",", " / "),
        "enabled": _legado_bool(src.get("enabled", True)),
        "lang": "zh",
        "description": _strip_tags(str(src.get("bookSourceComment") or ""))[:200],
        "baseUrl": url,
        "testKeyword": "",
        "request": {"headers": extra_headers, "timeout": 15, "retries": 2, "delay": 0.2,
                    "encoding": encoding},
        "search": {"url": search_url, "method": method, "body": search_body,
                   "list": search_list, "fields": search_fields},
        "detail": {"url": "{{bookUrl}}", "fields": detail_fields},
        "toc": {"url": "", "list": toc_list, "fields": toc_fields},
        "content": {"url": "{{chapterUrl}}", "content": content_rule},
    }
    # 额外的正文替换规则（Legado 的 replaceRegex）：只提示，不自动合并
    rep = rc.get("replaceRegex")
    if rep and "<js>" not in str(rep) and "##" in str(rep):
        warnings.append("ruleContent.replaceRegex 未自动合并，可按需写入 content.content 的 ## 后处理段")
    return spec, warnings


# ---------------------------------------------------------------------------
# 模板（新建书源时使用）
# ---------------------------------------------------------------------------

def source_template(kind: str = "json") -> dict:
    base_common = {
        "schema": SCHEMA_VERSION,
        "version": "1.0.0",
        "group": "自定义",
        "enabled": True,
        "lang": "zh",
        "request": {"headers": {}, "timeout": 15, "retries": 2, "delay": 0.1, "encoding": "auto"},
        "testKeyword": "",
        "updateUrl": "",
    }
    if kind == "html":
        spec = {
            **base_common,
            "id": "my-html-source",
            "name": "新建 HTML 书源",
            "description": "示例：从 HTML 网页搜索结果、详情页、目录页与正文页提取内容。请把 baseUrl 和各选择器改成目标站点的实际结构。",
            "baseUrl": "https://example.com",
            "search": {
                "url": "/search?q={{key|url}}&page={{page}}",
                "list": "@css:.book-list > li",
                "fields": {
                    "name": "@css:h3 a@text",
                    "author": "@css:p.author@text##^作者[:：]\\s*##",
                    "bookUrl": "@css:h3 a@href",
                    "coverUrl": "@css:img.cover@src",
                    "intro": "@css:p.intro@text",
                    "latest": "@css:span.latest@text",
                },
            },
            "detail": {
                "url": "{{bookUrl}}",
                "fields": {
                    "name": "@css:h1#book-name@text",
                    "author": "@css:span.author@text",
                    "coverUrl": "@css:img.cover@src",
                    "intro": "@css:div.intro@text",
                    "status": "@css:li.status@text",
                    "wordCount": "@css:li.words@text",
                    "lastChapter": "@css:li.latest@text",
                    "tocUrl": "@css:a.toc-link@href",
                },
            },
            "toc": {"url": "{{tocUrl}}", "list": "@css:#list dd a",
                    "fields": {"title": "@text", "url": "@href"}},
            "content": {"url": "{{chapterUrl}}", "content": "@css:div#content"},
        }
    elif kind == "blank":
        spec = {
            **base_common,
            "id": "my-source",
            "name": "新建书源",
            "description": "空白书源模板：请填写 baseUrl 与各规则。规则语法见「规则说明」。",
            "baseUrl": "https://example.com",
            "search": {"url": "/search?q={{key|url}}&page={{page}}", "list": "", "fields": {
                "name": "", "author": "", "bookUrl": "", "coverUrl": "", "intro": "", "latest": ""}},
            "detail": {"url": "{{bookUrl}}", "fields": {}},
            "toc": {"url": "", "list": "", "fields": {"title": "", "url": ""}},
            "content": {"url": "{{chapterUrl}}", "content": ""},
        }
    else:  # json
        spec = {
            **base_common,
            "id": "my-json-source",
            "name": "新建 JSON 书源",
            "description": "示例：从 JSON 接口的搜索、详情、目录与正文接口提取内容。请把 baseUrl 与 JSONPath 改成实际接口的字段。",
            "baseUrl": "http://127.0.0.1:8765",
            "search": {
                "url": "/api/search?q={{key|url}}&page={{page}}",
                "list": "@json:$.books[*]",
                "fields": {
                    "name": "@json:$.title",
                    "author": "@json:$.author",
                    "bookUrl": "tpl:/api/book/{{@json:$.id}}",
                    "coverUrl": "@json:$.cover",
                    "intro": "@json:$.intro",
                    "latest": "@json:$.latestChapter",
                },
            },
            "detail": {
                "url": "{{bookUrl}}",
                "fields": {
                    "name": "@json:$.title",
                    "author": "@json:$.author",
                    "coverUrl": "@json:$.cover",
                    "intro": "@json:$.intro",
                    "status": "@json:$.status",
                    "wordCount": "@json:$.words",
                    "lastChapter": "@json:$.latestChapter",
                },
            },
            "toc": {"url": "{{bookUrl}}", "list": "@json:$.chapters[*]",
                    "fields": {"title": "@json:$.title", "url": "@json:$.url"}},
            "content": {"url": "{{chapterUrl}}", "content": "@json:$.content"},
        }
    return spec


# ---------------------------------------------------------------------------
# 导入解析
# ---------------------------------------------------------------------------

@dataclass
class ParsedSource:
    spec: dict | None
    origin: str = "shuwu"           # shuwu | legado
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    raw_name: str = ""


def _parse_one(obj, origin_hint: str = "") -> ParsedSource:
    raw_name = ""
    if isinstance(obj, dict):
        raw_name = str(obj.get("name") or obj.get("bookSourceName") or "").strip()[:40]
    if not isinstance(obj, dict):
        return ParsedSource(None, error="条目不是 JSON 对象", raw_name=raw_name)
    warnings: list[str] = []
    origin = "shuwu"
    try:
        if looks_like_legado(obj):
            origin = "legado"
            spec, warnings = convert_legado_source(obj)
            spec = normalize_source(spec)
        else:
            spec = normalize_source(obj)
    except SourceConfigError as e:
        return ParsedSource(None, origin=origin if looks_like_legado(obj) else "shuwu",
                            error=e.message, raw_name=raw_name)
    except Exception as e:
        return ParsedSource(None, error=f"解析失败：{type(e).__name__}: {e}", raw_name=raw_name)
    errs = validate_source(spec)
    if errs:
        return ParsedSource(spec, origin=origin, warnings=warnings, error="；".join(errs[:3]),
                            raw_name=spec.get("name") or raw_name)
    return ParsedSource(spec, origin=origin, warnings=warnings, raw_name=spec.get("name") or raw_name)


def parse_import_text(text: str) -> tuple[list[ParsedSource], list[str]]:
    """解析导入文本（单个书源 / 数组 / {sources:[...]} / JSON 行），返回 (结果列表, 全局错误)。"""
    errors: list[str] = []
    if text is None:
        return [], ["内容为空"]
    text = str(text).lstrip("\ufeff").strip()
    if not text:
        return [], ["内容为空"]
    objs = None
    try:
        objs = json.loads(text)
    except Exception:
        # 尝试 JSON 行
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        parsed = []
        for i, ln in enumerate(lines, 1):
            try:
                parsed.append(json.loads(ln))
            except Exception:
                errors.append(f"第 {i} 行不是有效的 JSON")
        if parsed:
            objs = parsed
        else:
            return [], ["不是有效的 JSON 文本（请检查内容是否完整）"]
    if isinstance(objs, dict) and isinstance(objs.get("sources"), list):
        objs = objs["sources"]
    elif isinstance(objs, dict):
        objs = [objs]
    elif not isinstance(objs, list):
        return [], ["JSON 顶层必须是对象或数组"]
    results = [_parse_one(o) for o in objs]
    if not results:
        errors.append("没有找到任何书源条目")
    return results, errors


def export_sources(specs: list[dict]) -> str:
    return json.dumps(specs, ensure_ascii=False, indent=2)


def spec_version_cmp(new: str, old: str) -> int:
    """粗略比较版本号：返回 1 新版本更新、0 相同、-1 更旧（无法比较按不同处理）。"""

    def nums(v):
        return [int(x) for x in re.findall(r"\d+", str(v or ""))]

    a, b = nums(new), nums(old)
    if not a or not b:
        return 0 if str(new) == str(old) else 1
    n = max(len(a), len(b))
    a += [0] * (n - len(a))
    b += [0] * (n - len(b))
    if a > b:
        return 1
    if a < b:
        return -1
    return 0 if str(new) == str(old) else 1