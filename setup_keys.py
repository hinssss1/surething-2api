# -*- coding: utf-8 -*-
"""生成 Ed25519 密钥对，并可选地把公钥打进 chrome.dll。

原理：
  CloakBrowser 的 chrome.dll 在固定偏移处存放一个 32 字节 Ed25519 公钥，
  用来验签它自己签发的授权令牌。把这个公钥换成本地生成的公钥，
  再让 license_server.py 用对应私钥签发令牌，校验就会通过。

  锚点字符串：
    /api/license/session/start
    /api/license/session/heartbeat
  原公钥（官方版）：
    619750ac24a66fcf6854032758859e7984870a32e4dc0151bb78f4df06a4f6b5

用法：
  python setup_keys.py --gen                 # 只生成密钥对
  python setup_keys.py --patch <chrome.dll>  # 生成并对指定 dll 打补丁
"""
import argparse
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = os.path.dirname(os.path.abspath(__file__))
PRIV_PATH = os.path.join(BASE, "priv.pem")
PUB_PATH = os.path.join(BASE, "pub.bin")

ORIG_PUB_HEX = ("619750ac24a66fcf6854032758859e7984870a32e4dc0151bb78f4df06a4f6b5")
ANCHOR_START = b"/api/license/session/start\x00"
ANCHOR_BEAT = b"/api/license/session/heartbeat\x00"


def gen_keys(force: bool = False):
    """生成 Ed25519 密钥对，写 priv.pem 和 pub.bin。"""
    if os.path.exists(PRIV_PATH) and not force:
        # 覆盖 priv.pem 会让已打补丁的 chrome.dll 失效（公钥对不上）
        print("[!] priv.pem 已存在，跳过生成。")
        print("    如果确实要换密钥，必须同时重新给 chrome.dll 打补丁，")
        print("    并用 --force 明确覆盖：")
        print("      python setup_keys.py --gen --force")
        print("      python setup_keys.py --patch <chrome.dll> --force")
        with open(PUB_PATH, "rb") as f:
            return f.read()

    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption())
    raw_pub = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw)

    with open(PRIV_PATH, "wb") as f:
        f.write(pem)
    with open(PUB_PATH, "wb") as f:
        f.write(raw_pub)

    print("[OK] 已生成密钥对")
    print("  priv.pem :", PRIV_PATH)
    print("  pub.bin  :", PUB_PATH)
    print("  pub hex  :", raw_pub.hex())
    return raw_pub


def patch_dll(dll_path: str, pub: bytes) -> bool:
    """把 chrome.dll 里的官方公钥替换成本地公钥。"""
    if not os.path.exists(dll_path):
        print("[X] 找不到:", dll_path)
        return False

    orig = bytes.fromhex(ORIG_PUB_HEX)
    print("读取 dll:", dll_path)
    data = bytearray(open(dll_path, "rb").read())
    print("  大小:", len(data))

    # 定位：先用原公钥精确匹配，避免误伤
    idx = data.find(orig)
    if idx < 0:
        # 可能已经打过补丁，找锚点推算
        s = data.find(ANCHOR_START)
        bpos = data.find(ANCHOR_BEAT)
        print("  [!] 未找到官方公钥。锚点位置:",
              hex(s) if s >= 0 else "无", hex(bpos) if bpos >= 0 else "无")
        if s < 0:
            print("[X] 这不是预期的 chrome.dll，放弃")
            return False
        # 官方布局里公钥紧跟 start 锚点之后 32 字节
        off = s + len(ANCHOR_START)
        cur = bytes(data[off:off + 32])
        if cur == pub:
            print("[OK] 已经是本仓库的公钥，无需重复打补丁")
            return True
        print("  在推算偏移处发现: " + cur.hex())
        print("[!] 已是他人的补丁版本。建议用原始 chrome.dll 重新打。")
        return False

    print("  官方公钥位于偏移:", hex(idx))

    # 首次打补丁前保留原始文件，方便回滚
    backup = dll_path + ".orig"
    if not os.path.exists(backup):
        print("  备份原始 dll ->", backup)
        with open(backup, "wb") as f:
            f.write(data)

    data[idx:idx + 32] = pub
    with open(dll_path, "wb") as f:
        f.write(data)

    # 校验
    chk = open(dll_path, "rb").read()
    ok = chk[idx:idx + 32] == pub
    print("[OK] 补丁写入完成，校验:", "通过" if ok else "失败")
    print("  新公钥:", pub.hex())
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", action="store_true", help="只生成密钥对")
    ap.add_argument("--patch", metavar="CHROME_DLL", help="生成并对 chrome.dll 打补丁")
    ap.add_argument("--force", action="store_true",
                    help="已存在 priv.pem 时强制覆盖（需配合重新打补丁）")
    args = ap.parse_args()

    if not args.gen and not args.patch:
        ap.print_help()
        return 1

    pub = gen_keys(force=args.force)
    if args.patch:
        print()
        if not patch_dll(args.patch, pub):
            return 1
        print()
        print("下一步：")
        print("  1. 启动 license server: python license_server.py")
        print("  2. 把 CLOAKBROWSER_BINARY_PATH 指向打好补丁的 chrome.exe 所在目录")
    return 0


if __name__ == "__main__":
    sys.exit(main())
