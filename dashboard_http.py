"""HTTP delivery for loopback routes, local static files, and authenticated writes."""

import json
import os
import re
import secrets
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


SERVER_VERSION = "DyDash/1.0"
MAX_JSON_BODY = 65536

# 网页只许加载本机的脚本和样式；图片（头像、封面）和试听音频来自抖音的 https 地址。不许被别的网页套在框里。
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; "
       "media-src https:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CTYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
          ".png": "image/png", ".ico": "image/x-icon", ".html": "text/html; charset=utf-8"}


class _Handler(BaseHTTPRequestHandler):
    server_version = SERVER_VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 安静一点
        pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, payload, ctype="application/json; charset=utf-8"):
        if isinstance(payload, (dict, list)):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        elif isinstance(payload, str):
            data = payload.encode("utf-8")
        else:
            data = payload or b""
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        return secrets.compare_digest(self.headers.get("X-Dash-Token") or "", self.server.token)

    def _call(self, fn, *args):
        try:
            res = fn(*args)
            code, payload = res if isinstance(res, tuple) else (200, res)
        except Exception as e:  # noqa: BLE001
            self.server.report_error(urlparse(self.path).path, e)
            code, payload = 500, {"message": f"服务出错：{e}"}
        self._send(code, payload)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"message": "只允许本机访问"})
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(self.server.static_dir, "index.html"), encoding="utf-8") as f:
                return self._send(200, f.read().replace("__DASH_TOKEN__", self.server.token), "text/html; charset=utf-8")
        if u.path.startswith("/static/"):
            name = u.path[len("/static/"):]
            fp = os.path.join(self.server.static_dir, name)
            if not re.fullmatch(r"[\w.\-]+", name) or not os.path.isfile(fp):
                return self._send(404, {"message": "没有这个文件"})
            with open(fp, "rb") as f:
                return self._send(200, f.read(), CTYPES.get(os.path.splitext(name)[1], "application/octet-stream"))
        if u.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        route = self.server.get_routes.get(u.path)
        if not route:
            return self._send(404, {"message": "没有这个接口"})
        if not self._authed():
            return self._send(403, {"message": "令牌不对，刷新页面再试"})
        self._call(route, {k: v[0] for k, v in parse_qs(u.query).items()})

    def _reject_post(self, message):
        # A reset with unread request bytes can discard the 403 response on Windows.
        # Only drain small JSON requests, bounded in both bytes and waiting time.
        self.close_connection = True
        self._send(403, {"message": message})
        try:
            self.connection.shutdown(socket.SHUT_WR)
            length = int(self.headers.get("Content-Length") or 0)
            if 0 < length <= MAX_JSON_BODY:
                self.connection.settimeout(0.5)
                self.rfile.read(length)
        except (OSError, ValueError):
            pass

    def do_POST(self):
        if not self._host_ok():
            return self._reject_post("只允许本机访问")
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost"):
            return self._reject_post("来源不对")
        if not self._authed():
            return self._reject_post("令牌不对，刷新页面再试")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            self.close_connection = True
            return self._send(400, {"message": "请求长度不正确"})
        path = urlparse(self.path).path
        stream_route = self.server.stream_routes.get(path)
        if stream_route:
            self.close_connection = True
            return self._call(stream_route, self.rfile, self.connection, n, self.headers.get("Content-Type"))
        if n > MAX_JSON_BODY:
            return self._send(413, {"message": "请求太大"})
        try:
            b = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            return self._send(400, {"message": "请求格式不对"})
        route = self.server.post_routes.get(path)
        if not route or not isinstance(b, dict):
            return self._send(404, {"message": "没有这个接口"})
        self._call(route, b)


class DashboardHTTP(ThreadingHTTPServer):
    daemon_threads = True
    # Windows SO_REUSEADDR lets two processes bind the same port.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, *, token, static_dir, get_routes, post_routes, stream_routes, report_error):
        self.token = token
        self.static_dir = static_dir
        self.get_routes = get_routes
        self.post_routes = post_routes
        self.stream_routes = stream_routes
        self.report_error = report_error
        super().__init__(address, _Handler)
