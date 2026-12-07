# -*- coding: utf-8 -*-
"""CloakBrowser 中文字体修复 —— 内联 data URI 版本。

为什么前几版都不行：
  v1  inject() 放到 goto 之后 -> 刷新/跳转就丢
  v2  file:// 字体           -> 被站点 CSP 的 font-src 拦截，fonts 状态 error
  v3  add_init_script 没挂上 -> browser.contexts 初始为空（connect_over_cdp 模式）

本版：
  - 字体转 base64 data URI 内联，不受 CSP font-src 限制
  - 包住 new_page，拿到 page 后立即给它的 context 挂 init script
  - 同时就地执行一次，当前文档立刻生效

用法：
    from cloak_cjk3 import launch_with_cjk
    browser = launch_with_cjk(headless=False)
    page = browser.new_page()
    page.goto("https://www.baidu.com")
    # 刷新、跳转、新标签页都自动带字体
"""
import base64
import functools
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cloak_env import launch  # noqa: E402

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
]

INIT_JS = r"""
(function () {
  if (window.__cloakCjkInstalled) return;
  window.__cloakCjkInstalled = true;

  var CSS = %s;

  function ensureStyle() {
    if (document.getElementById('__cloak_cjk_style')) return;
    var s = document.createElement('style');
    s.id = '__cloak_cjk_style';
    s.textContent = CSS;
    (document.head || document.documentElement).appendChild(s);
  }

  function forceFamily(root) {
    if (!root) return;
    var done = 0;
    var walk = function (el) {
      if (!el || el.nodeType !== 1) return;
      // 性能闸门：单次遍历最多处理 3000 个节点。
      // 聊天界面流式输出会持续插入节点，不设上限会把主线程拖死。
      if (++done > 3000) return;
      var tag = el.tagName;
      if (tag === 'I' || tag === 'SVG' || tag === 'PATH' || tag === 'IMG'
          || tag === 'CANVAS' || tag === 'VIDEO' || tag === 'IFRAME') return;
      try {
        el.style.setProperty('font-family', "'CloakCJK', sans-serif", 'important');
      } catch (e) {}
      var kids = el.children;
      for (var i = 0; i < kids.length; i++) walk(kids[i]);
    };
    walk(root);
  }

  function boot() {
    ensureStyle();
    forceFamily(document.body || document.documentElement);
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(function () {
        forceFamily(document.body || document.documentElement);
      });
    }
    try {
      // 节流：合并 500ms 内的所有变更，只处理一次。
      // 流式输出时 DOM 每秒变几十次，不节流会卡死主线程。
      var pending = null;
      var timer = null;
      var mo = new MutationObserver(function (muts) {
        for (var i = 0; i < muts.length; i++) {
          var ns = muts[i].addedNodes;
          for (var j = 0; j < ns.length; j++) {
            if (ns[j].nodeType === 1) { pending = ns[j]; }
          }
        }
        if (!timer) {
          timer = setTimeout(function () {
            timer = null;
            if (pending) { forceFamily(pending); pending = null; }
          }, 500);
        }
      });
      mo.observe(document.documentElement, { childList: true, subtree: true });
    } catch (e) {}
  }

  // 关键：不要在 DOMContentLoaded 当下就遍历整个 DOM。
  // 有些站点（百度等）会在 DOMContentLoaded 里再发起一次自身跳转，
  // 我们改样式会触发样式重算，和那次跳转撞车，Playwright 报
  // "Navigation ... interrupted by another navigation"。
  // 延迟到下一次事件循环 + 一小段静默期，避开跳转窗口。
  function later() {
    setTimeout(function () {
      if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot, { once: true });
      } else {
        boot();
      }
      setTimeout(boot, 1200);
      setTimeout(boot, 3000);
    }, 350);
  }

  later();
})();
"""


@functools.lru_cache(maxsize=1)
def _inline_css() -> str:
    """把系统字体转成带 data URI 的 @font-face CSS。"""
    path = next((p for p in FONT_CANDIDATES if os.path.exists(p)), None)
    if not path:
        raise RuntimeError("找不到中文字体: " + ", ".join(FONT_CANDIDATES))
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    fmt = "truetype" if path.lower().endswith((".ttf", ".ttc")) else "opentype"
    return (
        "@font-face{font-family:'CloakCJK';font-weight:100 900;"
        "src:url(data:font/" + fmt + ";base64," + b64 + ") format('" + fmt + "');}"
    )


@functools.lru_cache(maxsize=1)
def _init_js() -> str:
    return INIT_JS % repr(_inline_css())


def _install(context) -> None:
    if getattr(context, "__cloak_cjk_done", False):
        return
    try:
        context.add_init_script(script=_init_js())
        context.__cloak_cjk_done = True
    except Exception as e:
        print("[cloak_cjk3] init script 挂载失败:", e)


def launch_with_cjk(disable: bool = False, **kwargs):
    """启动浏览器，所有页面自动带中文字体。

    disable=True 时跳过字体注入（抓包、调试时用，避免性能干扰）。
    """
    browser = launch(**kwargs)
    if disable or os.environ.get("CLOAK_NO_CJK") == "1":
        return browser

    for ctx in browser.contexts:
        _install(ctx)

    _orig_new_page = browser.new_page

    def new_page(*a, **kw):
        page = _orig_new_page(*a, **kw)
        try:
            _install(page.context)
            page.evaluate(_init_js())
        except Exception:
            pass
        return page

    browser.new_page = new_page

    if hasattr(browser, "new_context"):
        _orig_new_context = browser.new_context

        def new_context(**kw):
            c = _orig_new_context(**kw)
            _install(c)
            return c

        browser.new_context = new_context

    return browser


def inject_now(page, wait: int = 1500) -> None:
    """给已经打开的页面补注入。"""
    page.evaluate(_init_js())
    if wait:
        page.wait_for_timeout(wait)


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.baidu.com"
    b = launch_with_cjk(headless=False)
    p = b.new_page()
    p.goto(url, wait_until="domcontentloaded", timeout=60000)
    print("标题:", p.title())
    print("按 F5 刷新试试，字体应该保持。")
    input("按回车关闭...")
    b.close()
