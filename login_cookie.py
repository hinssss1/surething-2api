# -*- coding: utf-8 -*-
"""登录并抓取真实的 session cookie（不是 session.token）。

Better Auth 的 cookie 结构：
  better-auth.session_token=<token>.<signature>
两者用 . 连接，signature 是 HMAC。必须先拿到完整 cookie 字符串。

做法：登录后从 CDP 的 Network.getAllCookies 读，或者从 document.cookie
（但 HttpOnly 读不到），所以用 CDP。
"""
import json
import os
import sys
import time

BASE = r"D:\claude-code\surething-2api"
sys.path.insert(0, BASE)
from cloak_cjk3 import launch_with_cjk  # noqa: E402

STATE = os.path.join(BASE, "state.json")
PROJECT_ID = None  # 留空则自动从 /api/projects 发现默认项目


def main():
    browser = launch_with_cjk(headless=False, disable=False)
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    page = ctx.new_page()

    print("打开登录页 ...")
    page.goto("https://surething.io/login", wait_until="commit", timeout=60000)
    page.wait_for_timeout(3000)

    print("\n" + "=" * 60)
    print("请登录（不要关浏览器）")
    print("=" * 60)

    # CDP 才能读到 HttpOnly cookie
    cdp = page.context.new_cdp_session(page)
    cdp.send("Network.enable")

    deadline = time.time() + 420
    cookies = None
    last = 0

    while time.time() < deadline:
        if page.is_closed():
            break
        if time.time() - last > 4:
            last = time.time()
            try:
                r = cdp.send("Network.getAllCookies")
                allc = r.get("cookies", [])
                # 找 surething 的 session cookie
                sess = [c for c in allc
                        if "session_token" in c.get("name", "")
                        and "surething" in c.get("domain", "")]
                if sess:
                    cookies = sess
                    print("\n[OK] 找到 session cookie:")
                    for c in sess:
                        print("   name:", c["name"])
                        print("   value len:", len(c["value"]))
                        print("   domain:", c["domain"])
                        print("   httpOnly:", c.get("httpOnly"))
                    break
            except Exception as e:
                pass
        time.sleep(1.5)

    if not cookies:
        print("\n[X] 没找到 session cookie")
        browser.close()
        return 1

    main_cookie = cookies[0]
    cookie_str = f"{main_cookie['name']}={main_cookie['value']}"

    # 同时把其它 surething cookie 也带上
    extra = []
    try:
        r = cdp.send("Network.getAllCookies")
        for c in r.get("cookies", []):
            if "surething" in c.get("domain", "") and c["name"] != main_cookie["name"]:
                extra.append(f"{c['name']}={c['value']}")
    except Exception:
        pass
    full_cookie = "; ".join([cookie_str] + extra)

    # 在同一个浏览器里验证有效性
    ok = False
    try:
        sess = page.evaluate(
            "async()=>{const r=await fetch('/api/auth/get-session',"
            "{credentials:'include'});return await r.text();}")
        if sess and sess != "null":
            ok = True
            print("\n[OK] 浏览器内 get-session 有效")
    except Exception:
        pass

    # 自动发现 project_id 和 conversation_id（不硬编码，避免绑定特定账号）
    conv = None
    pid = PROJECT_ID
    try:
        r = page.request.get("https://surething.io/api/projects", timeout=20000)
        if r.status == 200:
            projects = r.json().get("projects", [])
            if projects:
                # 优先默认项目
                p = next((x for x in projects if x.get("is_default")), projects[0])
                pid = p.get("id")
                conv = p.get("conversation_id")
                print("\n[OK] 自动发现 project:", p.get("name"), "|", pid)
    except Exception:
        pass

    state = {
        "cookie": full_cookie,
        "session_value": main_cookie["value"],
        "project_id": pid,
        "conversation_id": conv,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    json.dump(state, open(STATE, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    print("\n" + "=" * 60)
    print("[OK] state.json 已保存")
    print("  cookie 长度:", len(full_cookie))
    print("  cookie 前缀:", full_cookie[:60], "...")
    print("  project_id :", pid)
    print("  conv_id    :", conv)
    print("  浏览器内有效:", ok)
    print("=" * 60)

    browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
