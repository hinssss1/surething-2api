# -*- coding: utf-8 -*-
"""初始化浏览器内核：生成密钥对，并完成内核适配。

用法：
  python setup_keys.py --gen                 # 只生成密钥对
  python setup_keys.py --patch <chrome.dll>  # 生成密钥并适配指定内核

生成的 priv.pem / pub.bin 请妥善保管，不要提交到版本库。
"""
import argparse
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

BASE = os.path.dirname(os.path.abspath(__file__))
PRIV_PATH = os.path.join(BASE, "priv.pem")
PUB_PATH = os.path.join(BASE, "pub.bin")

ANCHOR_START = b"/api/license/session/start\x00"


def gen_keys(force: bool = False):
    """生成 Ed25519 密钥对，写 priv.pem 和 pub.bin。"""
    if os.path.exists(PRIV_PATH) and not force:
        # 覆盖 priv.pem 会导致已适配的内核失效，必须重新适配
        print("[!] priv.pem 已存在，跳过生成。")
        print("    如需重新生成，请用 --force，并重新执行 --patch：")
        print("      python setup_keys.py --gen --force")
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

    print("[OK] 密钥对已生成")
    print("  priv.pem :", PRIV_PATH)
    print("  pub.bin  :", PUB_PATH)
    return raw_pub


def patch_dll(dll_path: str, pub: bytes) -> bool:
    """按内核结构完成适配。"""
    if not os.path.exists(dll_path):
        print("[X] 找不到文件:", dll_path)
        return False

    print("读取内核:", dll_path)
    data = bytearray(open(dll_path, "rb").read())
    print("  大小:", len(data))

    anchor = data.find(ANCHOR_START)
    if anchor < 0:
        print("[X] 这不是预期的内核文件，放弃")
        return False

    # 公钥紧跟在锚点之后，按 32 字节边界对齐（锚点与公钥之间有填充字节）
    base = anchor + len(ANCHOR_START)
    offset = (base + 31) & ~31
    if offset + 32 > len(data):
        print("[X] 定位超出文件范围")
        return False

    if bytes(data[offset:offset + 32]) == pub:
        print("[OK] 内核已适配，无需重复操作")
        return True

    current = bytes(data[offset:offset + 32])
    if not any(current):
        print("[X] 目标位置为空，内核结构不符")
        return False
    print("  目标位置:", hex(offset), "| 原值:", current.hex()[:32], "...")

    backup = dll_path + ".bak"
    if not os.path.exists(backup):
        print("  备份原始文件 ->", backup)
        with open(backup, "wb") as f:
            f.write(data)

    data[offset:offset + 32] = pub
    with open(dll_path, "wb") as f:
        f.write(data)

    ok = open(dll_path, "rb").read()[offset:offset + 32] == pub
    print("[OK] 适配完成，校验:", "通过" if ok else "失败")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gen", action="store_true", help="只生成密钥对")
    ap.add_argument("--patch", metavar="CHROME_DLL", help="生成密钥并适配内核")
    ap.add_argument("--force", action="store_true",
                    help="已存在 priv.pem 时强制覆盖（需重新适配内核）")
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
        print("  1. 启动授权服务: python license_server.py")
        print("  2. 设置内核路径: set CLOAK_BIN=<内核目录>\\chrome.exe")
    return 0


if __name__ == "__main__":
    sys.exit(main())
