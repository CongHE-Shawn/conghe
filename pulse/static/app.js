/* Today Pulse front-end — dependency-free vanilla JS */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const WEEKDAY_FULL = ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"];
  const WEEKDAY_SHORT = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

  const state = {
    data: null,
    status: null,
    activeHot: "toutiao",
    expandedCats: new Set(),
    intelFilter: "all",
    intelQuery: "",
    intelLimit: 18,
    allItems: [],
    refreshActive: false,
    refreshStartedAt: 0,
    pollTimer: null,
    pollFailures: 0,
    toastTimer: null,
    autoBooted: false,
  };

  // ---------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------
  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    if (!url) return "";
    const s = String(url).trim();
    if (s.startsWith("http://") || s.startsWith("https://")) return s;
    return "";
  }

  function linkTag(url, cls, inner, extraAttrs) {
    const u = safeUrl(url);
    if (!u) return `<div class="${cls}" ${extraAttrs || ""}>${inner}</div>`;
    return `<a class="${cls}" href="${esc(u)}" target="_blank" rel="noopener noreferrer" ${extraAttrs || ""}>${inner}</a>`;
  }

  function articleHref(it) {
    if (it && it.id) return `/pulse/read/${encodeURIComponent(it.id)}`;
    return safeUrl(it && it.url);
  }

  function articleLink(it, cls, inner, extraAttrs) {
    const u = articleHref(it);
    if (!u) return `<div class="${cls}" ${extraAttrs || ""}>${inner}</div>`;
    return `<a class="${cls}" href="${esc(u)}" ${extraAttrs || ""}>${inner}</a>`;
  }

  function hotHref(listId, it, index) {
    const rank = it && it.rank != null ? it.rank : (index + 1);
    return `/pulse/hot/${encodeURIComponent(listId)}/${Number(rank)}`;
  }

  function fmtNum(n, digits = 2) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    return v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function roundTemp(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    return String(Math.round(v));
  }

  function signedPct(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    return `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
  }

  function pctClass(n) {
    const v = Number(n);
    if (v > 0) return "up";
    if (v < 0) return "down";
    return "flat";
  }

  function pctArrow(n) {
    const v = Number(n);
    return v > 0 ? "▲" : v < 0 ? "▼" : "•";
  }

  function isoTime(iso) {
    if (!iso) return "—";
    return String(iso).length >= 16 ? String(iso).slice(11, 16) : String(iso);
  }

  function isoDateTimeShort(iso) {
    if (!iso) return "—";
    const s = String(iso);
    return s.length >= 16 ? `${s.slice(5, 10)} ${s.slice(11, 16)}` : s;
  }

  function shanghaiNow() {
    const d = new Date(Date.now() + 8 * 3600 * 1000);
    const y = d.getUTCFullYear();
    const m = d.getUTCMonth() + 1;
    const day = d.getUTCDate();
    const pad = (x) => String(x).padStart(2, "0");
    const start = Date.UTC(y, 0, 1);
    const todayUTC = Date.UTC(y, m - 1, day);
    const doy = Math.floor((todayUTC - start) / 86400000) + 1;
    const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
    const daysInYear = leap ? 366 : 365;
    return {
      y, m, day, doy, daysInYear,
      hour: d.getUTCHours(), minute: d.getUTCMinutes(), second: d.getUTCSeconds(),
      wd: d.getUTCDay(),
      dateStr: `${y}-${pad(m)}-${pad(day)}`,
      timeStr: `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`,
      dateCn: `${y}年${m}月${day}日 ${WEEKDAY_FULL[d.getUTCDay()]}`,
      progress: (doy - 1 + (d.getUTCHours() * 3600 + d.getUTCMinutes() * 60 + d.getUTCSeconds()) / 86400) / daysInYear * 100,
    };
  }

  function showToast(message, isError) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.toggle("error", Boolean(isError));
    el.classList.add("show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => el.classList.remove("show"), 3600);
  }

  async function fetchJSON(url, options) {
    const resp = await fetch(url, Object.assign({ cache: "no-store" }, options || {}));
    let payload = null;
    try { payload = await resp.json(); } catch (e) { payload = null; }
    if (!resp.ok) {
      const err = new Error((payload && (payload.message || payload.error)) || `HTTP ${resp.status}`);
      err.status = resp.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  // ---------------------------------------------------------------------
  // Clock + freshness chip
  // ---------------------------------------------------------------------
  function tickClock() {
    const n = shanghaiNow();
    const clock = $("liveClock");
    const date = $("liveDate");
    const prog = $("yearProgressText");
    if (clock) clock.textContent = n.timeStr;
    if (date) date.textContent = n.dateCn;
    if (prog) prog.textContent = `第 ${n.doy} 天 / 年度 ${n.progress.toFixed(1)}%`;
    if (!state.refreshActive) updateFreshnessChip(n);
  }

  function updateFreshnessChip(nowObj) {
    const chip = $("pipelineChip");
    const text = $("pipelineChipText");
    if (!chip || !text) return;
    chip.classList.remove("warn", "busy", "err");
    if (state.refreshActive) {
      chip.classList.add("busy");
      text.textContent = "刷新中…";
      return;
    }
    const now = nowObj || shanghaiNow();
    if (!state.data) {
      chip.classList.add("warn");
      text.textContent = "数据准备中";
      return;
    }
    if (state.data.date !== now.dateStr) {
      chip.classList.add("warn");
      text.textContent = "昨日数据 · 待刷新";
      return;
    }
    const st = state.status;
    if (st && st.state === "error") {
      chip.classList.add("err");
      text.textContent = "刷新异常 · 显示旧数据";
      return;
    }
    text.textContent = "数据在线";
  }

  // ---------------------------------------------------------------------
  // Rendering
  // ---------------------------------------------------------------------
  function renderAll(data) {
    state.data = data;
    state.allItems = flattenIntel(data);
    const loading = $("loadingScreen");
    const dash = $("dashboard");
    if (loading) loading.hidden = true;
    if (dash) dash.hidden = false;

    renderBackground(data);
    renderBriefing(data);
    renderWeather(data);
    renderStats(data);
    renderTicker(data);
    renderHotTabs(data);
    renderHotList();
    renderMarkets(data);
    renderCategories(data);
    renderIntelFilters();
    renderIntelList();
    renderQuote(data);
    renderHistory(data);
    renderSources(data);
    renderFooter(data);
    updateFreshnessChip();
    document.title = `今日脉冲 · ${data.date_short || data.date} ${data.weekday || ""}`;
  }

  function renderBackground(data) {
    const bg = $("bgLayer");
    if (!bg) return;
    bg.style.backgroundImage = "url('/api/wallpaper')";
  }

  function renderBriefing(data) {
    const b = data.briefing || {};
    const wd = data.weekday || "";
    $("briefingDate").textContent = `${data.date_short || ""} · ${wd} · 第 ${data.day_of_year || "—"} 天`;
    $("briefingHeadline").textContent = b.headline || "今日脉冲：全网情报已刷新";
    $("briefingSummary").textContent = b.summary || "今日简报生成中。";
    $("heroWatermark").textContent = String(data.date || "").slice(-2) || "26";

    const badge = $("aiBadge");
    if (badge) {
      const model = String(b.model || "qwen3:0.6b").toUpperCase();
      badge.textContent = b.ollama_ok ? `夸张润色 · ${model}` : "夸张润色 · 本地编辑";
      badge.classList.toggle("fallback", !b.ollama_ok);
    }

    const hl = Array.isArray(b.highlights) ? b.highlights : [];
    $("briefingHighlights").innerHTML = hl.slice(0, 6).map((h) =>
      `<div class="hl-item"><span class="hl-tag">${esc(h.tag || "要闻")}</span><span class="hl-text" title="${esc(h.text || "")}">${esc(h.text || "")}</span></div>`
    ).join("");

    const tone = b.tone || {};
    let srcNote = b.summary_source === "ollama" ? "Ollama 夸张润色 · 数字/名称锁定" : "本地夸张编辑 · 数字/名称锁定";
    if (tone.titles_total) srcNote += ` · 标题 ${tone.titles_polished}/${tone.titles_total}`;
    if (tone.summaries_total) srcNote += ` · 摘要 ${tone.summaries_polished}/${tone.summaries_total}`;
    if (tone.hot_items) srcNote += ` · 热榜点评 ${tone.hot_polished}/${tone.hot_items}`;
    $("summarySourceNote").textContent = srcNote;
    const elapsed = (b.generated_ms || 0) / 1000;
    $("generatedAt").textContent = `快照 ${isoTime(data.generated_at)} 生成 · 采集 ${data.meta ? data.meta.elapsed_sec : "—"}s${elapsed ? ` · AI ${elapsed.toFixed(1)}s` : ""}`;
  }

  function renderWeather(data) {
    const w = data.weather || {};
    const cur = w.current || {};
    const today = w.today || {};
    const air = data.air || w.air || {};
    $("weatherUpdated").textContent = w.updated_at ? `更新 ${isoTime(w.updated_at)}` : "";
    $("weatherIcon").textContent = cur.icon || "🌡️";
    $("weatherTemp").textContent = cur.temp != null ? `${roundTemp(cur.temp)}°` : "--°";
    $("weatherCond").textContent = cur.condition || "暂无天气数据";
    $("weatherHigh").textContent = today.max != null ? `最高 ${roundTemp(today.max)}°` : "最高 --°";
    $("weatherLow").textContent = today.min != null ? `最低 ${roundTemp(today.min)}°` : "最低 --°";

    const facts = [
      ["体感温度", cur.feels_like != null ? `${cur.feels_like}℃` : "—"],
      ["相对湿度", cur.humidity != null ? `${Math.round(cur.humidity)}%` : "—"],
      ["风向风力", `${cur.wind_dir || "—"} ${cur.wind_level != null ? cur.wind_level + "级" : ""}`.trim()],
      ["降水量", cur.precipitation != null ? `${cur.precipitation} mm` : "—"],
    ];
    $("weatherFacts").innerHTML = facts.map(([k, v]) =>
      `<div class="wfact"><div class="wf-label">${esc(k)}</div><div class="wf-value" title="${esc(v)}">${esc(v)}</div></div>`
    ).join("");

    const aqiRow = $("aqiRow");
    if (air && air.aqi != null) {
      const color = air.color || "#ffd166";
      const pctW = Math.max(4, Math.min(100, (Number(air.aqi) / 300) * 100));
      aqiRow.innerHTML = `
        <span class="aqi-label">空气质量</span>
        <span class="aqi-pill" style="color:${esc(color)};background:${esc(color)}1f;border:1px solid ${esc(color)}55">AQI ${Math.round(air.aqi)} · ${esc(air.level || "")}</span>
        <span class="aqi-track"><i style="width:${pctW.toFixed(1)}%;background:${esc(color)}"></i></span>
        <span class="aqi-extra">PM2.5 ${esc(air.pm2_5 != null ? air.pm2_5 : "—")} · PM10 ${esc(air.pm10 != null ? air.pm10 : "—")}</span>`;
    } else {
      aqiRow.innerHTML = '<span class="aqi-label">空气质量</span><span class="aqi-extra">暂无空气质量数据</span>';
    }
    $("weatherAdvice").textContent = w.advice || "出门前记得看一眼窗外。";

    const hours = Array.isArray(w.hourly) ? w.hourly.slice(0, 7) : [];
    $("hourlyStrip").innerHTML = hours.map((h) => `
      <div class="hour-cell" title="${esc(h.condition || "")}">
        <div class="hc-time">${esc(h.time || "")}</div>
        <div class="hc-icon">${esc(h.icon || "")}</div>
        <div class="hc-temp">${roundTemp(h.temp)}°</div>
        <div class="hc-rain">${h.rain_prob > 0 ? "💧" + h.rain_prob + "%" : ""}</div>
      </div>`).join("") || '<div class="wfact"><div class="wf-value">逐小时数据暂缺</div></div>';

    const days = Array.isArray(w.daily) ? w.daily.slice(0, 7) : [];
    $("forecastRow").innerHTML = days.map((d, idx) => `
      <div class="fc-day ${idx === 0 ? "today" : ""}" title="${esc(d.condition || "")}${d.rain_prob != null ? " · 降水概率 " + d.rain_prob + "%" : ""}">
        <div class="fc-label">${esc(d.label || WEEKDAY_SHORT[idx % 7])}</div>
        <div class="fc-icon">${esc(d.icon || "")}</div>
        <div class="fc-temp"><b>${roundTemp(d.max)}°</b> / ${roundTemp(d.min)}°</div>
      </div>`).join("") || '<div class="wfact"><div class="wf-value">一周预报暂缺</div></div>';
  }

  function renderStats(data) {
    const meta = data.meta || {};
    const b = data.briefing || {};
    const m = data.markets || {};
    const catCount = Object.values(data.categories || {}).filter((c) => c && c.items && c.items.length).length;
    const tickerCount = (m.quotes || []).length + (m.assets || []).length + (m.fx || []).length;
    const cells = [
      { v: meta.articles != null ? meta.articles : data.all_count || "—", s: "条", label: "收录文章", en: "ARTICLES", color: "var(--cyan)" },
      { v: meta.hot_items != null ? meta.hot_items : "—", s: "条", label: "热点条目", en: "TRENDING", color: "var(--amber)" },
      { v: meta.source_ok != null ? meta.source_ok : "—", s: `/${meta.source_total != null ? meta.source_total : "—"}`, label: "在线信源", en: "SOURCES", color: "var(--lime)" },
      { v: catCount, s: "个", label: "覆盖频道", en: "CHANNELS", color: "var(--violet)" },
      { v: tickerCount, s: "项", label: "行情指标", en: "TICKERS", color: "var(--pink)" },
      { v: b.calls != null ? b.calls : 0, s: "次", label: "Ollama 调用", en: "AI CALLS", color: "var(--cyan)" },
    ];
    $("statStrip").innerHTML = cells.map((c) => `
      <div class="stat-cell" style="--sc:${c.color}">
        <div class="stat-value">${esc(c.v)}<small>${esc(c.s)}</small></div>
        <div class="stat-label">${esc(c.label)}<span class="en">${esc(c.en)}</span></div>
      </div>`).join("");
  }

  function renderTicker(data) {
    const parts = [];
    const w = data.weather || {};
    if (w.current) {
      parts.push(`<span class="ticker-item"><span class="t-name">天津 ${esc(w.current.condition || "")}</span><span class="t-val">${roundTemp(w.current.temp)}°</span><span class="t-amber">体感 ${roundTemp(w.current.feels_like)}°</span></span>`);
    }
    const quotes = (data.markets && data.markets.quotes) || [];
    quotes.forEach((q) => {
      const cls = pctClass(q.pct) === "up" ? "t-up" : pctClass(q.pct) === "down" ? "t-down" : "";
      parts.push(`<span class="ticker-item"><span class="t-name">${esc(q.name || q.symbol)}</span><span class="t-val">${fmtNum(q.value)}</span><span class="${cls}">${pctArrow(q.pct)} ${signedPct(q.pct)}</span></span>`);
    });
    ((data.markets && data.markets.assets) || []).forEach((a) => {
      parts.push(`<span class="ticker-item"><span class="t-name">${esc(a.name)}</span><span class="t-amber">$${fmtNum(a.value)}</span></span>`);
    });
    ((data.markets && data.markets.fx) || []).slice(0, 2).forEach((f) => {
      parts.push(`<span class="ticker-item"><span class="t-name">${esc(f.pair || f.label)}</span><span class="t-val">${esc(Number(f.value).toFixed(4))}</span></span>`);
    });
    const hot = (data.hotlists || []).find((h) => h.items && h.items.length);
    if (hot) {
      const h0 = hot.items[0];
      const hComment = h0.ai_comment ? `<span class="t-amber">${esc(h0.ai_comment)}</span>` : "";
      parts.push(`<span class="ticker-item"><span class="t-cyan">热搜 #1</span>${hComment}<span class="t-name">${esc(h0.title)}</span></span>`);
    }
    const track = $("tickerTrack");
    if (!track) return;
    if (!parts.length) { track.innerHTML = '<span class="ticker-item">正在接入实时数据…</span>'; return; }
    track.innerHTML = parts.concat(parts).join("");
  }

  function renderHotTabs(data) {
    const lists = data.hotlists || [];
    if (!lists.length) { $("hotTabs").innerHTML = ""; return; }
    if (!lists.some((h) => h.id === state.activeHot)) state.activeHot = lists[0].id;
    $("hotTabs").innerHTML = lists.map((h) => `
      <button type="button" class="hot-tab ${h.id === state.activeHot ? "active" : ""}" data-hot="${esc(h.id)}" role="tab" aria-selected="${h.id === state.activeHot ? "true" : "false"}" title="${esc(h.name)}">
        <span class="tab-icon" aria-hidden="true">${esc(h.icon || "🔥")}</span><span>${esc(h.name || h.id)}</span>
      </button>`).join("");
  }

  function renderHotList() {
    const data = state.data;
    if (!data) return;
    const lists = data.hotlists || [];
    const list = lists.find((h) => h.id === state.activeHot) || lists[0];
    const host = $("hotList");
    const foot = $("hotFoot");
    if (!list) { host.innerHTML = '<div class="hot-empty">热榜数据暂时缺席。</div>'; foot.textContent = ""; return; }
    const items = (list.items || []).slice(0, 10);
    if (!items.length) {
      host.innerHTML = `<div class="hot-empty">「${esc(list.name)}」这一轮没有拿到数据${list.error ? "：" + esc(list.error) : "，稍后刷新试试"}。</div>`;
    } else {
      host.innerHTML = items.map((it, idx) => {
        const tag = "a";
        const attrs = `href="${esc(hotHref(list.id, it, idx))}"`;
        const comment = it.ai_comment ? `<div class="hot-summary hot-comment">⚡ ${esc(it.ai_comment)}！</div>` : "";
        const summary = it.summary ? `<div class="hot-summary">${esc(it.summary)}</div>` : "";
        const extra = it.extra ? `<span class="hot-extra">${esc(it.extra)}</span>` : "";
        return `<${tag} class="hot-item" ${attrs}>
          <span class="hot-rank">${String(it.rank != null ? it.rank : "").padStart(2, "0")}</span>
          <div class="hot-body"><span class="hot-title">${esc(it.title || "")}${extra}</span>${comment}${summary}</div>
          <span class="hot-heat">${esc(it.heat || "")}</span>
        </${tag}>`;
      }).join("");
    }
    foot.innerHTML = `<span>${esc(list.name)} · 展示 ${items.length} / ${(list.items || []).length} 条</span><span>点开就在站内读 · 原文链接留在文末</span>`;
  }

  function quoteTile(q) {
    const pc = pctClass(q.pct);
    const width = Math.max(10, Math.min(100, Math.abs(Number(q.pct) || 0) * 16));
    return `<div class="quote-tile" title="${esc(q.name)} · 截至 ${esc(q.as_of || "—")}">
      <div class="q-name">${esc(q.name)}</div>
      <div class="q-value">${fmtNum(q.value)}</div>
      <div class="q-meta"><span class="q-pct ${pc}">${pctArrow(q.pct)} ${signedPct(q.pct)}</span><span class="q-asof">${esc(q.as_of || "")}</span></div>
      <div class="q-bar ${pc}"><i style="width:${width}%"></i></div>
    </div>`;
  }

  function renderMarkets(data) {
    const m = data.markets || {};
    $("marketNote").textContent = m.note || "最新交易快照";
    const quotes = m.quotes || [];
    const cn = quotes.filter((q) => q.group === "CN");
    const intl = quotes.filter((q) => q.group !== "CN");
    let html = "";
    if (cn.length) {
      html += `<div class="market-group"><div class="mg-head"><b>A 股</b><span>CN</span><span class="mg-line"></span><span>最近收盘</span></div><div class="quote-grid">${cn.map(quoteTile).join("")}</div></div>`;
    }
    if (intl.length) {
      html += `<div class="market-group"><div class="mg-head"><b>港股 / 美股</b><span>HK · US</span><span class="mg-line"></span><span>最近收盘</span></div><div class="quote-grid">${intl.map(quoteTile).join("")}</div></div>`;
    }
    if (!html) html = '<div class="hot-empty">行情接口暂时休息中，稍后刷新。</div>';
    $("marketGroups").innerHTML = html;

    const assets = m.assets || [];
    $("assetRow").innerHTML = assets.map((a) => `
      <div class="asset-tile" title="${esc(a.name)} · ${esc(a.as_of || "")}">
        <div class="asset-name">${esc(a.name)}</div>
        <div class="asset-val">$${fmtNum(a.value)}</div>
        <div class="asset-unit">${esc(a.unit || "")}</div>
      </div>`).join("") || '<div class="asset-tile"><div class="asset-name">商品数据暂缺</div></div>';

    const fx = m.fx || [];
    $("fxGrid").innerHTML = fx.map((f) => `
      <div class="fx-item" title="${esc(f.label || f.pair)} · ${esc(f.note || "")}">
        <div class="fx-pair">${esc(f.pair || "")}</div>
        <div class="fx-val">${esc(Number(f.value).toFixed(4))}</div>
        <div class="fx-note">${esc(f.label || "")}</div>
      </div>`).join("") || '<div class="fx-item"><div class="fx-pair">FX</div><div class="fx-val">暂缺</div></div>';
  }

  function categoryMetaLine(it) {
    const bits = [];
    if (it.source) bits.push(`<span class="cm-source">${esc(it.source)}</span>`);
    if (it.time_label) bits.push(`<span>${esc(it.time_label)}</span>`);
    if (it.kind === "movie" && it.rating) bits.push(`<span class="cm-kind">豆瓣 ${esc(it.rating)}</span>`);
    else if (it.kind === "video") bits.push(`<span class="cm-kind">${esc(it.heat || "B站热门")}</span>`);
    else if (it.extra) bits.push(`<span>${esc(it.extra)}</span>`);
    return bits.join('<span class="cm-dot"></span>');
  }

  function renderCategories(data) {
    const cats = data.categories || {};
    const keys = Object.keys(cats);
    const total = keys.reduce((n, k) => n + ((cats[k] && cats[k].items) || []).length, 0);
    $("categoryMetaNote").textContent = `${keys.length} 个频道 · ${total} 条情报 · 持续更新`;
    const grid = $("categoryGrid");
    grid.innerHTML = keys.map((key, ci) => {
      const c = cats[key] || {};
      const items = c.items || [];
      const expanded = state.expandedCats.has(key);
      const visible = expanded ? items : items.slice(0, 5);
      const noteTag = "夸张润色";
      const accent = c.color || "#42e8ff";
      let body = "";
      if (!items.length) {
        body = '<div class="cat-empty">这一频道暂时没有新鲜内容，稍后再来看看。</div>';
      } else {
        const lead = visible[0];
        const leadInner = `
          <span class="cat-lead-title">${esc(lead.title || "")}</span>
          ${lead.summary ? `<p class="cat-lead-summary">${esc(lead.summary)}</p>` : ""}
          <div class="cat-meta">${categoryMetaLine(lead)}</div>`;
        body += articleLink(lead, "cat-lead", leadInner);
        body += '<div class="cat-items">' + visible.slice(1).map((it, i) => {
          const inner = `
            <span class="ci-index">${String(i + 2).padStart(2, "0")}</span>
            <div class="ci-body">
              <span class="ci-title">${esc(it.title || "")}</span>
              ${it.summary ? `<p class="ci-summary">${esc(it.summary)}</p>` : ""}
              <div class="cat-meta">${categoryMetaLine(it)}</div>
            </div>`;
          return articleLink(it, "cat-item", inner);
        }).join("") + "</div>";
        if (items.length > 5) {
          body += `<button type="button" class="cat-more ${expanded ? "open" : ""}" data-cat="${esc(key)}" aria-expanded="${expanded ? "true" : "false"}">
            <span>${expanded ? "收起栏目" : `展开全部 ${items.length} 条`}</span>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
          </button>`;
        }
      }
      return `<article class="panel cat-card reveal" style="--accent:${esc(accent)};animation-delay:${Math.min(ci * 35, 280)}ms">
        <div class="cat-head">
          <span class="cat-icon" aria-hidden="true">${esc(c.icon || "📰")}</span>
          <div class="cat-titles"><h3 class="cat-title">${esc(c.title || key)}</h3><div class="cat-en">${esc(c.en || key.toUpperCase())}</div></div>
          <span class="cat-count">${items.length} 条</span>
        </div>
        <div class="cat-note"><span class="note-tag">${esc(noteTag)}</span>${esc(c.note || "今日栏目速览已更新。")}</div>
        <div class="cat-body">${body}</div>
      </article>`;
    }).join("");
  }

  function flattenIntel(data) {
    const cats = data.categories || {};
    const out = [];
    Object.keys(cats).forEach((key) => {
      const c = cats[key] || {};
      (c.items || []).forEach((it) => {
        out.push(Object.assign({}, it, { _cat: key, _catTitle: c.title || key, _color: c.color || "#42e8ff" }));
      });
    });
    return out;
  }

  function renderIntelFilters() {
    const data = state.data;
    if (!data) return;
    const cats = data.categories || {};
    const counts = {};
    state.allItems.forEach((it) => { counts[it._cat] = (counts[it._cat] || 0) + 1; });
    const chips = [`<button type="button" class="filter-chip ${state.intelFilter === "all" ? "active" : ""}" data-filter="all">全部 ${state.allItems.length}</button>`];
    Object.keys(cats).forEach((key) => {
      const c = cats[key] || {};
      if (!counts[key]) return;
      chips.push(`<button type="button" class="filter-chip ${state.intelFilter === key ? "active" : ""}" data-filter="${esc(key)}">${esc(c.title || key)} ${counts[key]}</button>`);
    });
    $("intelFilters").innerHTML = chips.join("");
  }

  function filteredIntel() {
    const q = state.intelQuery.trim().toLowerCase();
    return state.allItems.filter((it) => {
      if (state.intelFilter !== "all" && it._cat !== state.intelFilter) return false;
      if (!q) return true;
      const hay = `${it.title || ""} ${it.summary || ""} ${it.source || ""} ${it._catTitle || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderIntelList() {
    const data = state.data;
    if (!data) return;
    const list = filteredIntel();
    const shown = list.slice(0, state.intelLimit);
    const countText = list.length
      ? `显示 ${shown.length} / ${list.length} 条 · 总库 ${state.allItems.length} 条`
      : `总库 ${state.allItems.length} 条`;
    $("intelCount").textContent = countText;
    const host = $("intelList");
    if (!shown.length) {
      host.innerHTML = `<div class="intel-empty">没有匹配「${esc(state.intelQuery || "当前筛选")}」的情报，换个关键词试试。</div>`;
    } else {
      host.innerHTML = shown.map((it) => {
        const href = articleHref(it);
        const tag = href ? "a" : "div";
        const attrs = href ? `href="${esc(href)}"` : "";
        const summary = it.summary ? `<div class="intel-summary">${esc(it.summary)}</div>` : "";
        return `<${tag} class="intel-row" ${attrs}>
          <span class="intel-cat" style="--ic:${esc(it._color)};color:${esc(it._color)};border-color:${esc(it._color)}33;background:${esc(it._color)}12">${esc(it._catTitle)}</span>
          <div class="intel-main">
            <span class="intel-title">${esc(it.title || "")}</span>
            ${summary}
            <div class="intel-meta">${esc(it.source || "")}${it.time_label ? " · " + esc(it.time_label) : ""}</div>
          </div>
          <span class="intel-time">${esc(it.time_label || "")}</span>
        </${tag}>`;
      }).join("");
    }
    const more = $("intelMore");
    if (more) {
      more.hidden = list.length <= state.intelLimit;
      more.textContent = `加载更多情报（还有 ${Math.max(0, list.length - shown.length)} 条）`;
    }
    const clear = $("clearSearch");
    if (clear) clear.hidden = !state.intelQuery;
  }

  function renderQuote(data) {
    const q = data.quote || {};
    if (!q.content) {
      $("quotePanel").hidden = true;
      return;
    }
    $("quotePanel").hidden = false;
    $("quoteContent").textContent = q.content;
    const origin = q.origin ? `《${q.origin}》` : "";
    $("quoteAuthor").textContent = `${q.author || "佚名"}${origin ? " " + origin : ""}`;
  }

  function renderHistory(data) {
    const list = data.on_this_day || [];
    $("historyDate").textContent = data.date_short || "";
    const host = $("historyList");
    if (!list.length) {
      host.innerHTML = '<div class="cat-empty">今天的历史卡片暂时没有拿到数据。</div>';
      return;
    }
    host.innerHTML = list.slice(0, 6).map((ev) => {
      const u = safeUrl(ev.link);
      const title = u ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(ev.title || "")}</a>` : esc(ev.title || "");
      return `<div class="tl-item"><div class="tl-year">${esc(ev.year || "—")}</div><div class="tl-title">${title}</div></div>`;
    }).join("");
  }

  function renderSources(data) {
    const sources = data.sources || [];
    const ok = sources.filter((s) => s.status === "ok").length;
    const empty = sources.filter((s) => s.status === "empty").length;
    const err = sources.filter((s) => s.status === "error").length;
    const b = data.briefing || {};
    $("pipelineRatio").textContent = `${ok + empty}/${sources.length} 在线`;
    $("pipelineSummary").innerHTML = `
      <span class="pipe-pill"><b>${ok}</b> 正常</span>
      <span class="pipe-pill ${empty ? "warn" : ""}"><b>${empty}</b> 空数据</span>
      <span class="pipe-pill ${err ? "warn" : ""}"><b>${err}</b> 失败</span>
      <span class="pipe-pill"><b>${b.ollama_ok ? "在线" : "回退"}</b> Ollama</span>`;
    $("sourceGrid").innerHTML = sources.map((s) => {
      const cls = s.status === "error" ? "error" : s.status === "empty" ? "empty" : "";
      const title = `${s.name || s.id} · ${s.status || ""} · ${s.count || 0} 条 · ${s.ms || 0}ms${s.error ? " · " + s.error : ""}`;
      return `<div class="source-row" title="${esc(title)}"><span class="src-dot ${cls}"></span><span class="src-name">${esc(s.name || s.id)}</span><span class="src-count">${s.count != null ? s.count : "—"}</span></div>`;
    }).join("");
    const meta = data.meta || {};
    $("pipelineFoot").innerHTML = `最近刷新 ${esc(isoDateTimeShort(data.generated_at))} · 用时 ${esc(meta.elapsed_sec != null ? meta.elapsed_sec : "—")}s<br>自动计划 06:30 / 12:30 / 18:30 · 本地 Ollama ${esc(b.model || "qwen3:0.6b")}`;
  }

  function renderFooter(data) {
    const wp = data.wallpaper || {};
    const credit = wp.title || wp.copyright ? `Bing 壁纸 · ${wp.title || ""}${wp.copyright ? " · " + wp.copyright : ""}` : "Bing 每日壁纸";
    const el = $("wallpaperCredit");
    el.textContent = credit;
    el.title = credit;
    $("footerModel").textContent = (data.briefing && data.briefing.model) || "qwen3:0.6b";
  }

  // ---------------------------------------------------------------------
  // Data loading, refresh & polling
  // ---------------------------------------------------------------------
  function showLoading(subtitle) {
    const dash = $("dashboard");
    const loading = $("loadingScreen");
    if (dash) dash.hidden = true;
    if (loading) loading.hidden = false;
    if (subtitle && $("loadingSub")) $("loadingSub").textContent = subtitle;
  }

  async function loadDashboard(silent) {
    try {
      const data = await fetchJSON("/api/dashboard");
      renderAll(data);
      return true;
    } catch (err) {
      if (err.status === 503) {
        if (!silent) showLoading("首份今日快照正在生成，约 1–2 分钟…");
        $("loadingSub").textContent = "首份今日快照正在生成，约 1–2 分钟；也可以点右上角刷新按钮查看进度。";
        return false;
      }
      if (!silent) {
        if (!state.data) showLoading("数据加载失败，请点击右上角刷新重试。");
        showToast(err.message || "加载面板失败", true);
      }
      return false;
    }
  }

  function setRefreshUI(active, status) {
    state.refreshActive = Boolean(active);
    const btn = $("refreshBtn");
    const dock = $("refreshDock");
    if (btn) {
      btn.disabled = state.refreshActive;
      btn.classList.toggle("loading", state.refreshActive);
    }
    if (dock) dock.hidden = !state.refreshActive;
    if (state.refreshActive) {
      const pct = status && status.progress != null ? status.progress : 0;
      const stage = (status && (status.stage || status.message)) || "准备中…";
      if ($("dockPercent")) $("dockPercent").textContent = `${pct}%`;
      if ($("dockBar")) $("dockBar").style.width = `${Math.max(2, pct)}%`;
      if ($("dockStage")) $("dockStage").textContent = stage;
      const chip = $("pipelineChip");
      if (chip) {
        chip.classList.remove("warn", "err");
        chip.classList.add("busy");
        if ($("pipelineChipText")) $("pipelineChipText").textContent = `刷新中 ${pct}%`;
      }
    }
    if (!state.refreshActive) updateFreshnessChip();
  }

  async function startRefresh(auto) {
    if (state.refreshActive) return;
    try {
      const resp = await fetchJSON("/api/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      state.refreshStartedAt = Date.now();
      state.pollFailures = 0;
      setRefreshUI(true, { progress: 2, stage: "刷新任务已启动…" });
      if (!auto) showToast("数据雷达已启动，正在扫全网…");
      schedulePoll(900);
    } catch (err) {
      if (err.status === 409) {
        state.refreshStartedAt = Date.now() - 3500;
        setRefreshUI(true, err.payload || { progress: 2, stage: "已有刷新任务正在运行…" });
        schedulePoll(800);
      } else {
        showToast(err.message || "启动刷新失败", true);
      }
    }
  }

  function schedulePoll(delay) {
    clearTimeout(state.pollTimer);
    state.pollTimer = setTimeout(pollRefresh, delay || 1500);
  }

  async function pollRefresh() {
    let s = null;
    try {
      s = await fetchJSON("/api/status");
      state.pollFailures = 0;
      state.status = s;
    } catch (err) {
      state.pollFailures += 1;
      if (state.pollFailures <= 6) {
        schedulePoll(1800);
        return;
      }
      setRefreshUI(false);
      showToast("刷新状态查询失败，请稍后再试", true);
      return;
    }
    const running = Boolean(s.running || s.state === "running");
    const elapsed = Date.now() - state.refreshStartedAt;
    if (running || elapsed < 2800) {
      setRefreshUI(true, s);
      schedulePoll(1500);
      return;
    }

    // Finished (or never started). Pull the latest snapshot.
    const prevGen = state.data && state.data.generated_at;
    setRefreshUI(true, { progress: 100, stage: "刷新完成，正在载入面板…" });
    await loadDashboard(true);
    setRefreshUI(false);
    updateFreshnessChip();
    if (s.state === "error") {
      showToast(s.message || "刷新失败，已保留上一份快照", true);
    } else if (state.data && state.data.generated_at !== prevGen) {
      showToast("今日情报已刷新，面板已更新");
    } else {
      showToast("刷新完成");
    }
  }

  function beginPassiveRefresh(s) {
    if (state.refreshActive) return;
    state.refreshStartedAt = Date.now() - 3200;
    state.pollFailures = 0;
    setRefreshUI(true, s);
    schedulePoll(1000);
  }

  async function periodicCheck() {
    if (document.hidden || state.refreshActive) return;
    let s = null;
    try { s = await fetchJSON("/api/status"); } catch (e) { return; }
    state.status = s;
    const running = Boolean(s.running || s.state === "running");
    if (running) {
      beginPassiveRefresh(s);
      return;
    }
    if (state.data && s.snapshot_generated_at && s.snapshot_generated_at !== state.data.generated_at) {
      await loadDashboard(true);
      updateFreshnessChip();
      return;
    }
    if (state.data && state.data.date !== shanghaiNow().dateStr) {
      startRefresh(true);
      return;
    }
    if (!state.data) await loadDashboard(true);
    updateFreshnessChip();
  }

  async function retryInitial() {
    // If the first snapshot is still being built, poll until it appears.
    let tries = 0;
    const timer = setInterval(async () => {
      tries += 1;
      if (state.data || tries > 90) { clearInterval(timer); return; }
      let s = null;
      try { s = await fetchJSON("/api/status"); } catch (e) { s = null; }
      if (s) {
        state.status = s;
        if (s.running) {
          if ($("loadingSub")) $("loadingSub").textContent = `${s.stage || "正在采集"} ${s.progress != null ? s.progress + "%" : ""}`;
          if (!state.refreshActive) beginPassiveRefresh(s);
        } else if (!s.running && tries > 2) {
          await loadDashboard(true);
        }
      }
    }, 2500);
  }

  // ---------------------------------------------------------------------
  // Events
  // ---------------------------------------------------------------------
  function bindEvents() {
    $("refreshBtn").addEventListener("click", () => startRefresh(false));

    $("hotTabs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-hot]");
      if (!btn) return;
      state.activeHot = btn.dataset.hot;
      renderHotTabs(state.data);
      renderHotList();
    });

    $("categoryGrid").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-cat]");
      if (!btn) return;
      const key = btn.dataset.cat;
      if (state.expandedCats.has(key)) state.expandedCats.delete(key);
      else state.expandedCats.add(key);
      renderCategories(state.data);
    });

    $("intelFilters").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-filter]");
      if (!btn) return;
      state.intelFilter = btn.dataset.filter;
      state.intelLimit = 18;
      renderIntelFilters();
      renderIntelList();
    });

    const search = $("intelSearch");
    search.addEventListener("input", () => {
      state.intelQuery = search.value || "";
      state.intelLimit = 18;
      renderIntelList();
    });
    $("clearSearch").addEventListener("click", () => {
      search.value = "";
      state.intelQuery = "";
      state.intelLimit = 18;
      renderIntelList();
      search.focus();
    });
    $("intelMore").addEventListener("click", () => {
      state.intelLimit += 24;
      renderIntelList();
    });

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) { tickClock(); periodicCheck(); }
    });
  }

  async function init() {
    tickClock();
    setInterval(tickClock, 1000);
    bindEvents();

    let status = null;
    try {
      status = await fetchJSON("/api/status");
      state.status = status;
    } catch (e) { status = null; }

    if (status && (status.running || status.state === "running")) {
      beginPassiveRefresh(status);
    }

    const loaded = await loadDashboard(false);
    if (!loaded) retryInitial();

    if (!state.refreshActive) {
      if (!state.data) {
        if (status && !status.running) setTimeout(() => startRefresh(true), 1200);
      } else if (state.data.date !== shanghaiNow().dateStr) {
        startRefresh(true);
      }
      updateFreshnessChip();
    } else if (status) {
      setRefreshUI(true, status);
    }

    setInterval(periodicCheck, 30000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();