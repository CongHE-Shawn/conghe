/* Code highlight plugin: adds a copy button to every fenced code block. */
(function () {
  "use strict";
  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); resolve(); } catch (e) { reject(e); }
      document.body.removeChild(ta);
    });
  }
  document.querySelectorAll(".post-content pre").forEach(function (pre) {
    if (pre.querySelector(".code-copy-btn")) return;
    var btn = document.createElement("button");
    btn.type = "button"; btn.className = "code-copy-btn"; btn.textContent = "复制";
    btn.addEventListener("click", function () {
      var code = pre.querySelector("code");
      copy((code || pre).innerText.replace(/\n$/, "")).then(function () {
        btn.textContent = "已复制 ✓"; btn.classList.add("done");
        if (window.congheToast) window.congheToast("代码已复制到剪贴板");
        setTimeout(function () { btn.textContent = "复制"; btn.classList.remove("done"); }, 1800);
      }).catch(function () { btn.textContent = "复制失败"; });
    });
    pre.appendChild(btn);
  });
})();
