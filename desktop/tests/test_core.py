"""核心引擎测试：选择器、书源校验/导入、搜索去重、详情/目录/正文、错误分类、健康冷却。"""

import json
import socket
import time

import pytest

from conftest import ROOT, make_demo_sources
from ebook_downloader.core import engine, source as S, selectors as sel
from ebook_downloader.core.engine import SearchSession, SourceHealth, dedupe_offers, norm_author, norm_title


# --------------------------------------------------------------------------- 选择器

def test_jsonpath_and_css_selectors():
    j = {"results": [{"id": 1, "title": "A", "authors": [{"name": "X"}], "formats": {"image/jpeg": "/img/1.jpg"}},
                     {"id": 2, "title": "B", "authors": []}]}
    d = sel.Doc(json.dumps(j), "http://h/api")
    assert len(sel.select_list(d, "@json:$.results[*]")) == 2
    assert sel.extract_scalar(d, "@json:$.results[0].authors[0].name") == "X"
    assert sel.extract_scalar(d, "@json:$.results[0].formats['image/jpeg']") == "/img/1.jpg"
    assert sel.extract_scalar(d, "@json:$.results[1].title") == "B"
    assert sel.json_query(j, "$..name") == ["X"]

    h = sel.Doc("""<html><head><style>.x{color:red}</style></head><body>
      <ul class="book-list"><li class="book-item"><h3><a href="/b/1.html">《星海拾遗》</a></h3>
      <p class="author">作者：林见鹿</p></li>
      <li class="book-item"><h3><a href="/b/2.html">《山城旧事》</a></h3><p class="author">作者：顾南舟</p></li></ul>
      <div id="list"><dd><a href="/c/0.html">第一章 潮声</a></dd><dd class="vip"><a href="/c/1.html">第二章 归途</a></dd></div>
      <div id="content"><p>第一段<br/>换行</p><p>第二段 &amp; 结束</p><script>bad()</script></div>
    </body></html>""", "http://h/html")
    items = sel.select_list(h, "@css:ul.book-list > li.book-item")
    assert len(items) == 2
    assert sel.extract_scalar(items[0], "@css:h3 a@text##^《(.*)》$##$1") == "星海拾遗"
    assert sel.extract_scalar(items[0], "@css:h3 a@href") == "/b/1.html"
    assert sel.extract_scalar(items[0], "p.author@text##^作者[:：]##") == "林见鹿"
    assert sel.extract_scalar(h, "@css:#list dd a@text") == "第一章 潮声"
    assert sel.extract_scalar(h, "@css:#list dd.0 a@text") == "第一章 潮声"
    assert sel.extract_scalar(h, "@css:#list dd.1 a@text") == "第二章 归途"
    assert sel.extract_scalar(h, "@xpath://dd[@class='vip']/a/@href") == "/c/1.html"
    assert sel.extract_scalar(h, "@css:.not-exist || @css:#list dd.vip a@text") == "第二章 归途"
    assert sel.extract_scalar(h, "@regex:第二章\\s*([^<]+)") == "归途"
    assert sel.extract_scalar(h, "@regex:第二章\\s*[^<]+") == "第二章 归途"
    assert sel.extract_content(h, "@css:div#content") == "第一段\n换行\n第二段 & 结束"
    assert sel.extract_content(h, "@css:div#content@html") == "第一段\n换行\n第二段 & 结束"
    assert sel.check_rule("@css:ul.book-list > li") == []
    assert sel.check_rule("@json:$.results[*]") == []
    assert sel.check_rule("@css:div[[") != []


def test_templates_and_absolutize():
    assert sel.render_template("/s?q={{key}}&p={{page}}", {"key": "三 体", "page": 2}, url_mode=True) == "/s?q=%E4%B8%89%20%E4%BD%93&p=2"
    assert sel.render_template("/s?q={{key|raw}}", {"key": "三 体"}, url_mode=True) == "/s?q=三 体"
    assert sel.absolutize("/api/book/1", "http://127.0.0.1:8765/api/search?q=x") == "http://127.0.0.1:8765/api/book/1"
    assert sel.absolutize("https://a.com/b", "http://x/") == "https://a.com/b"


# --------------------------------------------------------------------------- 书源校验 / 导入

def test_demo_sources_valid(sources):
    for s in sources:
        spec = S.normalize_source(s)
        assert S.validate_source(spec) == [], spec["name"]
        assert S.normalize_source(spec) == spec  # 幂等


def test_legado_conversion_and_import():
    text = (ROOT / "examples" / "legado_sample.json").read_text(encoding="utf-8")
    items, errs = S.parse_import_text(text)
    assert errs == [] and len(items) == 1
    it = items[0]
    assert it.error == "" and it.origin == "legado"
    spec = it.spec
    assert spec["id"].startswith("legado-")
    assert spec["search"]["list"] == "@css:.book-list li.book-item"
    assert spec["search"]["fields"]["bookUrl"] == "@css:h3 a@href"
    assert spec["toc"]["fields"]["url"] == "@href"
    assert spec["toc"]["fields"]["title"] == "@text"

    # JS 规则为必需字段时拒绝导入
    bad = {"bookSourceName": "JS 源", "bookSourceUrl": "https://x.com", "searchUrl": "/s?q={{key}}",
           "ruleSearch": {"bookList": "<js>getList()</js>", "name": "tag.a@text", "bookUrl": "tag.a@href"},
           "ruleToc": {"chapterList": "li", "chapterName": "text", "chapterUrl": "href"},
           "ruleContent": {"content": "id.content@html"}}
    items, errs = S.parse_import_text(json.dumps([bad]))
    assert items[0].error and "JavaScript" in items[0].error

    # 混合导入：新增 + 无效条目
    valid_demo = json.loads((ROOT / "examples" / "demo_sources.json").read_text(encoding="utf-8"))
    mixed = json.dumps({"sources": valid_demo + [{"name": "坏源", "baseUrl": "ftp://x"}]})
    items, errs = S.parse_import_text(mixed)
    assert len(items) == 3
    assert items[0].error == "" and items[1].error == "" and items[2].error != ""


def test_legado_default_rule_syntax_conversion():
    """Legado 默认规则语法：原生 CSS / class.tag 前缀 / 多索引 / 属性分类 / 请求选项。"""
    raw = {
        "bookSourceName": "默认语法测试", "bookSourceUrl": "https://demo.example.com", "bookSourceType": 0,
        "header": '{"User-Agent":"UA/1.0","Referer":"https://demo.example.com/"}',
        "searchUrl": "/search.html,{ 'method': 'POST', 'body': 'keyword={{key}}&p={{page-1}}', 'charset': 'gbk' }",
        "ruleSearch": {
            "bookList": ".book-item",
            "name": ".book-title@text", "author": "span.0@text", "bookUrl": "a.1@href",
            "coverUrl": "img@src", "intro": "dd.-2@text", "lastChapter": "a.-1@text",
            "kind": "span.-3:-4:-1@text",
        },
        "ruleBookInfo": {"name": "class.info@tag.h1@text", "tocUrl": "id.allchapter@tag.a.3@href",
                         "intro": "class.intro@textNodes"},
        "ruleToc": {"chapterList": "li!0:1:2:3:4@a", "chapterName": "text", "chapterUrl": "href"},
        "ruleContent": {"content": "#content@html"},
    }
    items, _ = S.parse_import_text(json.dumps([raw], ensure_ascii=False))
    it = items[0]
    assert not it.error, it.error
    sp = it.spec
    assert sp["request"]["headers"]["User-Agent"] == "UA/1.0"
    assert sp["search"]["method"] == "POST" and sp["search"]["body"] == "keyword={{key|url}}&p={{page-1}}"
    assert sp["request"]["encoding"] == "gbk"
    assert sp["search"]["list"] == "@css:.book-item"
    f = sp["search"]["fields"]
    assert f["author"] == "@css:span:idx(0)" and f["bookUrl"] == "@css:a:idx(1)@href"
    assert f["intro"] == "@css:dd:idx(-2)" and f["latest"] == "@css:a:idx(-1)"
    assert f["coverUrl"] == "@css:img@src"
    assert sp["detail"]["fields"]["tocUrl"] == "@css:#allchapter a:idx(3)@href"
    assert sp["toc"]["list"] == "@css:li:idx(!0,1,2,3,4) a"
    assert sp["content"]["content"] == "@css:#content@html"

    # 多索引 + 负数索引用法可以在 HTML 上实际求值
    from ebook_downloader.core import selectors as sel
    h = sel.Doc("<html><body><ul>" + "".join(
        f"<li><a href='/{i}'>{i}</a></li>" for i in range(1, 6)) + "</ul></body></html>", "http://h/")
    got = [sel.extract_scalar(n, "@text") for n in sel.select_list(h, "@css:ul li:idx(!0:1)")]
    assert got == ["3", "4", "5"]
    got = [sel.extract_scalar(n, "@text") for n in sel.select_list(h, "@css:ul li:idx(1:3)")]
    assert got == ["2", "4"]
    assert sel.extract_scalar(h, "@css:ul li:idx(-1)@text") == "5"

    # 模板里的简单算术
    assert sel.render_template("?p={{page-1}}", {"page": 3}) == "?p=2"
    assert sel.render_template("?o={{(page-1)*20}}", {"page": 3}) == "?o=40"

    # 非文本类 Legado 书源给出明确原因
    comic = dict(raw, bookSourceType=2)
    items, _ = S.parse_import_text(json.dumps([comic], ensure_ascii=False))
    assert items[0].error and "只支持文本类书源" in items[0].error


# --------------------------------------------------------------------------- 搜索 / 去重

def test_search_source_and_dedupe(sources):
    offers = []
    for s in sources:
        offers += engine.search_source(s, "星海", opts={})
    assert len(offers) == 2
    groups = dedupe_offers(offers, "星海")
    assert len(groups) == 1
    g = groups[0]
    assert g["title"] == "星海拾遗" and g["author"] == "林见鹿"
    assert len(g["offers"]) == 2 and g["sources"] == {"demo-json", "demo-html"}

    all_offers = []
    for s in sources:
        all_offers += engine.search_source(s, "", opts={})
    groups = dedupe_offers(all_offers, "")
    titles = {g["title"]: len(g["offers"]) for g in groups}
    # JSON: 1,2,3  HTML: 1,2,4  → 星海拾遗/山城旧事 各合并 2 条
    assert titles["星海拾遗"] == 2 and titles["山城旧事"] == 2
    assert titles["量子花园"] == 1 and titles["旧书店的猫"] == 1
    # 书名带书名号 / 作者带“作者：”前缀也能归一
    assert norm_title("《星海 拾遗》") == norm_title("星海拾遗")
    assert norm_author("作者：林见鹿") == norm_author("林见鹿")


def test_detail_toc_content_both_formats(sources):
    for s in sources:
        offers = engine.search_source(s, "星海", opts={})
        assert len(offers) == 1
        d = engine.fetch_book_detail(s, offers[0], opts={})
        assert d.name == "星海拾遗" and d.author == "林见鹿"
        assert d.status == "完结" and "3.6" in d.word_count
        assert len(d.chapters) == 6 and not d.single
        assert d.chapters[0].title == "第一章 潮声"
        assert d.chapters[0].url.startswith("http://127.0.0.1")
        text = engine.fetch_chapter_content(s, d.chapters[0].url, opts={})
        assert len(text) > 100 and "潮声" in text
        assert d.cover_url.endswith("/covers/1.png")


def test_single_chapter_mode(demo):
    s = make_demo_sources(demo)[0]
    s["toc"] = {"url": "", "list": "", "fields": {}}
    s["detail"]["fields"]["contentUrl"] = "tpl:/api/book/{{@json:$.id}}/chapter/0"
    offers = engine.search_source(s, "量子", opts={})
    d = engine.fetch_book_detail(s, offers[0], opts={})
    assert d.single and len(d.chapters) == 1 and d.chapters[0].title == "全文"
    text = engine.fetch_chapter_content(s, d.chapters[0].url, opts={})
    assert "量子花园" in text or "种子" in text


def test_test_source_report(sources, demo):
    rep = engine.test_source(sources[0], opts={})
    assert rep["ok"], rep
    assert [x["name"] for x in rep["steps"]] == ["配置校验", "搜索", "详情", "目录", "正文"]
    assert all(x["ok"] for x in rep["steps"])

    # 指向不可用端口的书源：测试应在“搜索”步骤失败并给出可读原因
    s = make_demo_sources(demo, retries=0, timeout=4.0)[0]
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    s["baseUrl"] = f"http://127.0.0.1:{dead_port}"
    rep = engine.test_source(s, opts={})
    assert not rep["ok"]
    failed = [x for x in rep["steps"] if not x["ok"]]
    assert failed and failed[0]["name"] == "搜索"
    assert "无法连接" in failed[0]["detail"] or "连接被拒绝" in failed[0]["detail"]


# --------------------------------------------------------------------------- 错误分类

def test_error_classification(sources, demo):
    s = sources[0]
    with pytest.raises(Exception) as ei:
        engine.search_source(s, "error500", opts={})
    assert ei.value.kind == "http" and ei.value.status == 500

    with pytest.raises(Exception) as ei:
        engine.search_source(s, "403", opts={})
    assert ei.value.kind == "http" and ei.value.status == 403

    with pytest.raises(Exception) as ei:
        engine.search_source(s, "badjson", opts={})
    assert ei.value.kind == "parse"

    assert engine.search_source(s, "empty", opts={}) == []

    # 超时（服务器睡 30 秒，客户端 0.6 秒超时；retries=0）
    st = make_demo_sources(demo, retries=0, timeout=0.6)[0]
    t0 = time.monotonic()
    with pytest.raises(Exception) as ei:
        engine.search_source(st, "timeout", opts={})
    assert ei.value.kind == "timeout" and time.monotonic() - t0 < 4

    # 端口不可达
    s2 = make_demo_sources(demo, retries=0, timeout=4.0)[0]
    s2["baseUrl"] = "http://127.0.0.1:1"
    with pytest.raises(Exception) as ei:
        engine.search_source(s2, "星海", opts={})
    assert ei.value.kind == "network"

    # 章节正文为空 → ContentEmptyError（parse 类）
    s3 = make_demo_sources(demo)[0]
    empty_book = s3
    empty_book["content"]["content"] = "@json:$.no_such_field"
    s3["search"]["fields"]["name"] = "tpl:星海"
    s3["search"]["fields"]["bookUrl"] = "tpl:/api/book/1/chapter/0"
    offers = engine.search_source(empty_book, "星海", opts={})
    with pytest.raises(Exception) as ei:
        engine.fetch_chapter_content(empty_book, offers[0].book_url, opts={})
    assert ei.value.kind == "empty" and "正文" in str(ei.value)


def test_search_session_partial_failure_and_health(sources, demo):
    broken = make_demo_sources(demo, retries=0, timeout=1.0)[0]
    broken["id"] = "broken-src"
    broken["name"] = "坏书源"
    broken["baseUrl"] = "http://127.0.0.1:1"
    health = SourceHealth(fail_threshold=2, cooldown=60)
    events = []
    sess = SearchSession("星海", [sources[0], broken], events=events.append, health=health, session_id="s1")
    offers = sess.run()
    assert len(offers) == 1 and offers[0].source_id == "demo-json"
    done = [e for e in events if e.get("kind") == "done"][0]
    assert done["stats"] == {"ok": 1, "failed": 1, "skipped": 0, "timed_out": 0}
    assert health.state("broken-src")["failures"] == 1
    health.record_fail("broken-src", "x")
    st = health.state("broken-src")
    assert st["cooling"] and st["failures"] == 2

    # 冷却中的书源在下一轮搜索中被跳过并给出提示
    events2 = []
    Session2 = SearchSession("星海", [sources[0], broken], events=events2.append, health=health, session_id="s2")
    Session2.run()
    sd = [e for e in events2 if e.get("kind") == "source_done" and e.get("source_id") == "broken-src"][0]
    assert sd["skipped"] and "冷却" in sd["error"]

    # 成功后失败计数清零
    health.reset("broken-src")
    assert health.state("broken-src")["failures"] == 0


def test_search_session_deadline_returns_partial_results(sources):
    """超过搜索时限时先返回已收集的结果，慢书源标记为超时跳过。"""
    import copy
    slow = copy.deepcopy(sources[0])
    slow["id"] = "slow-src"
    slow["name"] = "慢书源"
    slow["search"]["url"] = "/api/search?q=timeout&page={{page}}"   # 演示服务器会睡 30 秒
    events = []
    sess = SearchSession("星海", [sources[0], slow], events=events.append, session_id="dl",
                         deadline=1.0)
    t0 = time.monotonic()
    offers = sess.run()
    elapsed = time.monotonic() - t0
    assert elapsed < 6, elapsed
    assert len(offers) == 1 and offers[0].source_id == "demo-json"
    done = [e for e in events if e.get("kind") == "done"][0]
    assert done["stats"]["ok"] == 1 and done["stats"]["timed_out"] == 1
    sd = [e for e in events if e.get("kind") == "source_done" and e.get("source_id") == "slow-src"][0]
    assert sd["skipped"] and "搜索时限" in sd["error"]



def test_yiove_pack_integrity():
    """随包附带的 Yiove 书源仓库第 1 页书源包：数量、字段完整、验证清单一致。"""
    from conftest import ROOT
    pack = json.loads((ROOT / "examples" / "yiove_page1.json").read_text(encoding="utf-8"))
    specs = pack["sources"]
    assert len(specs) >= 4000
    ids = {s["id"] for s in specs}
    assert len(ids) == len(specs), "书源 id 必须唯一"
    verified = {u.lower().rstrip("/") for u in pack["verified_urls"]}
    enabled = {s["baseUrl"].lower().rstrip("/") for s in specs if s.get("enabled")}
    assert enabled == verified and 100 <= len(verified) <= 300
    # 抽检 80 个：都通过配置校验，且带分组（对应合集名）
    import random
    random.seed(1)
    for sp in random.sample(specs, 80):
        errs = S.validate_source(sp)
        assert errs == [], (sp.get("name"), errs[:2])
        assert sp.get("group"), sp.get("name")
    # 已验证的带上了测试关键词
    for sp in specs:
        if sp.get("enabled"):
            assert sp.get("testKeyword"), sp.get("name")


def test_yuancang_pack_integrity():
    """随包附带的源仓 yuancang.cc 书源包：数量、字段完整、默认启用清单与联网验证一致。"""
    from conftest import ROOT
    pack = json.loads((ROOT / "examples" / "yuancang_sources.json").read_text(encoding="utf-8"))
    specs = pack["sources"]
    assert len(specs) >= 1200
    ids = {s["id"] for s in specs}
    assert len(ids) == len(specs), "书源 id 必须唯一"
    verified = {u.lower().rstrip("/") for u in pack["verified_urls"]}
    enabled = {s["baseUrl"].lower().rstrip("/") for s in specs if s.get("enabled")}
    assert enabled == verified and 20 <= len(verified) <= 400
    assert pack["verified_keyword"] and pack["verified_at"]
    for sp in specs:
        if sp.get("enabled"):
            assert sp.get("testKeyword"), sp.get("name")
    # 抽检 80 个：都通过配置校验，且带分组
    import random
    random.seed(2)
    for sp in random.sample(specs, 80):
        errs = S.validate_source(sp)
        assert errs == [], (sp.get("name"), errs[:2])
        assert sp.get("group"), sp.get("name")
    # 源仓书源不应该是成人向 / 非文本类内容
    from ebook_downloader.ui.yuancang_dialog import _adult_or_skip
    for sp in specs:
        assert not _adult_or_skip(sp.get("name") or ""), sp.get("name")


def test_yuancang_dialog_block_filter():
    from ebook_downloader.ui.yuancang_dialog import _adult_or_skip
    assert _adult_or_skip("🔞PO文学") and _adult_or_skip("某漫画") and _adult_or_skip("福利小说")
    assert not _adult_or_skip("墨阁阅读") and not _adult_or_skip("笔趣阁")
