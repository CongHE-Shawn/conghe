#!/usr/bin/env python3
"""琮盉 · 网页真人验证页（/verify）——无感设备指纹 + 行为检测，纯白扁平，单文件内联."""
from __future__ import annotations

import html


class VerifyRoutes:
    def _verify_page_html(self, next_url: str = "/") -> str:
        try:
            import db
            site = db.settings().get("site_name", "琮盉")
        except Exception:
            site = "琮盉"
        nxt = html.escape(next_url or "/", quote=True)
        return f'''<!doctype html>
<html lang="zh-CN" data-next="{nxt}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>设备安全检测 · {html.escape(site)}</title>
<style>
*{{box-sizing:border-box}}html,body{{height:100%}}body{{margin:0;background:#fff;color:#0f1419;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}}
.wrap{{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px}}
.card{{width:100%;max-width:400px;border:1px solid #eff3f4;border-radius:18px;padding:30px 24px 24px;background:#fff;text-align:center}}
.dot{{width:18px;height:18px;border-radius:50%;background:#1d9bf0;margin:0 auto 14px}}
h1{{font-size:23px;margin:0 0 8px;letter-spacing:-.3px}}
p.sub{{color:#536471;font-size:14px;line-height:1.6;margin:0 auto 20px;max-width:320px}}
.spin{{width:34px;height:34px;border:3px solid #eff3f4;border-top-color:#1d9bf0;border-radius:50%;margin:8px auto 4px;animation:sp .8s linear infinite}}
@keyframes sp{{to{{transform:rotate(360deg)}}}}
.okmark{{width:38px;height:38px;border-radius:50%;background:#00ba7c;color:#fff;font-size:22px;font-weight:700;line-height:38px;margin:6px auto 2px;display:none}}
.box{{display:none}}
.err{{background:#fff1f3;color:#c72c41;border-radius:10px;padding:9px 12px;font-size:13.5px;line-height:1.5;margin-top:14px;text-align:left}}
.retry{{display:none;width:100%;height:46px;border:0;border-radius:999px;background:#0f1419;color:#fff;font-size:15px;font-weight:700;margin-top:14px;cursor:pointer}}
.retry:hover{{background:#272c30}}
.hp{{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}}
.foot{{margin-top:20px;font-size:12px;color:#8b98a5;line-height:1.5}}
.stats{{display:none}}
</style></head><body><div class="wrap"><main class="card">
<div class="dot"></div>
<h1 id="title">正在检查设备…</h1>
<p class="sub" id="sub">无需答题。系统会自动检测设备指纹与运行环境，通常一秒内完成；通过后这台设备 7 天内免验证。</p>
<div class="spin" id="spin"></div>
<div class="okmark" id="okmark">✓</div>
<div class="err" id="err"></div>
<button class="retry" id="retry" type="button">重新检测</button>
<div class="hp"><label>网站<input type="text" id="website" name="website" tabindex="-1" autocomplete="off" aria-hidden="true"></label></div>
<p class="foot">{html.escape(site)} · 无感设备安全检测（设备指纹 + 行为特征）</p>
</main></div>
<script>
(function(){{
  var nextUrl = document.documentElement.getAttribute('data-next') || '/';
  if (nextUrl.charAt(0) !== '/' || nextUrl.charAt(1) === '/') nextUrl = '/';
  var $ = function(id){{ return document.getElementById(id); }};
  var started = performance.now();
  var beh = {{dwell_ms:0, events:0, trusted:0, untrusted:0, pointer:0, mouse:0, touch:0, key:0, scroll:0, clicks:0, moved:0}};
  var lastX = null, lastY = null;
  function hash(str){{
    var h = 2166136261 >>> 0;
    for (var i = 0; i < str.length; i++) {{ h ^= str.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; }}
    return ('00000000' + h.toString(16)).slice(-8);
  }}
  function track(type){{
    window.addEventListener(type, function(e){{
      beh.events++;
      if (e.isTrusted) beh.trusted++; else beh.untrusted++;
      if (type === 'pointermove' || type === 'mousemove') {{
        beh[type === 'pointermove' ? 'pointer' : 'mouse']++;
        if (e.clientX !== undefined) {{
          if (lastX !== null) beh.moved += Math.abs(e.clientX - lastX) + Math.abs(e.clientY - lastY);
          lastX = e.clientX; lastY = e.clientY;
        }}
      }} else if (type === 'touchstart' || type === 'touchmove') beh.touch++;
      else if (type === 'keydown') beh.key++;
      else if (type === 'scroll') beh.scroll++;
      else if (type === 'click') beh.clicks++;
    }}, {{passive: true}});
  }}
  ['pointermove','mousemove','touchstart','touchmove','keydown','scroll','click'].forEach(track);

  function canvasFp(){{
    try {{
      var c = document.createElement('canvas'); c.width = 220; c.height = 60;
      var x = c.getContext('2d');
      x.textBaseline = 'top'; x.font = "16px Arial";
      x.fillStyle = '#f60'; x.fillRect(0, 0, 220, 60);
      x.fillStyle = '#069'; x.fillText('conghe fingerprint ▲ あ 1', 2, 15);
      x.fillStyle = 'rgba(102,204,0,0.7)'; x.fillText('conghe fingerprint ▲ あ 1', 4, 17);
      return hash(c.toDataURL());
    }} catch (e) {{ return ''; }}
  }}
  function webglFp(){{
    try {{
      var c = document.createElement('canvas');
      var g = c.getContext('webgl') || c.getContext('experimental-webgl');
      if (!g) return '';
      var e = g.getExtension('WEBGL_debug_renderer_info');
      var vs = e ? g.getParameter(e.UNMASKED_VENDOR_WEBGL) : g.getParameter(g.VENDOR);
      var rs = e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER);
      return String(vs || '') + '|' + String(rs || '');
    }} catch (e) {{ return ''; }}
  }}
  function fontsFp(){{
    try {{
      var list = ['Arial','Helvetica','Times New Roman','Courier New','Verdana','Tahoma','Georgia','Trebuchet MS','Impact','Comic Sans MS','Microsoft YaHei','SimSun','SimHei','PingFang SC','Hiragino Sans GB','Noto Sans CJK SC','WenQuanYi Micro Hei','Segoe UI','Roboto','Ubuntu'];
      var base = document.createElement('canvas').getContext('2d');
      var out = [];
      for (var i = 0; i < list.length; i++) {{
        base.font = '72px monospace';
        var w1 = base.measureText('mmmmmmmmmmlli').width;
        base.font = '72px "' + list[i] + '", monospace';
        var w2 = base.measureText('mmmmmmmmmmlli').width;
        if (w1 !== w2) out.push(list[i]);
      }}
      return hash(out.join(','));
    }} catch (e) {{ return ''; }}
  }}
  function collect(){{
    var n = navigator;
    var langs = [];
    try {{ if (n.languages && n.languages.length) langs = Array.prototype.slice.call(n.languages).slice(0, 8); else if (n.language) langs = [n.language]; }} catch (e) {{}}
    var tz = '';
    try {{ tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; }} catch (e) {{}}
    var plugins = -1;
    try {{ plugins = n.plugins ? n.plugins.length : 0; }} catch (e) {{}}
    return {{
      ua: String(n.userAgent || ''),
      platform: String(n.platform || ''),
      languages: langs,
      timezone: tz,
      screen: [screen.width || 0, screen.height || 0],
      inner: [window.innerWidth || 0, window.innerHeight || 0],
      outer: [window.outerWidth || 0, window.outerHeight || 0],
      dpr: window.devicePixelRatio || 0,
      colorDepth: screen.colorDepth || 0,
      hardwareConcurrency: n.hardwareConcurrency || 0,
      deviceMemory: n.deviceMemory || 0,
      touchPoints: (typeof n.maxTouchPoints === 'number') ? n.maxTouchPoints : 0,
      plugins: plugins,
      pdfViewer: !!n.pdfViewerEnabled,
      cookieEnabled: !!n.cookieEnabled,
      webdriver: !!n.webdriver,
      canvas: canvasFp(),
      webgl: webglFp(),
      fonts: fontsFp()
    }};
  }}
  function setState(state, msg){{
    $('spin').style.display = state === 'checking' ? 'block' : 'none';
    $('okmark').style.display = state === 'ok' ? 'block' : 'none';
    $('retry').style.display = state === 'fail' ? 'block' : 'none';
    $('err').style.display = state === 'fail' ? 'block' : 'none';
    if (state === 'checking') {{ $('title').textContent = '正在检查设备…'; $('sub').textContent = '无需答题。系统会自动检测设备指纹与运行环境，通常一秒内完成；通过后这台设备 7 天内免验证。'; }}
    if (state === 'ok') {{ $('title').textContent = '验证通过'; $('sub').textContent = '设备检测通过，正在进入…'; }}
    if (state === 'fail') {{ $('title').textContent = '需要再检测一次'; $('sub').textContent = '没有关系，点下面按钮重新检测即可。'; $('err').textContent = msg || '校验未通过，请重试'; }}
  }}
  var running = false;
  function run(){{
    if (running) return;
    running = true;
    setState('checking');
    $('err').style.display = 'none'; $('retry').style.display = 'none';
    fetch('/api/v1/verify/challenge', {{credentials: 'same-origin', headers: {{'Accept': 'application/json'}}}})
      .then(function(r){{ return r.json(); }})
      .then(function(ch){{
        if (!ch || !ch.ok) throw new Error((ch && ch.message) || '初始化失败，请稍后重试');
        if (ch.enabled === false || ch.verified === true) {{ location.href = nextUrl; running = false; return; }}
        var issuedAt = performance.now();
        function finishFail(msg){{ running = false; setState('fail', msg); }}
        function wait(){{
          try {{
            var dwell = Math.round(performance.now() - started);
            if (dwell < 1000 || (performance.now() - issuedAt) < 350) {{ setTimeout(wait, 80); return; }}
            beh.dwell_ms = dwell;
            var payload = {{
              id: ch.id, mode: 'fingerprint', website: $('website').value,
              fp: collect(), behavior: beh
            }};
            fetch('/api/v1/verify/check', {{
              method: 'POST', credentials: 'same-origin',
              headers: {{'Content-Type': 'application/json', 'Accept': 'application/json'}},
              body: JSON.stringify(payload)
            }}).then(function(r){{ return r.json(); }}).then(function(res){{
              if (res && res.ok) {{
                running = false;
                setState('ok');
                setTimeout(function(){{ location.href = nextUrl; }}, 380);
              }} else {{
                finishFail((res && res.message) || '校验未通过，请点击重新检测');
              }}
            }}).catch(function(){{ finishFail('网络异常，请检查连接后重试'); }});
          }} catch (e) {{ finishFail('检测脚本出错，请刷新页面重试'); }}
        }}
        setTimeout(wait, 60);
      }})
      .catch(function(e){{ running = false; setState('fail', (e && e.message) || '网络异常，请稍后重试'); }});
  }}
  $('retry').addEventListener('click', function(){{ started = performance.now(); setState('checking'); setTimeout(run, 30); }});
  run();
}})();
</script></body></html>'''

    def _get_verify(self):
        import human_verify
        next_url = self._safe_next((self.query.get("next") or [""])[-1], "/")
        if next_url.startswith("/verify"):
            next_url = "/"
        if not human_verify.enabled() or human_verify.is_verified(self):
            return self._redirect(next_url)
        self._html(self._verify_page_html(next_url))

    def _post_verify(self):
        """兼容旧表单 POST：统一回到无感检测页。"""
        import human_verify
        next_url = self._safe_next(self._get("next"), "/")
        if next_url.startswith("/verify"):
            next_url = "/"
        if not human_verify.enabled() or human_verify.is_verified(self):
            return self._redirect(next_url)
        self._redirect("/verify?next=" + __import__("urllib.parse", fromlist=["quote"]).quote(next_url, safe=""))