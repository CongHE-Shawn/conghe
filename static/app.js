/* 琮盉 CONGHE — front-end interactions (X layout + legacy pages) */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const csrfMeta = $('meta[name="csrf-token"]');
  const CSRF = csrfMeta ? csrfMeta.getAttribute("content") || "" : "";

  function toast(msg) {
    const el = $("#toast");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2400);
  }
  window.congheToast = toast;

  function postJSON(url, extra) {
    const fd = new FormData();
    fd.append("_csrf", CSRF);
    if (extra) Object.keys(extra).forEach((k) => fd.append(k, extra[k]));
    return fetch(url, {
      method: "POST", body: fd, credentials: "same-origin",
      headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" },
    }).then((r) => r.json().then((d) => ({ ok: r.ok, data: d })));
  }

  /* ---------------------------------------------------------- confirm dialogs */
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (form && form.matches && form.matches("form[data-confirm]")) {
      if (!window.confirm(form.getAttribute("data-confirm") || "确定执行这个操作吗？")) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    }
  }, true);

  /* ---------------------------------------------------------- copy / share */
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise((resolve, reject) => {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); resolve(); } catch (err) { reject(err); }
      document.body.removeChild(ta);
    });
  }

  document.addEventListener("click", (e) => {
    const copyBtn = e.target.closest("[data-copy-link]");
    if (copyBtn) {
      e.preventDefault();
      copyText(window.location.href).then(() => toast("链接已复制")).catch(() => toast("复制失败，请手动复制地址栏链接"));
      return;
    }
    const copyUrlBtn = e.target.closest("[data-copy-url]");
    if (copyUrlBtn) {
      e.preventDefault();
      const raw = copyUrlBtn.getAttribute("data-copy-url") || "";
      const full = raw ? new URL(raw, window.location.origin).href : window.location.href;
      copyText(full).then(() => toast("帖子链接已复制")).catch(() => toast("复制失败，请手动复制地址栏链接"));
      return;
    }
    const shareBtn = e.target.closest("[data-native-share]");
    if (shareBtn) {
      e.preventDefault();
      const data = { title: document.title, url: window.location.href };
      if (navigator.share) {
        navigator.share(data).catch(() => {});
      } else {
        copyText(window.location.href).then(() => toast("当前环境不支持系统分享，已复制链接")).catch(() => toast("分享失败，请手动复制链接"));
      }
    }
  });

  /* ---------------------------------------------------------- like button */
  document.addEventListener("submit", (e) => {
    const form = e.target.closest && e.target.closest("form[data-like-form]");
    if (!form) return;
    if (!CSRF) return;
    e.preventDefault();
    const url = form.getAttribute("data-like-url") || form.action;
    const scope = form.closest(".x-post") || form.closest("article") || document;
    postJSON(url).then(({ ok, data }) => {
      if (!ok || !data.ok) {
        toast((data && (data.message || data.error)) || "操作失败，请稍后再试");
        return;
      }
      $$("[data-like-count]", scope).forEach((el) => { el.textContent = data.count; });
      const btn = $("[data-like-btn]", form);
      if (btn) {
        btn.classList.toggle("liked", !!data.liked);
        if (!btn.querySelector("svg")) {
          btn.innerHTML = (data.liked ? "♥ 已赞" : "♡ 点赞") + ' <b data-like-count>' + data.count + "</b>";
        } else {
          btn.setAttribute("aria-pressed", data.liked ? "true" : "false");
          btn.title = data.liked ? "取消赞" : "赞";
        }
      }
      toast(data.liked ? "已赞" : "已取消赞");
    }).catch(() => toast("网络开小差了，点赞未生效"));
  });

  /* ---------------------------------------------------------- repost / bookmark */
  document.addEventListener("click", (e) => {
    const repostBtn = e.target.closest("[data-repost-url]");
    if (repostBtn) {
      if (repostBtn.getAttribute("data-login-link") === "1") return;
      e.preventDefault();
      if (!CSRF) return;
      const scope = repostBtn.closest(".x-post") || document;
      postJSON(repostBtn.getAttribute("data-repost-url")).then(({ ok, data }) => {
        if (!ok || !data.ok) { toast((data && (data.message || data.error)) || "转发失败"); return; }
        repostBtn.classList.toggle("active", !!data.reposted);
        repostBtn.setAttribute("data-reposted", data.reposted ? "1" : "0");
        $$("[data-repost-count]", scope).forEach((el) => { el.textContent = data.count; });
        toast(data.reposted ? "已转发给关注者" : "已取消转发");
      }).catch(() => toast("网络开小差了，转发未生效"));
      return;
    }
    const bookmarkBtn = e.target.closest("[data-bookmark-url]");
    if (bookmarkBtn) {
      if (bookmarkBtn.getAttribute("data-login-link") === "1") return;
      e.preventDefault();
      if (!CSRF) return;
      postJSON(bookmarkBtn.getAttribute("data-bookmark-url")).then(({ ok, data }) => {
        if (!ok || !data.ok) { toast((data && (data.message || data.error)) || "收藏失败"); return; }
        bookmarkBtn.classList.toggle("active", !!data.bookmarked);
        bookmarkBtn.setAttribute("data-bookmarked", data.bookmarked ? "1" : "0");
        toast(data.bookmarked ? "已加入书签" : "已取消书签");
      }).catch(() => toast("网络开小差了，收藏未生效"));
    }
  });

  /* ---------------------------------------------------------- follow button */
  document.addEventListener("submit", (e) => {
    const form = e.target.closest && e.target.closest("form[data-follow-form]");
    if (!form) return;
    if (!CSRF) return;
    e.preventDefault();
    fetch(form.action, {
      method: "POST", body: new FormData(form), credentials: "same-origin",
      headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" },
    }).then((r) => r.json().then((d) => ({ ok: r.ok, data: d }))).then(({ ok, data }) => {
      if (!ok || !data.ok) { toast((data && data.error) || "操作失败"); return; }
      const btn = $("[data-follow-btn]", form);
      if (btn) {
        if (btn.classList.contains("x-follow-mini")) {
          btn.textContent = data.following ? "已关注" : "关注";
          btn.classList.toggle("following", !!data.following);
        } else {
          btn.textContent = data.following ? "已关注" : "关注";
          btn.classList.toggle("ghost", !!data.following);
          btn.classList.toggle("primary", !data.following);
        }
      }
      if (typeof data.followers === "number") $$("[data-followers-count]").forEach((el) => { el.textContent = data.followers; });
      toast(data.message || (data.following ? "已关注" : "已取消关注"));
    }).catch(() => toast("关注失败，请稍后再试"));
  });

  /* ---------------------------------------------------------- back to top */
  const backTop = $("#backTop");
  if (backTop) {
    const onScroll = () => backTop.classList.toggle("show", window.scrollY > 520);
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    backTop.addEventListener("click", () => window.scrollTo({ top: 0, behavior: "smooth" }));
  }

  /* ---------------------------------------------------------- comments reply */
  const commentForm = $("#commentForm");
  if (commentForm) {
    const parentInput = $("#commentParent");
    const replyHint = $("#replyHint");
    const replyName = $("#replyName");
    const ta = $("#commentContent");
    $$("[data-reply-to]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (parentInput) parentInput.value = btn.getAttribute("data-reply-to") || "";
        if (replyName) replyName.textContent = btn.getAttribute("data-reply-name") || "这位同学";
        if (replyHint) replyHint.classList.remove("hidden");
        if (ta) { ta.focus(); ta.scrollIntoView({ behavior: "smooth", block: "center" }); }
      });
    });
    const cancel = $("#cancelReply");
    if (cancel) cancel.addEventListener("click", () => {
      if (parentInput) parentInput.value = "";
      if (replyHint) replyHint.classList.add("hidden");
    });
  }

  /* ---------------------------------------------------------- char counters + file names (compose / write) */
  function refreshCounter(el) {
    const max = parseInt(el.getAttribute("data-max") || el.getAttribute("maxlength") || "0", 10);
    const form = el.closest("form");
    if (!form || !max) return;
    let ctr = el.getAttribute("data-char-target") ? document.getElementById(el.getAttribute("data-char-target")) : null;
    if (!ctr) ctr = $(".x-char", form);
    if (!ctr) return;
    const n = el.value.length;
    ctr.textContent = n + " / " + max;
    ctr.classList.toggle("near", n > max * 0.9);
    ctr.classList.toggle("full", n >= max);
  }
  $$("textarea[maxlength], input[maxlength]").forEach((el) => {
    refreshCounter(el);
    el.addEventListener("input", () => refreshCounter(el));
  });
  $$("input[type=file][data-filename]").forEach((input) => {
    input.addEventListener("change", () => {
      const target = document.getElementById(input.getAttribute("data-filename"));
      const box = input.closest(".x-file");
      if (!target) return;
      const files = Array.from(input.files || []);
      if (!files.length) { target.textContent = input.getAttribute("data-empty") || "未选择文件"; if (box) box.classList.remove("has-file"); return; }
      target.textContent = files.length === 1 ? files[0].name : ("已选择 " + files.length + " 个文件");
      if (box) box.classList.add("has-file");
    });
  });

  /* ---------------------------------------------------------- live markdown preview */
  const contentInput = $("#contentInput");
  const previewPane = $("#previewPane");
  if (contentInput && previewPane && $("#writeForm")) {
    let timer = null;
    let lastValue = contentInput.value;
    const placeholder = '<p class="muted preview-placeholder">在左侧输入 Markdown 正文，这里会实时显示排版后的效果。</p>';
    const update = () => {
      const value = contentInput.value;
      if (value === lastValue) return;
      lastValue = value;
      if (!value.trim()) { previewPane.innerHTML = placeholder; return; }
      fetch("/api/preview", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRF-Token": CSRF },
        body: JSON.stringify({ content: value, _csrf: CSRF }),
      }).then((r) => r.json()).then((d) => {
        if (d && d.ok) previewPane.innerHTML = d.html || placeholder;
      }).catch(() => {});
    };
    contentInput.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(update, 420);
    });
  }

  /* ---------------------------------------------------------- file drop labels (legacy) */
  $$(".file-drop input[type=file]").forEach((input) => {
    input.addEventListener("change", () => {
      const span = $("span", input.closest(".file-drop"));
      if (!span) return;
      const files = Array.from(input.files || []);
      if (!files.length) return;
      if (files.length === 1) span.textContent = "已选择：" + files[0].name;
      else span.textContent = "已选择 " + files.length + " 个文件";
    });
  });

  /* ---------------------------------------------------------- chat window */
  const chatWindow = $("#chatWindow");
  if (chatWindow) chatWindow.scrollTop = chatWindow.scrollHeight;
  const chatInput = $("#chatInput");
  if (chatInput) {
    chatInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (chatInput.value.trim() && chatInput.form) {
          if (chatInput.form.requestSubmit) chatInput.form.requestSubmit();
          else chatInput.form.submit();
        }
      }
    });
  }

  /* ---------------------------------------------------------- double submit guard */
  $$("form").forEach((form) => {
    form.addEventListener("submit", (e) => {
      if (e.defaultPrevented) return;
      const submitter = e.submitter || null;
      if (submitter && submitter.name === "action") return;
      setTimeout(() => {
        const btns = $$("button[type=submit]", form);
        btns.forEach((b) => { if (b === submitter || !submitter) { b.disabled = true; b.dataset.txBusy = "1"; } });
      }, 0);
      setTimeout(() => {
        $$("button[data-tx-busy]", form).forEach((b) => { b.disabled = false; delete b.dataset.txBusy; });
      }, 12000);
    });
  });
})();

/* ---------------------------------------------------------- little flat details */
(function () {
  "use strict";
  /* live clock in the right-rail "此刻" card */
  function tickNow() {
    var clock = document.querySelector("[data-now-clock]");
    var date = document.querySelector("[data-now-date]");
    if (!clock && !date) return;
    var d = new Date();
    var pad = function (n) { return n < 10 ? "0" + n : "" + n; };
    if (clock) clock.textContent = pad(d.getHours()) + ":" + pad(d.getMinutes());
    if (date) date.textContent = (d.getMonth() + 1) + " 月 " + d.getDate() + " 日";
  }
  if (document.querySelector("[data-now-clock]")) {
    tickNow();
    setInterval(tickNow, 1000);
  }

  /* thin reading-progress line on long-form post pages */
  var main = document.getElementById("main");
  if (main && /^\/post\//.test(location.pathname)) {
    var bar = document.createElement("div");
    bar.className = "x-read-progress";
    document.body.appendChild(bar);
    var onScroll = function () {
      var h = document.documentElement;
      var total = h.scrollHeight - h.clientHeight;
      var p = total > 0 ? Math.min(1, Math.max(0, h.scrollTop / total)) : 0;
      bar.style.width = (p * 100).toFixed(1) + "%";
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  /* editor word count */
  var ci = document.getElementById("contentInput");
  var cc = document.getElementById("charCount");
  if (ci && cc) {
    ci.addEventListener("input", function () { cc.textContent = ci.value.length + " 字"; });
  }

  /* keyboard shortcuts: "/" search, "n" new post */
  document.addEventListener("keydown", function (e) {
    if (e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
    var t = e.target;
    var tag = t && t.tagName ? t.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "textarea" || tag === "select" || (t && t.isContentEditable)) return;
    if (e.key === "/") {
      var box = document.querySelector(".xr-search input, .x-search-box input");
      if (box) { e.preventDefault(); box.focus(); box.select && box.select(); }
    } else if (e.key === "n" && document.body.getAttribute("data-authed") === "1") {
      e.preventDefault();
      window.location.href = "/compose";
    }
  });
})();

/* ---------------------------------------------------------- v1.5 realtime / compose extras / chat poll */
(function () {
  "use strict";
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.from((root || document).querySelectorAll(sel)); };
  var authed = document.body && document.body.getAttribute("data-authed") === "1";

  function toast(msg, ms) {
    var el = $("#toast");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.remove("show"); }, ms || 2600);
  }

  function fmtBadge(n) { return n > 99 ? "99+" : String(n); }

  function updateBadges(snap) {
    if (!snap) return;
    var note = parseInt(snap.notifications || 0, 10) || 0;
    var msg = (parseInt(snap.messages || 0, 10) || 0) + (parseInt(snap.requests || 0, 10) || 0);
    $$('[data-nav-badge="notifications"]').forEach(function (el) {
      el.textContent = fmtBadge(note);
      el.hidden = note <= 0;
    });
    $$('[data-nav-badge="messages"]').forEach(function (el) {
      el.textContent = fmtBadge(msg);
      el.hidden = msg <= 0;
    });
  }

  /* ---------- SSE 实时通知角标 ---------- */
  if (authed && window.EventSource) {
    var baseNoteId = null;
    var baseMsgId = null;
    var es = new EventSource("/api/v1/stream");
    es.addEventListener("unread", function (ev) {
      var snap = null;
      try { snap = JSON.parse(ev.data); } catch (err) { return; }
      updateBadges(snap);
      var nid = parseInt(snap.last_notification_id || 0, 10) || 0;
      var mid = parseInt(snap.last_message_id || 0, 10) || 0;
      if (baseNoteId === null) {
        baseNoteId = nid;
        baseMsgId = mid;
        return;
      }
      if (nid > baseNoteId && location.pathname.indexOf("/notifications") !== 0) {
        toast("新通知：" + (snap.last_notification_text || "有人和你互动了"), 5200);
      }
      if (mid > baseMsgId && location.pathname.indexOf("/messages") !== 0) {
        toast("新私信 @" + (snap.last_message_from || "好友") + "：" + (snap.last_message_text || ""), 5200);
      }
      if (nid > baseNoteId) baseNoteId = nid;
      if (mid > baseMsgId) baseMsgId = mid;
    });
    es.addEventListener("reconnect", function () {
      try { es.close(); } catch (err) {}
      setTimeout(function () { location.reload(); }, 800);
    });
  }

  /* ---------- 投票选项编辑器 ---------- */
  var addPoll = $("#addPollOption");
  var pollInputs = $("#pollInputs");
  if (addPoll && pollInputs) {
    addPoll.addEventListener("click", function () {
      var count = pollInputs.querySelectorAll("input").length;
      if (count >= 4) { toast("投票最多 4 个选项"); return; }
      var input = document.createElement("input");
      input.type = "text";
      input.name = "poll_option";
      input.maxLength = 80;
      input.placeholder = "选项 " + (count + 1);
      input.setAttribute("aria-label", "投票选项 " + (count + 1));
      pollInputs.appendChild(input);
      input.focus();
      if (count + 1 >= 4) addPoll.style.display = "none";
    });
  }

  /* ---------- data-char-for 字数统计 ---------- */
  $$("[data-char-for]").forEach(function (ctr) {
    var el = document.getElementById(ctr.getAttribute("data-char-for"));
    if (!el) return;
    var max = parseInt(el.getAttribute("maxlength") || "1000", 10) || 1000;
    var update = function () {
      var n = el.value.length;
      ctr.textContent = n + "/" + max;
      ctr.classList.toggle("near", n > max * 0.9);
      ctr.classList.toggle("full", n >= max);
    };
    el.addEventListener("input", update);
    update();
  });

  /* ---------- 私信页轮询新消息 ---------- */
  var chatWin = $("#chatWindow");
  var chatFormEl = $("#chatForm");
  if (chatWin && chatFormEl && chatWin.getAttribute("data-peer")) {
    var peer = chatWin.getAttribute("data-peer");
    var lastId = 0;
    $$("[data-msg-id]", chatWin).forEach(function (r) {
      var v = parseInt(r.getAttribute("data-msg-id") || "0", 10);
      if (v > lastId) lastId = v;
    });
    var timer = null;
    var esHttp = function (url) {
      return fetch(url, {
        credentials: "same-origin",
        headers: { "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" },
        cache: "no-store",
      }).then(function (r) { return r.json(); });
    };
    var makeRow = function (m) {
      var row = document.createElement("div");
      row.className = "x-chat-row" + (m.mine ? " mine" : "");
      row.setAttribute("data-msg-id", String(m.id));
      var bubble = document.createElement("div");
      bubble.className = "x-chat-bubble" + (m.media_url ? " has-media" : "");
      if (m.media_url) {
        if (m.media_type === "video") {
          var v = document.createElement("video");
          v.className = "x-chat-media"; v.controls = true; v.preload = "metadata"; v.playsInline = true; v.src = m.media_url;
          bubble.appendChild(v);
        } else {
          var a = document.createElement("a");
          a.className = "x-chat-media-link"; a.href = m.media_url; a.target = "_blank"; a.rel = "noopener";
          var img = document.createElement("img");
          img.className = "x-chat-media"; img.src = m.media_url; img.alt = m.media_name || "图片"; img.loading = "lazy";
          a.appendChild(img); bubble.appendChild(a);
        }
      }
      if (m.content && m.content.trim()) {
        var txt = document.createElement("div");
        txt.className = "x-chat-text";
        txt.textContent = m.content;
        txt.style.whiteSpace = "pre-wrap";
        bubble.appendChild(txt);
      }
      var tm = document.createElement("span");
      tm.className = "x-chat-time";
      var d = m.created_at ? new Date(m.created_at) : new Date();
      tm.textContent = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
      bubble.appendChild(tm);
      row.appendChild(bubble);
      return row;
    };
    var pollChat = function () {
      if (document.hidden) return;
      esHttp("/api/v1/messages/" + encodeURIComponent(peer)).then(function (data) {
        if (!data || !data.ok || !Array.isArray(data.messages)) return;
        var added = false;
        data.messages.forEach(function (m) {
          var id = parseInt(m.id || 0, 10);
          if (id > lastId) {
            var empty = $(".x-chat-empty", chatWin);
            if (empty) empty.remove();
            chatWin.appendChild(makeRow(m));
            lastId = id;
            added = true;
          }
        });
        if (added) chatWin.scrollTop = chatWin.scrollHeight;
      }).catch(function () {});
    };
    timer = setInterval(pollChat, 4000);
    window.addEventListener("beforeunload", function () { if (timer) clearInterval(timer); });
  }
})();
