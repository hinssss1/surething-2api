# -*- coding: utf-8 -*-
"""开箱即用的 CloakBrowser 中文字体示例。

直接运行：
    python C:\\Users\\jaime\\cloaktmp\\run_cjk.py
    python C:\\Users\\jaime\\cloaktmp\\run_cjk.py https://www.baidu.com

前置：双击 start_license.bat 启动授权服务（黑窗口别关）。
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from cloak_env import check_license_server  # noqa: E402
from cloak_cjk3 import launch_with_cjk      # noqa: E402


def main():
    if not check_license_server():
        print("授权服务没运行。先双击：")
        print("  " + os.path.join(BASE, "start_license.bat"))
        return 1

    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.baidu.com"

    print("启动浏览器 ...")
    browser = launch_with_cjk(headless=False)
    page = browser.new_page()

    print("打开:", url)
    # 百度首页会做一次自身跳转（baidu.com -> www.baidu.com/），
    # 和 init script 的执行撞上时 Playwright 抛 "interrupted by another navigation"。
    # 改用 commit 等待，并在被中断时重试一次。
    for attempt in range(3):
        try:
            page.goto(url, wait_until="commit", timeout=60000)
            break
        except Exception as e:
            if "interrupted by another navigation" in str(e) and attempt < 2:
                print("  页面在跳转中被中断，重试 ...")
                page.wait_for_timeout(1500)
                continue
            raise
    try:
        page.wait_for_load_state("domcontentloaded", timeout=30000)
    except Exception:
        pass

    # 给当前文档立刻补一次（init script 已挂好，这里只是让首屏别等）
    try:
        page.evaluate(
            "()=>{const s=document.getElementById('__cloak_cjk_style');"
            "return s? 'style-ok':'no-style';}")
    except Exception:
        pass

    page.wait_for_timeout(2500)
    print("标题:", page.title())

    # 自检：字体是否真的加载成功
    r = page.evaluate("""() => {
        const f = Array.from(document.fonts).filter(x => x.family === 'CloakCJK');
        let total = 0, bad = 0;
        const walk = (el) => {
            if (el.nodeType === 1) {
                if (el.children.length === 0 && el.textContent && /[\\u4e00-\\u9fa5]/.test(el.textContent)) {
                    total++;
                    if (!getComputedStyle(el).fontFamily.includes('CloakCJK')) bad++;
                }
                for (const c of el.children) walk(c);
            }
        };
        walk(document.body);
        return {fontStatus: f.map(x => x.status), cnEls: total, uncovered: bad};
    }""")
    print("\n自检:", r)
    if r.get("fontStatus") == ["loaded"] and r.get("uncovered") == 0:
        print("字体正常。刷新、点链接都会保持。")
    else:
        print("字体异常！fontStatus 应为 ['loaded']，uncovered 应为 0")

    print("\n按回车关闭浏览器。")
    input()
    browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
