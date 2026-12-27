"""手机端 H5 界面（内嵌字符串模块，确保随 Python 字节码一起打进 APK，无需依赖外部资源路径）。"""

INDEX_HTML = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">
<meta name="theme-color" content="#F2EDE3">
<title>书屋</title>
<style>
:root {
  --bg:#F2EDE3; --panel:#FCFBF7; --panel2:#F6F2E9; --border:#E2DBCC; --border2:#D3C9B5;
  --ink:#221E19; --soft:#4B443A; --muted:#82796B; --accent:#C43B28; --accent2:#E0633A;
  --accent-soft:#FAEAE3; --green:#2E7D5B; --green-soft:#E4F2EA; --warn:#B57317; --warn-soft:#FAEFDA;
}
* { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
html, body { margin:0; padding:0; background:var(--bg); color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  font-size:14px; line-height:1.5; -webkit-font-smoothing:antialiased; }
body { min-height:100vh; padding-bottom:calc(66px + env(safe-area-inset-bottom, 0px)); }
body.no-tab { padding-bottom:0; }
button, input, select, textarea { font-family:inherit; font-size:inherit; color:inherit; }
button { cursor:pointer; border:none; background:none; outline:none; }
button:active { opacity:.85; }
.hidden { display:none !important; }

.page-head { padding:16px 18px 10px; display:flex; align-items:center; justify-content:space-between; gap:10px; }
.page-title { font-family:"STKaiti","KaiTi","楷体",serif; font-size:28px; line-height:1.2; letter-spacing:1px; }
.page-sub { font-size:12px; color:var(--muted); margin-top:4px; }
.head-right { display:flex; align-items:center; gap:8px; flex-shrink:0; }
.sub-head { position:sticky; top:0; z-index:20; background:rgba(242,237,227,.96); backdrop-filter:blur(8px);
  display:flex; align-items:center; gap:10px; padding:12px 14px; border-bottom:1px solid var(--border); }
.sub-head .back { font-size:24px; line-height:1; color:var(--ink); width:34px; height:34px; text-align:left; }
.sub-head .t { flex:1; font-weight:700; font-size:15px; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }

.btn { display:inline-flex; align-items:center; justify-content:center; gap:5px; border-radius:12px;
  padding:9px 15px; font-weight:700; font-size:13px; border:1px solid transparent; transition:all .12s; white-space:nowrap; }
.btn-accent { background:linear-gradient(90deg,#C43B28,#D95836); color:#FFFDF9; box-shadow:0 3px 10px rgba(196,59,40,.22); }
.btn-secondary { background:var(--panel); color:var(--soft); border-color:var(--border2); }
.btn-danger { background:#FBECE6; color:#BD3525; border-color:#F0D2C6; }
.btn-ghost { color:var(--accent); padding:6px 8px; font-size:12px; }
.btn[disabled] { opacity:.55; pointer-events:none; }
.btn-sm { padding:7px 12px; font-size:12px; border-radius:10px; }
.btn-block { width:100%; }

.seg { display:inline-flex; background:var(--panel2); border:1px solid var(--border); border-radius:999px; padding:3px; }
.seg button { border-radius:999px; padding:4px 11px; font-size:12px; font-weight:700; color:var(--muted); }
.seg button.on { background:var(--panel); color:var(--accent); box-shadow:0 1px 3px rgba(0,0,0,.08); }

.chips { display:flex; gap:8px; overflow-x:auto; padding:4px 18px 12px; scrollbar-width:none; }
.chips::-webkit-scrollbar { display:none; }
.chip { flex-shrink:0; background:var(--panel2); border:1px solid var(--border); color:var(--soft);
  border-radius:999px; padding:6px 13px; font-size:12px; font-weight:600; }

.card { background:var(--panel); border:1px solid var(--border); border-radius:16px; margin:0 14px 11px;
  box-shadow:0 2px 8px rgba(60,42,20,.05); overflow:hidden; }
.book-card { display:flex; gap:12px; padding:14px; align-items:flex-start; }
.book-card > div:first-child { flex-shrink:0; }

/* 找书三模式与番茄书库 */
.mode-tabs { display:flex; margin:8px 14px 4px; background:#EAE4D7; border-radius:12px; padding:3px; }
.mode-tabs button { flex:1; padding:8px 0; font-size:13px; font-weight:700; color:var(--muted); border-radius:9px; }
.mode-tabs button.on { background:var(--panel); color:var(--accent); box-shadow:0 1px 4px rgba(60,42,20,.12); }
.acct-bar { display:flex; align-items:center; justify-content:space-between; gap:8px; margin:8px 14px 2px;
  padding:9px 12px; background:var(--panel); border:1px solid var(--border); border-radius:12px; font-size:12px; }
.acct-dot { display:inline-block; width:7px; height:7px; border-radius:50%; background:#B7AE9E; margin-right:6px; }
.acct-dot.on { background:var(--green); }
.filter-card { margin:8px 14px 4px; padding:9px 11px; background:var(--panel); border:1px solid var(--border); border-radius:14px; }
.f-row { display:flex; align-items:center; gap:6px; flex-wrap:wrap; margin-bottom:6px; }
.f-row:last-child { margin-bottom:0; }
.f-tag { font-size:11px; color:var(--muted); width:30px; flex-shrink:0; }
.mini-seg { display:inline-flex; background:var(--panel2); border-radius:8px; padding:2px; gap:1px; }
.mini-seg button { font-size:11px; padding:4px 8px; border-radius:6px; color:var(--soft); font-weight:600; }
.mini-seg button.on { background:var(--accent); color:#fff; }
.cat-scroll { display:flex; gap:6px; overflow-x:auto; white-space:nowrap; padding:2px 0 3px; scrollbar-width:none; }
.cat-scroll::-webkit-scrollbar { display:none; }
.cat-chip { flex-shrink:0; border:1px solid var(--border); background:var(--panel2); color:var(--soft); font-size:12px; padding:5px 10px; border-radius:14px; }
.cat-chip.on { background:var(--accent); color:#fff; border-color:var(--accent); font-weight:600; }
.pager-bar { display:flex; align-items:center; justify-content:space-between; margin:4px 14px 14px; padding:10px 12px;
  background:var(--panel); border:1px solid var(--border); border-radius:12px; }
.cloud-line { font-size:11px; color:var(--accent); margin-top:3px; line-height:1.4; }
.shelf-ops { display:flex; gap:8px; margin-top:8px; flex-wrap:wrap; }


.search-wrap { padding:4px 14px 4px; }
.search-box { display:flex; align-items:center; gap:8px; background:var(--panel2); border:1.5px solid var(--border);
  border-radius:14px; padding:5px 6px 5px 12px; }
.search-box:focus-within { border-color:var(--accent); background:var(--panel); }
.search-box input { flex:1; min-width:0; border:none; background:none; outline:none; font-size:15px; padding:8px 0; }
.search-box .paste-btn { font-size:11px; color:var(--muted); padding:4px 6px; }
.search-box .go-btn { border-radius:10px; padding:10px 16px; font-size:14px; }
.hint-line { font-size:11px; color:var(--muted); padding:0 18px 10px; }

.cover { width:76px; height:106px; flex-shrink:0; border-radius:6px; object-fit:cover; background:#A34334;
  position:relative; overflow:hidden; box-shadow:2px 3px 8px rgba(0,0,0,.14); }
.ph-cover { width:76px; height:106px; flex-shrink:0; border-radius:6px; background:linear-gradient(160deg,#46567E,#2F3C59);
  position:relative; overflow:hidden; display:flex; justify-content:center; padding-top:10px; box-shadow:2px 3px 8px rgba(0,0,0,.14); }
.ph-tag { width:18px; height:68px; background:#F5EDDC; color:#241D16; font-family:"STKaiti","KaiTi","楷体",serif;
  font-size:11px; line-height:1.15; writing-mode:vertical-rl; display:flex; align-items:center; justify-content:center;
  padding:4px 0; border:1px solid #D2C4A8; overflow:hidden; }
.book-info { flex:1; min-width:0; display:flex; flex-direction:column; }
.b-title { font-weight:700; font-size:15px; color:var(--ink); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.pills { display:inline-flex; gap:5px; margin-left:6px; vertical-align:middle; }
.pill { display:inline-block; font-size:10px; font-weight:700; border-radius:999px; padding:2px 7px; line-height:1.4; vertical-align:2px; }
.pill-green { background:var(--green-soft); color:var(--green); }
.pill-warn { background:var(--warn-soft); color:var(--warn); }
.pill-red { background:var(--accent-soft); color:var(--accent); }
.pill-grey { background:var(--panel2); color:var(--muted); }
.b-meta { color:var(--soft); font-size:12px; margin-top:5px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.b-read { color:var(--accent); font-size:11px; font-weight:700; margin-top:4px; }
.b-intro { color:var(--muted); font-size:12px; margin-top:5px; line-height:1.5; display:-webkit-box;
  -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.b-actions { display:flex; gap:8px; margin-top:10px; }

.empty { text-align:center; color:var(--muted); padding:48px 28px; }
.empty .seal { width:58px; height:58px; margin:0 auto 14px; border-radius:14px; background:var(--accent-soft);
  color:var(--accent); font-family:"STKaiti","KaiTi",serif; font-size:32px; display:flex; align-items:center; justify-content:center; }
.empty h3 { margin:0 0 6px; color:var(--soft); font-size:16px; font-weight:600; }
.empty p { margin:4px 0; font-size:12px; line-height:1.6; }
.loading { text-align:center; color:var(--muted); padding:30px; font-size:13px; }

.detail-top { display:flex; gap:14px; padding:16px; }
.detail-title { font-size:18px; font-weight:700; line-height:1.35; }
.detail-actions { padding:0 16px 14px; display:flex; flex-direction:column; gap:9px; }
.sec-label { font-size:13px; font-weight:700; color:var(--soft); padding:8px 18px 8px; display:flex; justify-content:space-between; }
.toc-row { display:flex; align-items:center; padding:12px 18px; border-top:1px solid var(--border); font-size:13px; }
.toc-row:active { background:var(--panel2); }
.toc-row .n { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }

.grid3 { display:grid; grid-template-columns:repeat(3, 1fr); gap:12px; padding:6px 14px 16px; }
.tile { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:9px; text-align:center; }
.tile .cover, .tile .ph-cover { width:100%; height:auto; aspect-ratio:3/4.2; margin:0 auto 6px; }
.tile .ph-tag { width:20px; height:62px; font-size:12px; }
.tile > div[style*="position:relative"] { width:100% !important; height:auto !important; aspect-ratio:3/4.2; }
.tile > div > .cover { width:100% !important; height:100% !important; }
.tile-t { font-size:12px; font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tile-s { font-size:10px; color:var(--muted); margin-top:3px; }

.prog { height:6px; background:#E7E0D1; border-radius:999px; overflow:hidden; margin:9px 0 6px; }
.prog > div { height:100%; background:linear-gradient(90deg,var(--accent),var(--accent2)); border-radius:999px; transition:width .3s; }

.set-card { padding:14px 16px; }
.set-row { margin-bottom:14px; }
.set-label { font-weight:700; font-size:13px; margin-bottom:4px; }
.set-hint { font-size:11px; color:var(--muted); line-height:1.6; margin-bottom:8px; }
.set-input { width:100%; border:1px solid var(--border2); background:var(--panel2); border-radius:10px;
  padding:9px 11px; font-size:12px; outline:none; resize:vertical; }

.tabbar { position:fixed; left:0; right:0; bottom:0; z-index:30; background:rgba(252,251,247,.97); backdrop-filter:blur(8px);
  border-top:1px solid var(--border); display:flex; padding:6px 6px calc(6px + env(safe-area-inset-bottom, 0px)); }
.tab { flex:1; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:2px;
  color:var(--muted); font-size:11px; position:relative; padding:3px 0; }
.tab svg { width:22px; height:22px; }
.tab.on { color:var(--accent); font-weight:700; }
.badge { position:absolute; top:-2px; left:calc(50% + 8px); min-width:16px; height:16px; border-radius:999px;
  background:var(--accent); color:#fff; font-size:10px; font-weight:700; padding:0 4px; display:flex; align-items:center; justify-content:center; }

body.reader-body { background:var(--r-bg,#FCFBF7); color:var(--r-fg,#221E19); }
.reader-top { position:sticky; top:0; z-index:20; background:var(--r-bg,#FCFBF7); border-bottom:1px solid rgba(130,121,107,.18);
  display:flex; align-items:center; padding:10px 10px; gap:6px; }
.reader-content { padding:18px 22px 30px; font-family:"Songti SC","STSong","SimSun","宋体",serif; }
.reader-content h2 { font-size:19px; margin:4px 0 20px; text-align:center; font-weight:700; }
.reader-content p { margin:0 0 14px; text-indent:2em; line-height:1.9; }
.reader-bar { position:fixed; left:0; right:0; bottom:0; z-index:20; background:var(--r-bar,#FCFBF7);
  border-top:1px solid rgba(130,121,107,.22); padding:8px 12px calc(10px + env(safe-area-inset-bottom, 0px)); }
.r-row1 { display:flex; align-items:center; justify-content:space-between; margin-bottom:8px; }
.r-tools { display:flex; align-items:center; justify-content:space-between; font-size:12px; }
.dot-theme { width:20px; height:20px; border-radius:50%; border:2px solid rgba(130,121,107,.4); margin-left:8px; display:inline-block; }

.drawer-mask { position:fixed; inset:0; background:rgba(0,0,0,.35); z-index:50; }
.drawer { position:fixed; top:0; bottom:0; left:0; width:82%; max-width:330px; background:var(--panel); z-index:51;
  display:flex; flex-direction:column; box-shadow:4px 0 20px rgba(0,0,0,.2); }
.drawer-list { flex:1; overflow-y:auto; padding-bottom:20px; }

.toast { position:fixed; left:50%; bottom:calc(80px + env(safe-area-inset-bottom, 0px)); transform:translateX(-50%);
  z-index:99; background:rgba(34,30,25,.94); color:#FFFDF9; padding:9px 16px; border-radius:999px; font-size:12px;
  max-width:88vw; text-align:center; box-shadow:0 4px 16px rgba(0,0,0,.25); pointer-events:none; }
</style>
</head>
<body>
<div id="app"></div>
<div id="tabbar" class="tabbar"></div>
<div id="toast" class="toast hidden"></div>

<script>
var S = {
  route: "search", fmt: "epub", searchQ: "", searchBooks: [], searchDone: false,
  searchLoading: false, searchErr: "", detail: null, detailLoading: false, library: [],
  activeCount: 0,
  reader: { bid: null, idx: 0, data: null, loading: false, err: "", fontSize: 18, theme: "paper", loadedKey: "" },
  settings: null, tickTimer: null, toastTimer: null,
  account: { logged_in: false, cookie_set: false, user: null }, findMode: "kw",
  cats: { main: [] },
  lib: { category_id: -1, gender: -1, creation_status: -1, sort: 0, page: 1, has_more: true, books: [], loading: false, loaded: false, error: "" },
  shelf: { books: [], loading: false, loaded: false, user: null, error: "" },
  _findList: []
};

function esc(s) {
  return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
function el(id) { return document.getElementById(id); }
function toast(msg) {
  var t = el("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  if (S.toastTimer) clearTimeout(S.toastTimer);
  S.toastTimer = setTimeout(function(){ t.classList.add("hidden"); }, 2600);
}
function api(path, body) {
  var opt = body !== undefined ? { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body) } : {};
  return fetch(path, opt).then(function(r){ return r.json(); });
}
function coverHtml(b, big) {
  var t = b.name || "书";
  var style = big ? "width:96px;height:132px;flex-shrink:0;position:relative" : "width:76px;height:106px;flex-shrink:0;position:relative";
  var ph = '<div class="ph-cover" style="width:100%;height:100%;position:absolute;left:0;top:0;display:none"><div class="ph-tag">' + esc(t.slice(0,4)) + '</div></div>';
  if (!b.cover_url) return '<div style="' + style + '">' + '<div class="ph-cover" style="width:100%;height:100%;position:static;display:flex"><div class="ph-tag">' + esc(t.slice(0,4)) + '</div></div></div>';
  var src = "/api/cover?u=" + encodeURIComponent(b.cover_url);
  return '<div style="' + style + '"><img src="' + src + '" class="cover" style="width:100%;height:100%;display:block" '
    + 'onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'flex\'" '
    + 'onload="this.nextElementSibling.style.display=\'none\'">' + ph + '</div>';
}

var ICONS = {
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L20 20"/></svg>',
  shelf: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><rect x="4" y="4" width="6" height="16" rx="1.5"/><rect x="12" y="3" width="6" height="17" rx="1.5"/></svg>',
  queue: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 4v11M7.5 11l4.5 4.5 4.5-4.5M5 19h14"/></svg>',
  mine: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="8" r="3.6"/><path d="M5 20c1-4 4-5.5 7-5.5s6 1.5 7 5.5"/></svg>'
};

function parseRoute() {
  var h = location.hash.replace(/^#\/?/, "") || "search";
  var parts = h.split("/");
  var r = parts[0];
  if (["search", "shelf", "queue", "mine", "detail", "reader"].indexOf(r) < 0) r = "search";
  S.route = r;
  S.bid = decodeURIComponent(parts[1] || "");
  S.idx = parseInt(parts[2] || "0", 10) || 0;
}
function renderTabs() {
  var tabPages = { search: 1, shelf: 1, queue: 1, mine: 1 };
  var tb = el("tabbar");
  if (!tabPages[S.route]) {
    tb.classList.add("hidden");
    document.body.classList.add("no-tab");
    return;
  }
  tb.classList.remove("hidden");
  document.body.classList.remove("no-tab");
  var items = [["search","找书"],["shelf","书架"],["queue","下载"],["mine","我的"]];
  tb.innerHTML = items.map(function(it){
    var badge = (it[0] === "queue" && S.activeCount > 0) ? '<div class="badge">' + S.activeCount + '</div>' : '';
    return '<button class="tab ' + (S.route === it[0] ? "on" : "") + '" onclick="go(\'' + it[0] + '\')">'
      + ICONS[it[0]] + '<span>' + it[1] + '</span>' + badge + '</button>';
  }).join("");
}
function go(hash) {
  var target = hash.indexOf("#") === 0 ? hash : ("#/" + hash);
  if (location.hash === target) { route(); } else { location.hash = target; }
}
function segFmtHtml() {
  return '<div class="seg"><button class="' + (S.fmt==="epub"?"on":"") + '" onclick="setFmt(\'epub\')">EPUB</button>'
    + '<button class="' + (S.fmt==="txt"?"on":"") + '" onclick="setFmt(\'txt\')">TXT</button></div>';
}
function setFmt(f) { S.fmt = f; api("/api/settings", { fmt: f }); renderCurrent(false); }
function libBook(bid) {
  for (var i=0;i<S.library.length;i++) if (S.library[i].book_id === bid) return S.library[i];
  return null;
}
function stateLabel(b) {
  switch (b.state) {
    case "downloading": return '<span class="pill pill-red">下载中</span>';
    case "queued": return '<span class="pill pill-warn">排队中</span>';
    case "paused": return '<span class="pill pill-grey">已暂停</span>';
    case "done": return '<span class="pill pill-green">已下载</span>';
    case "partial": return '<span class="pill pill-warn">部分完成</span>';
  }
  return "";
}
function actionBookDownload(b) {
  toast("正在为《" + (b.name||"").slice(0,12) + "》准备下载…");
  api("/api/book/download", { book: b, fmt: S.fmt }).then(function(j){
    if (j.error) { toast(j.error); return; }
    toast(j.msg || "已加入下载队列");
    loadLibrary().then(function(){
      if (S.route === "search") renderSearch();
      else if (S.route === "detail") loadDetail(S.bid, true);
      else renderCurrent(false);
    });
  });
}

/* 找书（搜书 / 分类书库 / 我的番茄书架） */
function acctBarHtml() {
  var a = S.account || { logged_in: false };
  var left, btn;
  if (a.logged_in) {
    var nm = (a.user && a.user.name) ? a.user.name : "番茄书友";
    left = '<div style="color:var(--green);font-weight:600"><span class="acct-dot on"></span>已登录：' + esc(nm) + '</div>';
    btn = '<div style="display:flex;gap:4px"><button class="btn btn-ghost" onclick="openFanqieLogin()">切换</button>'
        + '<button class="btn btn-ghost" style="color:var(--muted)" onclick="logoutFanqie()">退出</button></div>';
  } else {
    left = '<div style="color:var(--muted)"><span class="acct-dot"></span>番茄未登录 · 登录同步书架</div>';
    btn = '<button class="btn btn-accent btn-sm" style="padding:6px 11px;font-size:12px" onclick="openFanqieLogin()">登录番茄</button>';
  }
  return '<div class="acct-bar">' + left + btn + '</div>';
}

function renderSearch() {
  document.body.classList.remove("reader-body");
  var oldCat = el("catScrollRow");
  var keepCatScroll = oldCat ? oldCat.scrollLeft : 0;
  var html = '<div class="page-head"><div><div class="page-title">书屋</div>'
    + '<div class="page-sub">番茄小说手机版 · 找书一键下载</div></div>'
    + '<div class="head-right">' + segFmtHtml() + '</div></div>'
    + '<div class="mode-tabs">'
    + '<button class="' + (S.findMode==="kw"?"on":"") + '" onclick="switchFindMode(\'kw\')">搜书</button>'
    + '<button class="' + (S.findMode==="lib"?"on":"") + '" onclick="switchFindMode(\'lib\')">分类书库</button>'
    + '<button class="' + (S.findMode==="shelf"?"on":"") + '" onclick="switchFindMode(\'shelf\')">我的书架</button>'
    + '</div>' + acctBarHtml();

  var list = [];
  if (S.findMode === "kw") {
    html += '<div class="search-wrap" style="margin-top:8px"><div class="search-box">'
      + '<input id="qInput" type="search" placeholder="书名 / 作者 / 书籍链接 / ID" value="' + esc(S.searchQ) + '">'
      + '<button class="paste-btn" onclick="pasteKw()">粘贴</button>'
      + '<button class="btn btn-accent go-btn" onclick="doSearch()">搜索</button></div></div>'
      + '<div class="hint-line" style="padding-top:8px">App 手机书库搜索，自动过滤有声书；未登录自动跳过付费章节</div>'
      + '<div class="chips">' + ["十日终焉","剑来","异兽迷城","我在精神病院学斩神","仙逆","斗破苍穹"].map(function(k){
          return '<button class="chip" onclick="quickSearch(\'' + k + '\')">' + k + '</button>';
        }).join("") + '</div>';
    list = S.searchBooks;
    if (S.searchLoading) html += '<div class="loading">正在手机书库里找书…</div>';
    else if (S.searchErr) html += '<div class="empty"><div class="seal">!</div><h3>找书没成功</h3><p>' + esc(S.searchErr) + '</p></div>';
    else if (S.searchDone && list.length === 0) html += '<div class="empty"><div class="seal">空</div><h3>没有找到匹配的文字书</h3><p>换个完整书名试试；有声书已被自动过滤</p></div>';
    else if (list.length === 0) html += '<div class="empty"><div class="seal">书</div><h3>搜一搜番茄手机书库</h3><p>也可点上方「分类书库」直接逛分类找书</p></div>';
    else html += '<div class="sec-label"><span>找到 ' + list.length + ' 本书</span><span style="font-weight:400;font-size:11px;color:var(--muted)">点卡片看目录详情</span></div>';
  } else if (S.findMode === "lib") {
    var L = S.lib;
    var genders = [[-1,"全部"],[1,"男生"],[0,"女生"]];
    var statuses = [[-1,"全部状态"],[1,"连载中"],[0,"已完结"]];
    var sorts = [[0,"最热"],[1,"最新"],[2,"字数"]];
    function ms(key, arr, cur) {
      return '<div class="mini-seg">' + arr.map(function(x){
        return '<button class="' + (cur===x[0]?"on":"") + '" onclick="setLibFilter(\'' + key + '\',' + x[0] + ')">' + x[1] + '</button>';
      }).join("") + '</div>';
    }
    html += '<div class="filter-card">'
      + '<div class="f-row"><span class="f-tag">频道</span>' + ms("gender", genders, L.gender) + '</div>'
      + '<div class="f-row"><span class="f-tag">状态</span>' + ms("creation_status", statuses, L.creation_status) + '</div>'
      + '<div class="f-row"><span class="f-tag">排序</span>' + ms("sort", sorts, L.sort) + '</div>'
      + '</div>'
      + '<div style="margin:6px 14px 0"><div class="cat-scroll" id="catScrollRow">'
      + '<button class="cat-chip' + (L.category_id===-1?" on":"") + '" onclick="selectLibCat(-1)">全部</button>'
      + (S.cats.main || []).map(function(c){
          return '<button class="cat-chip' + (L.category_id===c.id?" on":"") + '" onclick="selectLibCat(' + c.id + ')">' + esc(c.name) + '</button>';
        }).join("") + '</div></div>';

    list = L.books;
    if (L.loading) html += '<div class="loading">正在拉取番茄分类书库（第 ' + L.page + ' 页）…</div>';
    else if (L.error) html += '<div class="empty"><div class="seal">!</div><h3>书库加载失败</h3><p>' + esc(L.error) + '</p>'
      + '<button class="btn btn-accent btn-sm" onclick="loadLibraryPage(' + L.page + ')">重新加载</button></div>';
    else if (list.length === 0) html += '<div class="empty"><div class="seal">书</div><h3>这个筛选下暂时没有书</h3><p>换个分类或状态试试</p></div>';
    else html += '<div class="sec-label"><span>分类书库 · 第 ' + L.page + ' 页</span><span style="font-weight:400;font-size:11px;color:var(--muted)">每页 18 本 · 干净书名</span></div>';
    if (list.length > 0 || L.page > 1) {
      html += '<div class="pager-bar">'
        + '<button class="btn btn-secondary btn-sm" ' + (L.page<=1 || L.loading ? 'disabled' : '') + ' onclick="turnLibPage(-1)">上一页</button>'
        + '<span style="font-size:13px;font-weight:700;color:var(--soft)">第 ' + L.page + ' 页</span>'
        + '<button class="btn btn-secondary btn-sm" ' + (!L.has_more || L.loading ? 'disabled' : '') + ' onclick="turnLibPage(1)">下一页</button>'
        + '</div>';
    }
  } else {
    var sh = S.shelf;
    var shTitle = sh.loaded ? "已同步你的番茄云端书架（" + sh.books.length + " 本）" : "同步你的番茄云端书架";
    var shHint = sh.loaded ? "可单本下载或全部加入下载队列，下载后即可离线阅读和导出文件。"
      : "登录番茄账号后，读取你在番茄里的书架和阅读进度（只读同步，不改动手机上的书架）。";
    html += '<div class="card" style="margin:10px 14px 8px;padding:13px">'
      + '<div style="font-weight:700;font-size:14px">' + shTitle + '</div>'
      + '<div class="set-hint" style="margin-top:4px">' + shHint + '</div>'
      + (!S.account.logged_in
          ? '<div class="shelf-ops"><button class="btn btn-accent btn-sm" onclick="openFanqieLogin()">登录番茄并同步</button></div>'
          : '<div class="shelf-ops"><button class="btn btn-accent btn-sm" ' + (sh.loading ? 'disabled' : '') + ' onclick="loadFanqieShelf()">' + (sh.loading ? "同步中…" : (sh.loaded ? "刷新书架" : "同步书架")) + '</button>'
          + (sh.books.length ? '<button class="btn btn-secondary btn-sm" onclick="downloadAllShelf()">全部一键下载</button>' : '') + '</div>')
      + '</div></div>';

    list = sh.books;
    if (sh.loading) html += '<div class="loading">正在同步你的云端书架与阅读进度…</div>';
    else if (sh.error) html += '<div class="empty"><div class="seal">!</div><h3>同步书架未成功</h3><p>' + esc(sh.error) + '</p></div>';
    else if (!S.account.logged_in && !sh.loaded) {
      html += '<div class="empty"><div class="seal">账</div><h3>登录后把番茄书架加进来</h3><p>点上方「登录番茄」，在弹出的官方窗口扫码或输验证码登录</p></div>';
    } else if (sh.loaded && list.length === 0) {
      html += '<div class="empty"><div class="seal">空</div><h3>你的番茄书架里还没有书</h3><p>先在番茄 App 里收藏几本书，再点「刷新书架」</p></div>';
    }
  }

  if (list.length > 0) {
    S._findList = list;
    html += list.map(function(b, idx){ return findBookCardHtml(b, idx); }).join("");
  }
  el("app").innerHTML = html;
  var nc = el("catScrollRow");
  if (nc) nc.scrollLeft = keepCatScroll;
  var inp = el("qInput");
  if (inp) inp.addEventListener("keydown", function(e){ if (e.key === "Enter") { inp.blur(); doSearch(); } });
}

function findBookCardHtml(b, idx) {
  var lb = libBook(b.book_id);
  var statusPill = b.status ? '<span class="pill ' + (b.status.indexOf("连载")>=0?"pill-warn":"pill-green") + '">' + esc(b.status) + '</span>' : '';
  var scorePill = b.score ? '<span class="pill pill-red">' + esc(b.score) + '分</span>' : '';
  var meta = esc(b.author || "未知作者");
  if (b.category) meta += " · " + esc(String(b.category).slice(0, 10));
  if (b.word_count_text) meta += " · " + esc(b.word_count_text);
  if (b.chapter_count) meta += " · " + b.chapter_count + "章";
  var btnLabel = "一键下载";
  if (lb && (lb.state === "queued" || lb.state === "downloading")) btnLabel = "下载中 " + lb.done_count + "/" + lb.target_total;
  else if (lb && lb.state === "done") btnLabel = "已下载 · 再下/导出";
  return '<div class="card book-card" style="align-items:flex-start">'
    + '<div onclick="openDetail(\'' + b.book_id + '\')">' + coverHtml(b) + '</div>'
    + '<div class="book-info">'
    + '<div class="b-title" onclick="openDetail(\'' + b.book_id + '\')">' + esc(b.name) + '</div>'
    + '<div class="pills" style="margin-left:0;margin-top:4px">' + statusPill + scorePill + (lb ? stateLabel(lb) : "") + '</div>'
    + '<div class="b-meta">' + meta + '</div>'
    + (b.cloud_progress_text ? '<div class="cloud-line">☁ ' + esc(b.cloud_progress_text) + '</div>' : '')
    + (b.read_count_text ? '<div class="b-read">' + esc(b.read_count_text) + '</div>' : '')
    + '<div class="b-intro">' + esc(b.intro || "暂无简介") + '</div>'
    + '<div class="b-actions"><button class="btn btn-accent btn-sm" style="flex:1" onclick="downloadFromFind(' + idx + ')">' + btnLabel + '</button>'
    + '<button class="btn btn-secondary btn-sm" onclick="openDetail(\'' + b.book_id + '\')">详情</button></div>'
    + '</div></div>';
}
function downloadFromFind(idx) {
  var b = (S._findList || [])[idx];
  if (b) actionBookDownload(b);
}
function switchFindMode(m) {
  S.findMode = m;
  renderSearch();
  if (m === "kw") loadAccount();
  else if (m === "lib") {
    loadCatsIfNeeded();
    if (!S.lib.loaded && !S.lib.loading) loadLibraryPage(1);
  } else {
    if (S.account.logged_in && !S.shelf.loaded && !S.shelf.loading) loadFanqieShelf();
  }
}
function loadCatsIfNeeded() {
  if (S.cats.main && S.cats.main.length) return;
  api("/api/fq/categories").then(function(j){
    if (j && j.main) {
      S.cats = j;
      if (S.route === "search" && S.findMode === "lib") renderSearch();
    }
  });
}
function setLibFilter(key, val) {
  S.lib[key] = val;
  S.lib.page = 1;
  loadLibraryPage(1);
}
function selectLibCat(cid) {
  S.lib.category_id = cid;
  S.lib.page = 1;
  loadLibraryPage(1);
}
function turnLibPage(d) {
  var np = S.lib.page + d;
  if (np < 1) return;
  if (d > 0 && !S.lib.has_more) { toast("已经是最后一页啦"); return; }
  loadLibraryPage(np);
}
function loadLibraryPage(p) {
  var L = S.lib;
  if (L.loading) return;
  L.page = p; L.loading = true; L.error = "";
  if (S.route === "search" && S.findMode === "lib") renderSearch();
  var url = "/api/fq/library?category_id=" + L.category_id + "&gender=" + L.gender
    + "&creation_status=" + L.creation_status + "&sort=" + L.sort + "&page=" + p;
  api(url).then(function(j){
    L.loading = false;
    if (j.error) {
      L.error = j.error;
    } else {
      L.books = j.books || [];
      L.has_more = !!j.has_more;
      L.page = j.page || p;
      L.loaded = true;
      L.error = "";
    }
    if (S.route === "search" && S.findMode === "lib") renderSearch();
  }).catch(function(e){
    L.loading = false; L.error = String(e);
    if (S.route === "search" && S.findMode === "lib") renderSearch();
  });
}
function loadFanqieShelf() {
  if (S.shelf.loading) return;
  S.shelf.loading = true; S.shelf.error = "";
  if (S.route === "search") renderSearch();
  api("/api/fq/bookshelf").then(function(j){
    S.shelf.loading = false;
    if (j.auth_error) {
      S.shelf.error = j.error || "登录已失效，请重新登录";
      S.shelf.books = [];
      loadAccount(true);
    } else if (j.error) {
      S.shelf.error = j.error;
    } else {
      S.shelf.books = j.books || [];
      S.shelf.user = j.user || null;
      S.shelf.loaded = true;
      S.shelf.error = "";
      if (j.user) S.account = { logged_in: true, cookie_set: true, user: j.user };
    }
    if (S.route === "search") renderSearch();
  }).catch(function(e){
    S.shelf.loading = false; S.shelf.error = String(e);
    if (S.route === "search") renderSearch();
  });
}
function downloadAllShelf() {
  var books = S.shelf.books || [];
  if (!books.length) { toast("书架是空的"); return; }
  if (!confirm("确定把番茄云端书架里的 " + books.length + " 本书全部加入下载队列吗？\n格式：" + S.fmt.toUpperCase())) return;
  api("/api/book/download_batch", { books: books, fmt: S.fmt }).then(function(j){
    if (j.error) { toast(j.error); return; }
    toast(j.msg || "已开始加入下载队列");
    loadLibrary().then(function(){
      toast("到「下载」页查看进度");
    });
  });
}
function openFanqieLogin() {
  if (window.ShuWuNative && ShuWuNative.login) {
    ShuWuNative.login();
  } else {
    var t = prompt("当前不在安卓壳内。请粘贴含 sessionid 的番茄 Cookie 完成登录：", "");
    if (t) submitManualCookieLogin(t);
  }
}
function submitManualCookieLogin(ck) {
  toast("正在验证番茄账号…");
  api("/api/account/login_cookie", { cookie: ck }).then(function(j){
    if (j.error) { toast(j.error); return; }
    S.account = { logged_in: true, cookie_set: true, user: j.user };
    if (S.settings) S.settings.cookie = ck;
    toast("登录成功：" + ((j.user && j.user.name) || ""));
    if (S.route === "search") {
      renderSearch();
      if (S.findMode === "shelf") loadFanqieShelf();
    } else if (S.route === "mine") renderMine();
  });
}
window.onNativeLoginResult = function(ok, name, msg) {
  if (ok) {
    S.account = { logged_in: true, cookie_set: true, user: { name: name || "番茄书友" } };
    S.shelf.loaded = false;
    toast("登录成功：" + (name || "番茄书友"));
    loadAccount(true).then(function(){
      if (S.route === "search") {
        renderSearch();
        if (S.findMode === "shelf") loadFanqieShelf();
      }
    });
  } else {
    toast(msg || "登录未完成");
  }
};
function logoutFanqie() {
  if (!confirm("确定退出当前登录的番茄账号吗？")) return;
  api("/api/account/logout", {}).then(function(){
    S.account = { logged_in: false, cookie_set: false, user: null };
    S.shelf = { books: [], loading: false, loaded: false, user: null, error: "" };
    if (window.ShuWuNative && ShuWuNative.clearWebCookies) ShuWuNative.clearWebCookies();
    if (S.settings) S.settings.cookie = "";
    toast("已退出番茄账号");
    renderCurrent(false);
  });
}
function loadAccount(force) {
  return api("/api/account/status" + (force ? "?refresh=1" : "")).then(function(j){
    if (j && j.logged_in !== undefined) {
      S.account = { logged_in: !!j.logged_in, cookie_set: !!j.cookie_set, user: j.user || null };
    }
  }).catch(function(){});
}
function downloadFromSearch(idx) {
  var b = S.searchBooks[idx];
  if (b) actionBookDownload(b);
}
function pasteKw() {
  if (navigator.clipboard && navigator.clipboard.readText) {
    navigator.clipboard.readText().then(function(t){
      if (t) { S.searchQ = t.trim(); var i1 = el("qInput"); if (i1) i1.value = S.searchQ; doSearch(S.searchQ); } else toast("剪贴板是空的");
    }).catch(function(){
      var t = prompt("请粘贴书名 / 链接：", S.searchQ);
      if (t) { S.searchQ = t; var i2 = el("qInput"); if (i2) i2.value = t; doSearch(t); }
    });
  } else {
    var t = prompt("请粘贴书名 / 链接：", S.searchQ);
    if (t) { S.searchQ = t; var i3 = el("qInput"); if (i3) i3.value = t; doSearch(t); }
  }
}
function quickSearch(kw) { S.searchQ = kw; var i0 = el("qInput"); if (i0) i0.value = kw; doSearch(kw); }
function doSearch(overrideKw) {
  var inp = el("qInput");
  var q = (overrideKw !== undefined ? overrideKw : (inp ? inp.value : S.searchQ)).trim();
  if (!q) { toast("先输入书名或链接哦"); return; }
  S.searchQ = q; S.searchLoading = true; S.searchErr = "";
  renderSearch();
  api("/api/search", { q: q }).then(function(j){
    S.searchLoading = false;
    if (j.error) { S.searchErr = j.error; S.searchBooks = []; }
    else { S.searchBooks = j.books || []; S.searchDone = true; S.searchErr = ""; }
    if (S.route === "search") renderSearch();
  }).catch(function(e){
    S.searchLoading = false; S.searchErr = String(e);
    if (S.route === "search") renderSearch();
  });
}

/* 详情页 */
function openDetail(bid) { go("#/detail/" + encodeURIComponent(bid)); }
function loadDetail(bid, silent) {
  if (!silent) { S.detailLoading = true; S.detail = null; renderDetail(); }
  api("/api/book?book_id=" + encodeURIComponent(bid)).then(function(j){
    if (S.route !== "detail" || S.bid !== bid) return;
    S.detailLoading = false;
    S.detail = j.error ? { error: j.error } : j;
    renderDetail();
  }).catch(function(e){
    S.detailLoading = false;
    if (S.route === "detail") { S.detail = { error: String(e) }; renderDetail(); }
  });
}
function renderDetail() {
  document.body.classList.remove("reader-body");
  var d = S.detail;
  var head = '<div class="sub-head"><button class="back" onclick="history.back()">‹</button>'
    + '<div class="t">书籍详情</div>' + segFmtHtml() + '</div>';
  if (S.detailLoading || (!d && S.route === "detail")) {
    el("app").innerHTML = head + '<div class="loading">正在获取书籍详情与目录…</div>';
    return;
  }
  if (d && d.error) { el("app").innerHTML = head + '<div class="empty"><h3>打不开这本书</h3><p>' + esc(d.error) + '</p></div>'; return; }
  if (!d) { loadDetail(S.bid); return; }
  var m = d.meta;
  var chs = d.chapters || [];
  var bid = m.book_id;
  var statusPill = m.status ? '<span class="pill ' + (m.status.indexOf("连载")>=0?"pill-warn":"pill-green") + '">' + esc(m.status) + '</span>' : '';
  var bMeta = '<div class="b-meta" style="margin-top:8px">' + esc(m.author || "未知作者") + '</div>'
    + '<div class="pills" style="margin-left:0;margin-top:8px">' + statusPill + (m.score ? '<span class="pill pill-red">' + esc(m.score) + '分</span>' : "") + stateLabel(m) + '</div>'
    + '<div class="b-meta" style="margin-top:8px">' + (m.total||0) + ' 章 · ' + esc(m.word_count_text || "") + '</div>';
  var pct = Math.round((m.progress || 0) * 100);
  var barHtml = (m.done_count > 0 || m.state === "downloading" || m.state === "queued")
    ? '<div style="margin:0 16px"><div class="prog" style="margin-top:2px"><div style="width:' + pct + '%"></div></div>'
      + '<div style="font-size:11px;color:var(--muted);display:flex;justify-content:space-between"><span>已下载 ' + m.done_count + '/' + m.target_total + ' 章</span><span>'
      + (m.failed_count ? '失败 ' + m.failed_count + ' 章 · ' : '') + (m.skipped_locked ? '跳过付费 ' + m.skipped_locked + ' 章' : '') + '</span></div></div>'
    : '';
  var dlBtn;
  if (m.state === "downloading" || m.state === "queued") {
    dlBtn = '<button class="btn btn-secondary btn-block" onclick="bookAction(\'' + bid + '\',\'pause\')">暂停下载（当前 ' + m.done_count + '/' + m.target_total + '）</button>';
  } else if (m.state === "partial") {
    dlBtn = '<button class="btn btn-accent btn-block" onclick="bookAction(\'' + bid + '\',\'retry_failed\')">重试失败章节（失败 ' + m.failed_count + ' 章）</button>';
  } else if (m.state === "done") {
    dlBtn = '<button class="btn btn-accent btn-block" onclick="startRead(\'' + bid + '\',' + (m.read_progress || 0) + ')">继续阅读（第 ' + ((m.read_progress||0)+1) + ' 章）</button>';
  } else {
    dlBtn = '<button class="btn btn-accent btn-block" onclick="dlBook(\'' + bid + '\')">一键下载整本（' + m.target_total + ' 章）</button>';
  }
  var resumeIdx = (d.read && typeof d.read.idx === "number") ? d.read.idx : 0;
  var html = head
    + '<div class="card" style="margin-top:12px;padding:0 0 14px">'
    + '<div class="detail-top">' + coverHtml(m, true) + '<div class="book-info"><div class="detail-title">' + esc(m.name) + '</div>' + bMeta + '</div></div>'
    + (m.intro ? '<div style="padding:0 16px 12px;font-size:12px;color:var(--muted);line-height:1.65">' + esc(m.intro) + '</div>' : "")
    + barHtml
    + '<div class="detail-actions" style="margin-top:12px;padding-bottom:0">'
    + dlBtn
    + '<div style="display:flex;gap:8px">'
    + '<button class="btn btn-secondary btn-sm" style="flex:1" onclick="startRead(\'' + bid + '\',' + resumeIdx + ')">在线阅读</button>'
    + '<button class="btn btn-secondary btn-sm" style="flex:1" ' + (m.done_count > 0 ? '' : 'disabled') + ' onclick="exportBook(\'' + bid + '\',\'epub\')">导出 EPUB</button>'
    + '<button class="btn btn-secondary btn-sm" style="flex:1" ' + (m.done_count > 0 ? '' : 'disabled') + ' onclick="exportBook(\'' + bid + '\',\'txt\')">导出 TXT</button>'
    + '</div></div></div>'
    + '<div class="sec-label"><span>目录（共 ' + chs.length + ' 章）</span><span style="font-weight:400;font-size:11px;color:var(--muted)">点任意章节在线读</span></div>'
    + '<div class="card" style="padding-bottom:4px;max-height:420px;overflow-y:auto" id="tocList">'
    + chs.slice(0, 1500).map(function(c){
        var tag = c.done ? '<span class="pill pill-green">已下</span>' : (c.failed ? '<span class="pill pill-red">失败</span>' : (c.locked ? '<span class="pill pill-warn">付费</span>' : ''));
        return '<div class="toc-row" id="tocrow-' + c.i + '" onclick="startRead(\'' + bid + '\',' + c.i + ')"><div class="n">' + esc(c.title) + '</div>' + tag + '</div>';
      }).join("") + '</div>';
  el("app").innerHTML = html;
  if (resumeIdx > 0) {
    var row = el("tocrow-" + resumeIdx);
    if (row) setTimeout(function(){ row.scrollIntoView({block:"center"}); }, 60);
  }
}
function dlBook(bid) {
  api("/api/book/download", { book_id: bid, book: { book_id: bid }, fmt: S.fmt }).then(function(j){
    if (j.error) { toast(j.error); return; }
    toast(j.msg || "已加入下载队列");
    loadLibrary().then(function(){ if (S.route === "detail" && S.bid === bid) loadDetail(bid, true); });
  });
}
function bookAction(bid, act) {
  api("/api/book/action", { book_id: bid, action: act }).then(function(j){
    if (j.error) { toast(j.error); return; }
    loadLibrary().then(function(){
      if (S.route === "detail" && S.bid === bid) loadDetail(bid, true);
      else if (S.route === "queue") renderQueue();
      else renderCurrent(false);
    });
  });
}
function exportBook(bid, fmt) {
  toast("正在打包并导出到手机「下载/书屋」…");
  setTimeout(function(){ window.location.href = "/api/export?book_id=" + encodeURIComponent(bid) + "&fmt=" + fmt; }, 120);
}
function startRead(bid, idx) { go("#/reader/" + encodeURIComponent(bid) + "/" + (idx || 0)); }

/* 下载队列 */
function renderQueue() {
  document.body.classList.remove("reader-body");
  var list = S.library.filter(function(b){ return ["downloading","queued","paused","partial","done"].indexOf(b.state) >= 0 && (b.done_count > 0 || b.state !== "idle"); });
  var active = list.filter(function(b){ return b.state === "downloading" || b.state === "queued"; });
  var others = list.filter(function(b){ return active.indexOf(b) < 0; });
  var html = '<div class="page-head"><div><div class="page-title">下载</div><div class="page-sub">后台自动下载、断点续传与失败重试</div></div></div>';
  function cardHtml(b) {
    var pct = Math.round((b.progress || 0) * 100);
    var stText = { downloading:"下载中", queued:"排队中", paused:"已暂停", done:"已完成", partial:"部分失败" }[b.state] || b.state;
    var btns = '';
    if (b.state === "downloading" || b.state === "queued") btns += '<button class="btn btn-secondary btn-sm" onclick="bookAction(\'' + b.book_id + '\',\'pause\')">暂停</button>';
    if (b.state === "paused" || b.state === "partial") btns += '<button class="btn btn-accent btn-sm" onclick="bookAction(\'' + b.book_id + '\',\'' + (b.state === "partial" ? "retry_failed" : "resume") + '\')">' + (b.state === "partial" ? "重试失败" : "继续") + '</button>';
    btns += '<button class="btn btn-secondary btn-sm" onclick="openDetail(\'' + b.book_id + '\')">详情</button>'
      + '<button class="btn btn-ghost" onclick="confirmDelete(\'' + b.book_id + '\',this.dataset.n)" data-n="' + esc(b.name) + '">删除</button>';
    return '<div class="card set-card">'
      + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px"><div style="font-weight:700;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + esc(b.name) + '</div>'
      + '<span class="pill ' + (b.state === "done" ? "pill-green" : (b.state === "partial" ? "pill-warn" : "pill-red")) + '">' + stText + '</span></div>'
      + '<div class="b-meta">' + esc(b.author || "") + ' · ' + (b.fmt || "epub").toUpperCase() + '</div>'
      + '<div class="prog"><div style="width:' + pct + '%"></div></div>'
      + '<div style="font-size:11px;color:var(--muted);display:flex;justify-content:space-between"><span>' + b.done_count + ' / ' + b.target_total + ' 章</span><span>' + pct + '%</span></div>'
      + '<div style="display:flex;gap:7px;margin-top:10px;flex-wrap:wrap">' + btns + '</div></div>';
  }
  if (!list.length) html += '<div class="empty"><div class="seal">下</div><h3>暂无下载任务</h3><p>去「找书」页找到喜欢的书，点「一键下载」即可</p></div>';
  else {
    if (active.length) html += '<div class="sec-label">进行中（' + active.length + '）</div>' + active.map(cardHtml).join("");
    if (others.length) html += '<div class="sec-label">其他记录（' + others.length + '）</div>' + others.map(cardHtml).join("");
  }
  el("app").innerHTML = html;
}
function confirmDelete(bid, name) {
  if (confirm("确定删除《" + name + "》的本地任务与缓存吗？\n（不影响手机「下载/书屋」里已导出的文件）")) {
    bookAction(bid, "delete");
    setTimeout(function(){ loadLibrary().then(function(){ renderCurrent(false); }); }, 300);
  }
}

/* 书架 */
function renderShelf() {
  document.body.classList.remove("reader-body");
  var list = S.library.filter(function(b){ return b.done_count > 0 || b.total > 0; });
  var html = '<div class="page-head"><div><div class="page-title">书架</div><div class="page-sub">共 ' + list.length + ' 本 · 点击封面阅读或管理</div></div></div>';
  if (!list.length) html += '<div class="empty"><div class="seal">架</div><h3>书架还是空的</h3><p>下载过的书会出现在这里，离线也能看</p></div>';
  else html += '<div class="grid3">' + list.map(function(b){
    return '<div class="tile" onclick="openDetail(\'' + b.book_id + '\')">' + coverHtml(b, true)
      + '<div class="tile-t">' + esc(b.name) + '</div>'
      + '<div class="tile-s">' + (b.done_count > 0 ? (b.done_count + "/" + b.target_total + " 章") : "未下载") + '</div></div>';
  }).join("") + '</div>';
  // 书架封面宽度由 CSS 覆盖：上面 coverHtml(big) 内联了宽高，用 grid 样式微调
  el("app").innerHTML = html;
}

/* 我的 */
function renderMine() {
  document.body.classList.remove("reader-body");
  var st = S.settings || { fmt: S.fmt, cookie: "" };
  var html = '<div class="page-head"><div><div class="page-title">我的</div><div class="page-sub">书屋手机版 · 本地离线运行</div></div></div>'
    + '<div class="card set-card"><div class="set-label">默认下载格式</div><div class="set-hint">点「一键下载」时默认使用的文件格式</div>' + segFmtHtml() + '</div>'
    + '<div class="card set-card"><div class="set-label">番茄小说账号</div>'
    + '<div class="set-hint">' + (S.account.logged_in ? '已登录：' + esc((S.account.user && S.account.user.name) || '') + ' · 下载时会带上你的账号 Cookie' : '未登录。推荐点下方按钮在官方窗口扫码/验证码登录，登录后可同步书架；未登录会自动跳过付费章节。') + '</div>'
    + '<div style="display:flex;gap:8px;margin-bottom:10px"><button class="btn btn-accent btn-sm" onclick="openFanqieLogin()">' + (S.account.logged_in ? "切换账号" : "弹窗登录番茄") + '</button>'
    + (S.account.logged_in ? '<button class="btn btn-secondary btn-sm" onclick="logoutFanqie()">退出登录</button>' : '') + '</div>'
    + '<div class="set-label" style="font-size:12px;color:var(--muted)">手动粘贴 Cookie（兜底，只保存在本机）</div>'
    + '<textarea id="ckInput" class="set-input" rows="2" placeholder="sessionid=...; sid_tt=...">' + esc(st.cookie || "") + '</textarea>'
    + '<div style="display:flex;gap:8px;margin-top:10px"><button class="btn btn-secondary btn-sm" onclick="saveCookie()">验证并保存 Cookie</button>'
    + (st.cookie ? '<button class="btn btn-danger btn-sm" onclick="clearCookie()">清除</button>' : '') + '</div></div>'
    + '<div class="card set-card" id="statsCard"><div class="set-label">运行状态</div><div class="set-hint" style="margin-bottom:0">读取中…</div></div>'
    + '<div class="card set-card"><div class="set-label">导出的文件在哪里？</div><div class="set-hint" style="margin-bottom:0">在详情页点「导出 EPUB / TXT」后，文件会保存到手机系统的「下载 (Download) / 书屋」文件夹，可用文件管理器查看、分享或导入其它阅读器。</div></div>'
    + '<div class="card set-card" style="text-align:center;color:var(--muted);font-size:11px">书屋手机版 v1.1.0 · 内置番茄手机版书源<br>数据仅保存在手机本机 · 仅供个人阅读学习使用</div>';
  el("app").innerHTML = html;
  api("/api/stats").then(function(j){
    var sc = el("statsCard");
    if (!sc) return;
    sc.innerHTML = '<div class="set-label">运行状态</div><div class="set-hint" style="margin-bottom:0">设备池：' + esc(j.pool || "初始化中")
      + '<br>版本：v' + esc(j.version || "1.0.0") + '<br>导出位置：' + esc(j.export_hint || "") + '</div>';
  });
}
function saveCookie() {
  var v = el("ckInput").value.trim();
  if (!v) { toast("先粘贴 Cookie 再保存"); return; }
  submitManualCookieLogin(v);
}
function clearCookie() {
  api("/api/account/logout", {}).then(function(){
    if (S.settings) S.settings.cookie = "";
    S.account = { logged_in: false, cookie_set: false, user: null };
    S.shelf = { books: [], loading: false, loaded: false, user: null, error: "" };
    toast("已退出并清除 Cookie"); renderMine();
  });
}

/* 阅读器 */
var R_THEMES = {
  paper: { bg: "#FCFBF7", fg: "#221E19", bar: "#F6F2E9" },
  sepia: { bg: "#F4E8CE", fg: "#3B3021", bar: "#EBDCBC" },
  night: { bg: "#1D1A17", fg: "#BFB6A8", bar: "#27221D" }
};
function applyReaderTheme() {
  var t = R_THEMES[S.reader.theme] || R_THEMES.paper;
  document.body.classList.add("reader-body");
  var styleEl = el("rStyle");
  if (!styleEl) { styleEl = document.createElement("style"); styleEl.id = "rStyle"; document.head.appendChild(styleEl); }
  styleEl.textContent = "body.reader-body, .reader-top { background:" + t.bar + " !important; color:" + t.fg + " !important; }"
    + ".reader-bar { background:" + t.bar + " !important; color:" + t.fg + " !important; } .reader-content { background:" + t.bg + " !important; }"
    + ".reader-content p, .reader-content h2, .reader-top .t { color:" + t.fg + " !important; }";
}
function loadReader(bid, idx) {
  S.reader.bid = bid; S.reader.idx = idx; S.reader.loading = true; S.reader.err = ""; S.reader.data = null;
  applyReaderTheme();
  renderReader();
  api("/api/chapter?book_id=" + encodeURIComponent(bid) + "&idx=" + idx).then(function(j){
    if (S.route !== "reader" || S.reader.bid !== bid || S.reader.idx !== idx) return;
    S.reader.loading = false;
    if (j.error) S.reader.err = j.error; else S.reader.data = j;
    S.reader.loadedKey = bid + ":" + idx;
    renderReader();
    api("/api/progress", { book_id: bid, idx: idx, offset: 0 });
  }).catch(function(e){
    if (S.route === "reader") { S.reader.loading = false; S.reader.err = String(e); renderReader(); }
  });
}
function renderReader() {
  var r = S.reader;
  var total = (r.data && r.data.total) || 0;
  var title = (r.data && r.data.title) || "章节加载中";
  var top = '<div class="reader-top"><button class="back" style="font-size:24px;width:32px" onclick="readerBack()">‹</button>'
    + '<div class="t" style="flex:1;font-size:14px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis">' + esc(title) + '</div>'
    + '<button class="btn-ghost" style="font-size:12px;padding:6px 8px" onclick="toggleTocDrawer()">目录</button></div>';
  var body = '';
  if (r.loading) body = '<div class="loading" style="padding-top:80px">正在取回正文…</div>';
  else if (r.err) body = '<div class="empty" style="padding-top:60px;color:inherit"><h3 style="color:inherit">本章没加载出来</h3><p>' + esc(r.err) + '</p>'
    + '<button class="btn btn-accent btn-sm" style="margin-top:12px" onclick="loadReader(S.reader.bid,S.reader.idx)">重试本章</button></div>';
  else if (r.data) {
    var paras = String(r.data.text || "").split(/\n+/).filter(function(x){ return x.trim(); });
    body = '<div class="reader-content" style="font-size:' + r.fontSize + 'px;padding-bottom:150px"><h2>' + esc(r.data.title) + '</h2>'
      + paras.map(function(p){ return '<p>' + esc(p) + '</p>'; }).join("") + '</div>';
  }
  var bar = '<div class="reader-bar"><div class="r-row1">'
    + '<button class="btn btn-secondary btn-sm" ' + (r.idx <= 0 ? 'disabled' : '') + ' onclick="goChapter(' + (r.idx - 1) + ')">上一章</button>'
    + '<span style="font-size:12px;color:var(--muted)">第 ' + (r.idx + 1) + (total ? " / " + total : "") + ' 章</span>'
    + '<button class="btn btn-secondary btn-sm" ' + (total && r.idx >= total - 1 ? 'disabled' : '') + ' onclick="goChapter(' + (r.idx + 1) + ')">下一章</button></div>'
    + '<div class="r-tools"><div><button class="btn-ghost" onclick="changeFont(-1)">A-</button><button class="btn-ghost" onclick="changeFont(1)">A+</button></div>'
    + '<div style="display:flex;align-items:center"><span style="color:var(--muted);font-size:11px;margin-right:4px">主题</span>'
    + '<span class="dot-theme" style="background:#FCFBF7" onclick="setReaderTheme(\'paper\')"></span>'
    + '<span class="dot-theme" style="background:#F4E8CE" onclick="setReaderTheme(\'sepia\')"></span>'
    + '<span class="dot-theme" style="background:#1D1A17" onclick="setReaderTheme(\'night\')"></span></div></div></div><div id="drawerRoot"></div>';
  el("app").innerHTML = top + body + bar;
  applyReaderTheme();
}
function readerBack() {
  if (history.length > 1) history.back();
  else go("shelf");
}
function goChapter(i) {
  if (i < 0) return;
  var total = (S.reader.data && S.reader.data.total) || 0;
  if (total && i >= total) return;
  go("#/reader/" + encodeURIComponent(S.reader.bid) + "/" + i);
}
function changeFont(d) {
  S.reader.fontSize = Math.max(14, Math.min(28, S.reader.fontSize + d));
  api("/api/settings", { font_size: S.reader.fontSize });
  renderReader();
}
function setReaderTheme(t) { S.reader.theme = t; api("/api/settings", { theme: t }); renderReader(); }
function toggleTocDrawer() {
  var root = el("drawerRoot");
  if (!root) return;
  if (root.innerHTML) { root.innerHTML = ""; return; }
  root.innerHTML = '<div class="drawer-mask" onclick="toggleTocDrawer()"></div><div class="drawer"><div class="sec-label" style="padding:14px 16px">目录</div><div class="loading">加载目录…</div></div>';
  api("/api/book?book_id=" + encodeURIComponent(S.reader.bid)).then(function(j){
    if (!root.isConnected || !root.innerHTML) return;
    if (j.error) { root.querySelector(".drawer").innerHTML = '<div class="sec-label">目录</div><div class="loading">' + esc(j.error) + '</div>'; return; }
    var chs = j.chapters || [];
    root.innerHTML = '<div class="drawer-mask" onclick="toggleTocDrawer()"></div><div class="drawer"><div class="sec-label" style="padding:14px 16px;font-size:14px">《' + esc(j.meta.name) + '》目录</div>'
      + '<div class="drawer-list">' + chs.map(function(c){
          var cur = c.i === S.reader.idx;
          return '<div class="toc-row" style="' + (cur ? 'color:var(--accent);font-weight:700;background:var(--accent-soft)' : '') + '" id="drow-' + c.i + '" onclick="closeDrawerGo(' + c.i + ')">'
            + '<div class="n">' + esc(c.title) + '</div>' + (c.done ? '<span class="pill pill-green">已下</span>' : '') + '</div>';
        }).join("") + '</div></div>';
    var curEl = el("drow-" + S.reader.idx);
    if (curEl) curEl.scrollIntoView({block:"center"});
  });
}
function closeDrawerGo(i) {
  var root = el("drawerRoot");
  if (root) root.innerHTML = "";
  goChapter(i);
}

function loadLibrary() {
  return api("/api/library").then(function(j){
    S.library = j.books || [];
    S.activeCount = S.library.filter(function(b){ return b.state === "downloading" || b.state === "queued"; }).length;
  }).catch(function(){});
}
function renderCurrent(fetchIfNeeded) {
  renderTabs();
  switch (S.route) {
    case "search": renderSearch(); break;
    case "shelf":
      if (fetchIfNeeded) loadLibrary().then(function(){ if (S.route === "shelf") { renderShelf(); renderTabs(); } });
      else renderShelf();
      break;
    case "queue":
      if (fetchIfNeeded) loadLibrary().then(function(){ if (S.route === "queue") renderQueue(); });
      else renderQueue();
      break;
    case "mine": renderMine(); break;
    case "detail":
      if (fetchIfNeeded || !S.detail || (S.detail.meta && S.detail.meta.book_id !== S.bid)) loadDetail(S.bid);
      else renderDetail();
      break;
    case "reader":
      if (!S.reader.loadedKey || S.reader.loadedKey !== S.bid + ":" + S.idx) {
        S.reader.loadedKey = S.bid + ":" + S.idx;
        loadReader(S.bid, S.idx);
      } else renderReader();
      break;
  }
}
function route() {
  parseRoute();
  var rKey = S.route + ":" + (S.bid || "") + ":" + (S.idx || 0);
  if (S._lastRoute !== rKey) {
    S._lastRoute = rKey;
    if (S.route === "reader") {
      S.reader.loadedKey = "";
      renderCurrent(true);
      return;
    } else {
      document.body.classList.remove("reader-body");
    }
    renderCurrent(true);
  } else renderTabs();
}
window.addEventListener("hashchange", route);

S.libraryState = function(bid) { var b = libBook(bid); return b ? b.state : "none"; };
S.tickTimer = setInterval(function(){
  if (document.hidden) return;
  if (S.route === "queue" || S.activeCount > 0) {
    loadLibrary().then(function(){
      renderTabs();
      if (S.route === "queue") renderQueue();
      else if (S.route === "shelf" && S.activeCount > 0) renderShelf();
      else if (S.route === "detail" && S.detail && S.detail.meta && S.detail.meta.state !== S.libraryState(S.bid)) loadDetail(S.bid, true);
      else if (S.route === "search" && S.findMode === "kw" && S.activeCount > 0 && (!document.activeElement || document.activeElement.id !== "qInput")) renderSearch();
    });
  }
}, 1800);

api("/api/settings").then(function(s){
  if (s && !s.error) {
    S.settings = s;
    if (s.fmt) S.fmt = s.fmt;
    if (s.font_size) S.reader.fontSize = s.font_size;
    if (s.theme) S.reader.theme = s.theme;
  }
  loadAccount();
  loadLibrary().then(function(){
    if (!location.hash) history.replaceState(null, "", "#/search");
    route();
  });
}).catch(function(){ route(); });
</script>
</body>
</html>
'''
