#!/usr/bin/env python3
"""本地 CloakBrowser 许可证服务。

二进制内置的 Ed25519 公钥已被替换为此服务私钥对应的公钥；
本服务为每次 session/start 签发不限席位的令牌（plan 可配，默认 scale）。
"""
import base64
import datetime
import hashlib
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PORT = int(os.environ.get("FAKE_LICENSE_PORT", "8010"))
PLAN = os.environ.get("FAKE_LICENSE_PLAN", "scale")
KEY_FILE = os.environ.get("FAKE_LICENSE_KEY_FILE", "/app/priv.pem")

with open(KEY_FILE, "rb") as f:
    PRIVATE = serialization.load_pem_private_key(f.read(), password=None)
assert isinstance(PRIVATE, Ed25519PrivateKey)

LOCK = threading.Lock()
LEASES: dict[str, dict] = {}
STATS = {"starts": 0, "ends": 0, "heartbeats": 0}


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def iso(ts: float | None = None) -> str:
    dt = datetime.datetime.fromtimestamp(ts or time.time(), datetime.timezone.utc)
    return dt.isoformat(timespec="microseconds")


def make_token(req: dict, lease_id: str) -> str:
    now = time.time()
    payload = {
        # 客户端会尝试解包；乱填 92 字节即可，实测不影响运行
        "K_wrapped": secrets.token_hex(92),
        "expires_at": iso(now + 86400 * 30),
        "install_id": req.get("install_id", ""),
        "instance_id": req.get("instance_id", ""),
        "issued_at": iso(now),
        "lease_id": lease_id,
        "license_key_hash": hashlib.sha256(req.get("license_key", "").encode()).hexdigest(),
        "plan": PLAN,
        "platform": req.get("platform", "linux-x64"),
        "version": req.get("version", ""),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return b64u(raw) + "." + b64u(PRIVATE.sign(raw))


def token_response(req: dict, lease_id: str) -> dict:
    return {"valid": True, "lease_id": lease_id, "token": make_token(req, lease_id)}


def prune() -> None:
    """清掉被强杀、没发 /end 的陈旧租约，仅影响健康计数。"""
    cutoff = time.time() - 600
    for lease_id, info in list(LEASES.items()):
        if info.get("t", 0) < cutoff:
            LEASES.pop(lease_id, None)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, obj: dict) -> None:
        out = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def _read(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return {}

    def do_GET(self):
        if self.path == "/healthz":
            with LOCK:
                prune()
                self._send(200, {"ok": True, "active": len(LEASES), **STATS})
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self):
        req = self._read()
        with LOCK:
            if self.path.endswith("/session/start"):
                STATS["starts"] += 1
                prune()
                lease_id = "lease_" + secrets.token_hex(16)
                LEASES[lease_id] = {"instance_id": req.get("instance_id"), "t": time.time()}
                self._send(200, {
                    "valid": True,
                    "lease_id": lease_id,
                    "heartbeat_interval_seconds": int(os.environ.get("FAKE_HB", "60")),
                    "lease_ttl_seconds": int(os.environ.get("FAKE_TTL", "240")),
                    "plan": PLAN,
                    "token": make_token(req, lease_id),
                })
            elif self.path.endswith("/session/heartbeat"):
                STATS["heartbeats"] += 1
                lease_id = req.get("lease_id") or "lease_" + secrets.token_hex(16)
                LEASES.setdefault(lease_id, {"instance_id": req.get("instance_id")})
                LEASES[lease_id]["t"] = time.time()
                self._send(200, token_response(req, lease_id))
            elif self.path.endswith("/session/end"):
                STATS["ends"] += 1
                lease_id = req.get("lease_id") or "lease_" + secrets.token_hex(16)
                LEASES.pop(lease_id, None)
                self._send(200, token_response(req, lease_id))
            else:
                self._send(404, {"error": "not_found"})

    def log_message(self, fmt, *args):
        print(f"[license] {self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    print(f"[license] listening on :{PORT}, plan={PLAN}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
