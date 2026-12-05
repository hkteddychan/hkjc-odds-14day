const state = {
  view: "football",
  now: "",
  error: "",
  notice: "",
  meta: null,
  matches: [],
  alerts: [],
  alertCount: 0,
  selected: null,
  filters: { q: "", date: "", league: "", water: "", status: "", odds: "1" },
  markets: [],
  marketInfo: null,
  market: null,
  poly: { q: "", bucket: "hk_non_sport", relevance: "primary", closed: "open" },
  news: null,
  backtest: null,
  sources: null,
  watch: [],
  stakes: [],
  reportDate: "",
  dayReport: null,
  telegram: "",
  ask: "",
  answer: "",
};

const VIEWS = ["football", "markets", "watch", "reports", "backtest", "news", "ask", "sources"];

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function num(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(2) : "—";
}

function pct(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  return Number.isFinite(n) ? Math.round(n * 100) + "%" : "—";
}

function signed(value) {
  if (value === null || value === undefined || value === "") return "";
  const n = Number(value);
  if (!Number.isFinite(n)) return "";
  return (n > 0 ? "+" : "") + n.toFixed(2);
}

function vol(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  if (n >= 10000) return (n / 10000).toFixed(1) + "萬";
  if (n >= 1000) return (n / 1000).toFixed(1) + "千";
  return String(Math.round(n));
}

function pill(label) {
  const cls = { 高水: "high", 低水: "low", 近水: "near", 進行中: "live" }[label] || "";
  return `<span class="pill ${cls}">${esc(label || "無比較")}</span>`;
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", ...options });
  let data = {};
  try { data = await response.json(); } catch (_err) { data = {}; }
  if (response.status === 401) {
    showLogin(data.error || "");
    throw new Error(data.error || "未登入");
  }
  if (!response.ok || data.ok === false) throw new Error(data.error || "請求失敗");
  return data;
}

function showLogin(message) {
  document.querySelector("#app").classList.add("hidden");
  document.querySelector("#login").classList.remove("hidden");
  const box = document.querySelector("#login-error");
  if (box && message && message !== "未登入") box.textContent = message;
}

function showApp() {
  document.querySelector("#login").classList.add("hidden");
  document.querySelector("#app").classList.remove("hidden");
}

function params(obj) {
  const search = new URLSearchParams();
  Object.entries(obj).forEach(([key, value]) => {
    if (value) search.set(key, value);
  });
  return search.toString();
}

async function refreshFootball() {
  const data = await api("/api/matches?" + params(state.filters));
  state.matches = data.matches;
  state.meta = data.meta;
  state.alerts = data.alerts || [];
  state.alertCount = data.alert_count || state.alerts.length;
  if (!state.reportDate && data.meta && data.meta.as_of_date) state.reportDate = data.meta.as_of_date;
}

async function refreshMarkets() {
  const data = await api("/api/markets?" + params(state.poly));
  state.markets = data.markets;
  state.marketInfo = data;
}

async function refreshWatch() {
  state.watch = (await api("/api/watchlist")).items;
  state.stakes = (await api("/api/stakes")).entries;
}

async function load(view) {
  if (view === "football") await refreshFootball();
  if (view === "markets") await refreshMarkets();
  if (view === "watch") {
    if (!state.meta) await refreshFootball();
    await refreshWatch();
  }
  if (view === "reports") {
    if (!state.meta) await refreshFootball();
    if (state.reportDate) state.dayReport = await api("/api/report?date=" + state.reportDate);
  }
  if (view === "backtest") state.backtest = (await api("/api/backtest")).backtest;
  if (view === "news") state.news = await api("/api/news");
  if (view === "sources") state.sources = (await api("/api/sources")).sources;
}

async function go(view) {
  state.view = VIEWS.includes(view) ? view : "football";
  if (location.hash !== "#" + state.view) history.replaceState(null, "", "#" + state.view);
  state.error = "";
  try { await load(state.view); }
  catch (err) { state.error = err.message; }
  render();
}

function staleNote() {
  const asOf = state.meta && state.meta.as_of;
  if (!asOf || !state.now) return "";
  const a = Date.parse(asOf.slice(0, 19).replace(" ", "T") + "+08:00");
  const b = Date.parse(state.now.slice(0, 19).replace(" ", "T") + "+08:00");
  if (!Number.isFinite(a) || !Number.isFinite(b)) return "";
  const mins = Math.abs(b - a) / 60000;
  if (mins < 180) return "";
  return `賠率快照係 ${esc(asOf)}，而家 ${esc(state.now)}。中間的改水未必已收錄。`;
}

function chips(name, current, options) {
  return options.map(([value, label]) => (
    `<button type="button" class="chip" data-filter="${name}" data-value="${esc(value)}" aria-pressed="${current === value ? "true" : "false"}">${esc(label)}</button>`
  )).join("");
}

function footballHtml() {
  const meta = state.meta || {};
  const dates = [""].concat(meta.dates || []);
  const leagues = meta.leagues || [];
  const rows = state.matches.map((match) => {
    const had = match.had || {};
    const hdc = match.hdc || {};
    const hil = match.hil || {};
    const home = hdc.home || {};
    const away = hdc.away || {};
    const current = state.selected && state.selected.match.id === match.id;
    return `<tr class="row" data-open="${esc(match.id)}" aria-current="${current ? "true" : "false"}">
      <td data-label="開賽">${esc(match.kickoff_label || "—")}<br>${pill(match.status_group === "進行中" ? "進行中" : match.status_zh)}</td>
      <td data-label="聯賽">${esc(match.league || "—")}</td>
      <td data-label="賽事"><strong>${esc(match.home)}</strong> 對 <strong>${esc(match.away)}</strong><br><span class="muted">${esc(match.id)} · ${esc(match.grade)}等</span></td>
      <td class="nums" data-label="主客和">${num(had.home)} ${pct((had.probs || [])[0])}<br>${num(had.draw)} ${pct((had.probs || [])[1])}<br>${num(had.away)} ${pct((had.probs || [])[2])}</td>
      <td data-label="讓球">${esc(hdc.line || "—")}</td>
      <td data-label="主">${pill(home.label)} <span class="nums">${num(hdc.home_water)} ${signed(home.diff)}</span></td>
      <td data-label="客">${pill(away.label)} <span class="nums">${num(hdc.away_water)} ${signed(away.diff)}</span></td>
      <td data-label="大細">${esc(hil.line || "—")}<br>${pill("無比較")}</td>
    </tr>`;
  }).join("");
  const alerts = (state.alerts || []).slice(0, 4).map((item) => (
    `<article><strong>${esc(item.type)}</strong> ${esc(item.title)} — ${esc(item.detail)}</article>`
  )).join("");
  const detail = state.selected ? detailHtml(state.selected) : "";
  return `<div class="top"><div><h2>足球</h2><p>快照 ${esc(meta.as_of || "—")} · 有賠率 ${esc(meta.n_with_odds)} · 同一盤口比較 ${esc(meta.n_compared)} · 高水 ${esc(meta.n_high)}</p></div></div>
    ${staleNote() ? `<p class="banner">${staleNote()}</p>` : ""}
    ${state.error ? `<p class="error">${esc(state.error)}</p>` : ""}
    <div class="filters">
      <input id="q" type="search" placeholder="球隊、聯賽或編號" value="${esc(state.filters.q)}">
      <select id="league"><option value="">全部聯賽</option>${leagues.map((league) => `<option ${league === state.filters.league ? "selected" : ""}>${esc(league)}</option>`).join("")}</select>
      ${chips("date", state.filters.date, dates.map((date) => [date, date ? date.slice(5) : "全部日期"]))}
      ${chips("water", state.filters.water, [["", "全部水位"], ["高水", "高水"], ["低水", "低水"], ["近水", "近水"], ["無比較", "無比較"]])}
      ${chips("status", state.filters.status, [["", "全部狀態"], ["未開賽", "未開賽"], ["進行中", "進行中"], ["完場", "完場"]])}
      <label class="check"><input id="odds" type="checkbox" ${state.filters.odds === "1" ? "checked" : ""}> 只顯示有賠率</label>
    </div>
    <p class="muted">呢個篩選 ${state.matches.length} 場。入球大細一律無外圍比較。</p>
    ${alerts ? `<div class="list">${alerts}</div>` : ""}
    <div class="workspace ${state.selected ? "has-detail" : ""}">
      <div class="table-wrap"><table><thead><tr><th>開賽</th><th>聯賽</th><th>賽事</th><th>主客和</th><th>讓球</th><th>主</th><th>客</th><th>大細</th></tr></thead><tbody>${rows || `<tr><td colspan="8">沒有符合的場次。</td></tr>`}</tbody></table></div>
      ${detail}
    </div>`;
}

function detailHtml(payload) {
  const match = payload.match;
  const hdc = match.hdc || {};
  const changes = payload.changes || [];
  const moves = changes.filter((row) => row.kind === "改水");
  const opens = changes.filter((row) => row.kind === "開盤");
  const watched = state.watch.some((item) => item.kind === "match" && item.id === match.id);
  const books = (hdc.books || []).map((book) => (
    `<tr><td>${esc(book.book)}</td><td class="nums">${num(book.home)}</td><td class="nums">${num(book.away)}</td></tr>`
  )).join("");
  const pools = (match.pools || []).map((pool) => (
    `<span class="pool ${pool.state === "已解析" ? "done" : "todo"}">${esc(pool.name || pool.code)} · ${esc(pool.state)}</span>`
  )).join("");
  const paragraphs = (match.report_paragraphs || []).map((line) => `<p>${esc(line)}</p>`).join("");
  const moveRows = moves.slice(-8).map((row) => (
    `<li>${esc(row.side)}隊${esc(row.field)} ${num(row.from)} → ${num(row.to)} · ${esc(row.at || "")}</li>`
  )).join("");
  return `<aside class="detail">
    <button type="button" id="close-detail" class="btn">返回名單</button>
    <h2>${esc(match.home)} 對 ${esc(match.away)}</h2>
    <p class="muted">${esc(match.league)} · ${esc(match.kickoff_label)} · ${esc(match.status_zh)} · ${esc(match.grade)}等</p>
    <div class="actions">
      <button type="button" id="watch-btn">${watched ? "移出觀察" : "加入觀察"}</button>
      <button type="button" id="copy-report">複製文字報告</button>
    </div>
    <div class="prose">${paragraphs}</div>
    <p class="subhead">同一盤口外圍</p>
    ${hdc.comparison === "有比較" ? `<p>${esc(hdc.basis_note || "")} · 基準 ${esc(hdc.basis_book || "—")} · ${esc(hdc.n_books || 0)} 間</p>
      <p class="muted">馬會 ${esc(hdc.update_label || "—")}<br>外圍 ${esc(hdc.overseas_update_label || "—")}</p>
      ${(hdc.time_notes || []).map((note) => `<p>${esc(note)}</p>`).join("")}
      ${hdc.flat_high_side ? `<p>平手盤高水在${esc(hdc.flat_high_side)}隊。</p>` : ""}
      <table class="books"><thead><tr><th>莊家</th><th>主</th><th>客</th></tr></thead><tbody>${books}</tbody></table>` : `<p>讓球無比較。</p>`}
    <p class="subhead">開售盤種</p>
    <div>${pools || "未見"}</div>
    <p class="subhead">本庫價格軌</p>
    <p class="muted">最早 ${opens.length} 個價，其後改水 ${moves.length} 次。時間係輪詢偵測到唔同的時刻。</p>
    ${moveRows ? `<ul>${moveRows}</ul>` : "<p>兩次輪詢之間未見改水。</p>"}
    <form id="stake-form" class="stack">
      <p class="subhead">注碼紀錄</p>
      <p class="fine">只寫入這個已登入的個人站。不會向任何莊家落注。</p>
      <label>選擇<input name="selection" required placeholder="例如：主隊讓球"></label>
      <label>注碼<input name="units" type="number" min="1" step="1" required></label>
      <label>賠率（可留空）<input name="odds" type="number" step="0.01"></label>
      <label>備註<input name="note"></label>
      <button type="submit">記下</button>
    </form>
    ${state.notice ? `<p class="muted">${esc(state.notice)}</p>` : ""}
  </aside>`;
}

function marketsHtml() {
  const info = state.marketInfo || {};
  const stats = info.stats || {};
  const cards = state.markets.map((market) => {
    const outcomes = (market.outcomes || []).slice(0, 4).map((outcome) => (
      `<div class="outcome"><span>${esc(outcome.name)}</span><strong>${pct(outcome.price)}</strong><i style="width:${Math.max(0, Math.min(100, Math.round((outcome.price || 0) * 100)))}%"></i></div>`
    )).join("");
    const move = market.price_move ? `<p class="muted">自上次收集 ${pct(market.price_move.from)} → ${pct(market.price_move.to)}</p>` : "";
    return `<article class="card" data-market="${esc(market.id)}">
      <header><span>${esc((market.tags || [])[0] || (market.bucket === "hk_sport" ? "體育" : "香港"))}</span><span>${market.closed ? "已結束" : "未結束"}</span></header>
      <h3>${esc(market.question || market.event_title)}</h3>
      ${outcomes}
      ${move}
      <p class="muted">成交 ${vol(market.volume)} · ${esc(market.end_label || "無截止時間")}</p>
    </article>`;
  }).join("");
  const detail = state.market ? `<aside class="detail"><button type="button" id="close-market" class="btn">返回</button><div class="prose">${(state.market.report_paragraphs || []).map((line) => `<p>${esc(line)}</p>`).join("")}</div><p><a href="${esc(state.market.url || "#")}" target="_blank" rel="noopener noreferrer">去公開市場頁</a></p></aside>` : "";
  return `<div class="top"><div><h2>預測市場</h2><p>已收集 ${esc(stats.markets_kept || 0)} 個香港相關市場，未結束 ${esc(stats.open || 0)}。${stats.truncated ? "搜尋有截斷。" : "主搜尋已翻完回報的頁。"}</p></div></div>
    <p class="fine">${esc(stats.note || "")}</p>
    ${state.error ? `<p class="error">${esc(state.error)}</p>` : ""}
    <div class="filters">
      <input id="pq" type="search" placeholder="搜尋市場" value="${esc(state.poly.q)}">
      ${chips("bucket", state.poly.bucket, [["hk_non_sport", "香港非體育"], ["hk_sport", "香港體育"], ["", "全部"]])}
      ${chips("closed", state.poly.closed, [["open", "未結束"], ["closed", "已結束"], ["", "不限"]])}
      ${chips("relevance", state.poly.relevance, [["primary", "標籤或標題"], ["", "包括全部"]])}
    </div>
    ${info.limited ? `<p class="banner">符合 ${info.matched} 個，呢度只顯示成交較前的 200 個。收窄篩選可以睇清楚啲。</p>` : `<p class="muted">顯示 ${state.markets.length} 個。</p>`}
    <div class="workspace ${state.market ? "has-detail" : ""}"><div class="cards">${cards || "<p>未有市場。若未收集，請在本機執行 python3 -m personal build --network。</p>"}</div>${detail}</div>`;
}

function watchHtml() {
  const names = new Map((state.matches || []).map((match) => [match.id, `${match.home} 對 ${match.away}`]));
  const items = state.watch.map((item) => (
    `<article><strong>${item.kind === "match" ? "足球" : "市場"}</strong> ${esc(names.get(item.id) || item.id)} <button type="button" data-unwatch="${esc(item.kind)}:${esc(item.id)}">移除</button></article>`
  )).join("");
  const stakes = state.stakes.map((row) => (
    `<article>${esc(row.created_at)} · ${esc(row.selection || row.ref_id)} · 注碼 ${esc(row.units)} · ${esc(row.result)}
      <select data-stake="${esc(row.id)}">${["未結算", "贏", "輸", "走水", "半贏", "半輸"].map((result) => `<option ${result === row.result ? "selected" : ""}>${esc(result)}</option>`).join("")}</select>
      <button type="button" data-del-stake="${esc(row.id)}">刪除</button></article>`
  )).join("");
  return `<h2>觀察同紀錄</h2><p class="fine">觀察名單同注碼只存在這個已登入的個人站。紀錄不等於落注。</p>
    <div class="list">${items || "<p>未有觀察。</p>"}</div>
    <h2>注碼紀錄</h2><div class="list">${stakes || "<p>未有紀錄。</p>"}</div>`;
}

function reportsHtml() {
  const dates = (state.meta && state.meta.dates) || [];
  const text = state.dayReport ? state.dayReport.text : "揀一日。";
  return `<h2>文字報告</h2>
    <div class="filters"><select id="report-date">${dates.map((date) => `<option ${date === state.reportDate ? "selected" : ""}>${esc(date)}</option>`).join("")}</select>
      <button type="button" id="tg-preview">睇 Telegram 待發稿</button>
      <button type="button" id="tg-stage">存入待發稿</button>
      <button type="button" id="tg-send">發送</button></div>
    <p class="fine">發送按鈕會被拒絕。目的地未確認，程式不准送出。</p>
    ${state.notice ? `<p class="banner">${esc(state.notice)}</p>` : ""}
    <pre class="report">${esc(text)}</pre>
    ${state.telegram ? `<h2>待發稿</h2><pre class="report">${esc(state.telegram)}</pre>` : ""}`;
}

function backtestHtml() {
  const bt = state.backtest;
  if (!bt) return "<p>未有回測。</p>";
  const picks = (bt.picks || []).map((pick) => (
    `<tr><td>${esc(pick.date)}</td><td>${esc(pick.match)}</td><td>${esc(pick.line)} ${esc(pick.side)}</td><td class="nums">${num(pick.hk_water)}</td><td>${esc(pick.score)}</td><td class="nums">${esc(pick.pnl)}</td></tr>`
  )).join("");
  return `<h2>球季回測骨架</h2><p>${esc(bt.rules || "")}</p>
    <div class="kpis">
      <div class="kpi"><span>已完場輸入</span><strong>${esc(bt.n_settled_inputs)}</strong></div>
      <div class="kpi"><span>高水注項</span><strong>${esc(bt.n_picks)}</strong></div>
      <div class="kpi"><span>盈虧</span><strong>${esc(bt.pnl)}</strong></div>
      <div class="kpi"><span>回報率</span><strong>${bt.roi_pct === null || bt.roi_pct === undefined ? "—" : esc(bt.roi_pct) + "%"}</strong></div>
    </div>
    <p class="banner">${esc((bt.season || {}).coverage || "")} 水位史 ${esc(bt.history_first || "—")} 至 ${esc(bt.history_last || "—")}。</p>
    <ul>${(bt.blocked || []).map((line) => `<li>${esc(line)}</li>`).join("")}</ul>
    ${picks ? `<table class="books"><thead><tr><th>日期</th><th>賽事</th><th>盤</th><th>水位</th><th>比分</th><th>盈虧</th></tr></thead><tbody>${picks}</tbody></table>` : "<p>今次快照沒有可結算的高水注項。引擎已跑完。</p>"}`;
}

function newsHtml() {
  const news = state.news || { items: [], sources: [] };
  const health = (news.sources || []).map((source) => (
    `<span class="pool ${source.ok ? "done" : "todo"}">${esc(source.name)} ${source.ok ? source.count : "失敗"}</span>`
  )).join("");
  const items = (news.items || []).map((item) => (
    `<article><span class="muted">${esc(item.source)} · ${esc(item.published || "")} · ${esc(item.via || "")}</span><br><a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.title)}</a></article>`
  )).join("");
  return `<h2>新聞</h2><p class="fine">只讀公開來源。${esc(news.fetched_at_hkt || "")}</p><div>${health}</div><div class="list">${items || "<p>未有標題。</p>"}</div>`;
}

function askHtml() {
  const examples = ["而家有邊幾場高水？", "聽日英超", "盤種仲有幾多未解析？", "回測得幾多場？", "香港預測市場"];
  return `<h2>問盤</h2><p class="fine">用已同步的快照做規則整理，不會呼叫收費模型。</p>
    <div class="filters">${examples.map((text) => `<button type="button" class="chip" data-ask="${esc(text)}">${esc(text)}</button>`).join("")}</div>
    <form id="ask-form"><textarea id="question">${esc(state.ask)}</textarea><button type="submit">問</button></form>
    ${state.answer ? `<pre class="report">${esc(state.answer)}</pre>` : ""}`;
}

function sourcesHtml() {
  const src = state.sources;
  if (!src) return "<p>未有來源狀態。</p>";
  const limits = (src.limits || []).map((item) => `<article><strong>${esc(item.title)}</strong><p>${esc(item.detail)}</p></article>`).join("");
  const pools = ((src.hkjc || {}).pool_coverage || []).slice(0, 12).map((row) => (
    `<span class="pool ${row.state === "已解析" ? "done" : "todo"}">${esc(row.name || row.code)} ${esc(row.count)}</span>`
  )).join("");
  const news = (src.news || []).map((row) => `<li>${esc(row.name)}：${row.ok ? "通" : "失敗 " + (row.error || "")} · ${esc(row.via || "")}</li>`).join("");
  return `<h2>來源同限制</h2>
    <p>伺服器 ${esc(src.server_now_hkt)} · 賠率快照 ${esc(src.as_of || "—")} · 個人站同步 ${esc(src.personal_generated_at || "—")}</p>
    <div class="kpis">
      <div class="kpi"><span>場次</span><strong>${esc((src.hkjc || {}).matches)}</strong></div>
      <div class="kpi"><span>輪詢次數</span><strong>${esc((src.hkjc || {}).sweeps)}</strong></div>
      ${(src.usage || {}).api_requests == null ? "" : `<div class="kpi"><span>已登入請求</span><strong>${esc(src.usage.api_requests)}</strong></div>`}
    </div>
    <p class="fine">${esc((src.usage || {}).note || "")}</p>
    <p class="subhead">盤種覆蓋（前 12）</p><div>${pools}</div>
    <p class="subhead">新聞</p><ul>${news}</ul>
    <p class="subhead">未解決</p><div class="list">${limits}</div>
    <p class="fine">跟盤：${esc((src.schedule || {}).cadence || "")}</p>`;
}

function render() {
  const active = document.activeElement;
  const activeId = active && active.id;
  const pos = active && typeof active.selectionStart === "number" ? active.selectionStart : null;
  document.querySelectorAll(".rail a").forEach((link) => {
    link.setAttribute("aria-current", link.dataset.view === state.view ? "page" : "false");
  });
  const views = {
    football: footballHtml, markets: marketsHtml, watch: watchHtml, reports: reportsHtml,
    backtest: backtestHtml, news: newsHtml, ask: askHtml, sources: sourcesHtml,
  };
  document.querySelector("#main").innerHTML = (views[state.view] || footballHtml)();
  bindMain();
  if (activeId) {
    const next = document.getElementById(activeId);
    if (next) {
      next.focus();
      if (pos !== null && next.setSelectionRange) next.setSelectionRange(pos, pos);
    }
  }
}

function bindMain() {
  const q = document.getElementById("q");
  if (q) q.addEventListener("input", (event) => {
    state.filters.q = event.target.value;
    clearTimeout(bindMain.timer);
    bindMain.timer = setTimeout(() => go(state.view), 250);
  });
  const league = document.getElementById("league");
  if (league) league.addEventListener("change", () => { state.filters.league = league.value; go("football"); });
  const odds = document.getElementById("odds");
  if (odds) odds.addEventListener("change", () => { state.filters.odds = odds.checked ? "1" : ""; go("football"); });
  document.querySelectorAll("[data-filter]").forEach((button) => {
    button.addEventListener("click", () => {
      const name = button.dataset.filter;
      const value = button.dataset.value;
      if (state.view === "markets") state.poly[name] = value;
      else state.filters[name] = value;
      go(state.view);
    });
  });
  document.querySelectorAll("[data-open]").forEach((row) => {
    row.addEventListener("click", () => openMatch(row.dataset.open));
  });
  document.querySelectorAll("[data-market]").forEach((card) => {
    card.addEventListener("click", () => openMarket(card.dataset.market));
  });
  const close = document.getElementById("close-detail");
  if (close) close.addEventListener("click", () => { state.selected = null; state.notice = ""; render(); });
  const closeMarket = document.getElementById("close-market");
  if (closeMarket) closeMarket.addEventListener("click", () => { state.market = null; render(); });
  const watch = document.getElementById("watch-btn");
  if (watch && state.selected) watch.addEventListener("click", () => toggleWatch("match", state.selected.match.id));
  const copy = document.getElementById("copy-report");
  if (copy && state.selected) copy.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(state.selected.match.report_text || ""); state.notice = "已複製報告。"; }
    catch (_err) { state.notice = "呢個瀏覽器未複製到。"; }
    render();
  });
  const stake = document.getElementById("stake-form");
  if (stake) stake.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(stake);
    try {
      await api("/api/stakes", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          kind: "match",
          ref_id: state.selected.match.id,
          selection: form.get("selection"),
          units: Number(form.get("units")),
          odds: form.get("odds") || null,
          note: form.get("note") || "",
        }),
      });
      state.stakes = (await api("/api/stakes")).entries;
      state.notice = "已記下。呢個紀錄不會送到任何莊家。";
    } catch (err) { state.notice = err.message; }
    render();
  });
  const pq = document.getElementById("pq");
  if (pq) pq.addEventListener("input", (event) => {
    state.poly.q = event.target.value;
    clearTimeout(bindMain.ptimer);
    bindMain.ptimer = setTimeout(() => go("markets"), 250);
  });
  document.querySelectorAll("[data-unwatch]").forEach((button) => {
    button.addEventListener("click", async () => {
      const [kind, id] = button.dataset.unwatch.split(":");
      await api("/api/watchlist?kind=" + encodeURIComponent(kind) + "&id=" + encodeURIComponent(id), { method: "DELETE" });
      await refreshWatch();
      render();
    });
  });
  document.querySelectorAll("[data-stake]").forEach((select) => {
    select.addEventListener("change", async () => {
      await api("/api/stakes", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ id: select.dataset.stake, result: select.value }),
      });
      await refreshWatch();
      render();
    });
  });
  document.querySelectorAll("[data-del-stake]").forEach((button) => {
    button.addEventListener("click", async () => {
      await api("/api/stakes?id=" + encodeURIComponent(button.dataset.delStake), { method: "DELETE" });
      await refreshWatch();
      render();
    });
  });
  const reportDate = document.getElementById("report-date");
  if (reportDate) reportDate.addEventListener("change", async () => {
    state.reportDate = reportDate.value;
    state.dayReport = await api("/api/report?date=" + state.reportDate);
    render();
  });
  const preview = document.getElementById("tg-preview");
  if (preview) preview.addEventListener("click", async () => {
    const data = await api("/api/telegram/preview");
    state.telegram = data.text;
    state.notice = "待發稿已組好，沒有發送。";
    render();
  });
  const stage = document.getElementById("tg-stage");
  if (stage) stage.addEventListener("click", async () => {
    const data = await api("/api/telegram/stage", { method: "POST" });
    state.notice = data.sent ? "不應發送。" : "已存入本機待發稿 " + data.file + "，沒有發送。";
    render();
  });
  const send = document.getElementById("tg-send");
  if (send) send.addEventListener("click", async () => {
    try {
      await api("/api/telegram/send", { method: "POST" });
      state.notice = "發送路徑不應成功。";
    } catch (err) { state.notice = err.message; }
    render();
  });
  document.querySelectorAll("[data-ask]").forEach((button) => {
    button.addEventListener("click", () => { state.ask = button.dataset.ask; ask(); });
  });
  const askForm = document.getElementById("ask-form");
  if (askForm) askForm.addEventListener("submit", (event) => {
    event.preventDefault();
    state.ask = document.getElementById("question").value;
    ask();
  });
}

async function openMatch(id) {
  try {
    state.selected = await api("/api/matches?id=" + encodeURIComponent(id));
    state.notice = "";
    if (!state.watch.length) state.watch = (await api("/api/watchlist")).items;
  } catch (err) { state.error = err.message; }
  render();
}

async function openMarket(id) {
  try { state.market = (await api("/api/markets?id=" + encodeURIComponent(id))).market; }
  catch (err) { state.error = err.message; }
  render();
}

async function toggleWatch(kind, id) {
  const exists = state.watch.some((item) => item.kind === kind && item.id === id);
  if (exists) await api("/api/watchlist?kind=" + kind + "&id=" + encodeURIComponent(id), { method: "DELETE" });
  else await api("/api/watchlist", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ kind, id }) });
  state.watch = (await api("/api/watchlist")).items;
  render();
}

async function ask() {
  try {
    const data = await api("/api/assistant", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question: state.ask }),
    });
    state.answer = data.text;
  } catch (err) { state.answer = err.message; }
  render();
}

document.querySelectorAll(".rail a").forEach((link) => {
  link.addEventListener("click", (event) => {
    event.preventDefault();
    state.selected = null;
    state.market = null;
    state.notice = "";
    go(link.dataset.view);
  });
});

document.querySelector("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const password = document.querySelector("#password").value;
  const response = await fetch("/api/session", {
    method: "POST",
    credentials: "same-origin",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ password }),
  });
  const data = await response.json();
  if (!response.ok) {
    document.querySelector("#login-error").textContent = data.error || "登入失敗";
    return;
  }
  document.querySelector("#password").value = "";
  state.now = data.server_now_hkt || "";
  showApp();
  await go((location.hash || "#football").slice(1));
});

document.querySelector("#logout").addEventListener("click", async () => {
  await fetch("/api/session", { method: "DELETE", credentials: "same-origin" });
  state.selected = null;
  showLogin("");
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && state.selected) {
    state.selected = null;
    render();
  }
});

fetch("/api/session", { credentials: "same-origin" })
  .then((response) => response.json())
  .then((data) => {
    if (data.authenticated) {
      state.now = data.server_now_hkt || "";
      showApp();
      go((location.hash || "#football").slice(1));
    }
  })
  .catch(() => {});
