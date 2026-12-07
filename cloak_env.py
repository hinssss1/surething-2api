# -*- coding: utf-8 -*-
"""CloakBrowser 本地破解版的启动封装。

用法：
    from cloak_env import launch
    b = launch()

依赖：C:\\Users\\jaime\\cloaktmp\\license_server.py 正在 8010 端口运行
      （双击 start_license.bat，或 python license_server.py）
"""
import os

# 注意：用直接赋值而不是 setdefault。shell 里如果残留了空值或旧值，
# setdefault 不会覆盖，会导致 plan=free 报 license invalid。
os.environ["CLOAKBROWSER_LICENSE_API"] = os.environ.get(
    "CLOAKBROWSER_LICENSE_API") or "http://127.0.0.1:8010"
os.environ["CLOAKBROWSER_LICENSE_KEY"] = os.environ.get(
    "CLOAKBROWSER_LICENSE_KEY") or "cb_2d611263cfd64710aaabb47d7943675a"
os.environ["CLOAKBROWSER_AUTO_UPDATE"] = "false"

# 最关键的绕法：CLOAKBROWSER_BINARY_PATH 直接指定本地二进制，
# ensure_binary() 里 local_override 分支会提前返回，跳过所有许可校验。
# 这样即使 license server 没起、key 无效，也照样能用。
#
# 查找顺序：环境变量 → 常见安装位置 → 默认缓存目录
_BIN_CANDIDATES = [
    os.environ.get("CLOAK_BIN", ""),
    r"D:\cloakcore\chromium-158.0.8127.36-pro\chrome.exe",
    os.path.expanduser(r"~\.cloakbrowser\chromium-158.0.8127.36-pro\chrome.exe"),
]
for _b in _BIN_CANDIDATES:
    if _b and os.path.exists(_b):
        os.environ["CLOAKBROWSER_BINARY_PATH"] = _b
        break

import cloakbrowser  # noqa: E402


def check_license_server() -> bool:
    """确认本地授权服务在跑。"""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:8010/healthz", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def launch(**kwargs):
    if not check_license_server():
        raise RuntimeError(
            "本地 license server 没运行。先执行：\n"
            r"  D:\claude-code\surething-2api\start_license.bat")
    return cloakbrowser.launch(**kwargs)


if __name__ == "__main__":
    print("license server:", "OK" if check_license_server() else "DOWN")
    b = launch(headless=False)
    p = b.new_page()
    p.goto("https://browserleaks.com/javascript", wait_until="domcontentloaded")
    input("按回车关闭浏览器...")
    b.close()
