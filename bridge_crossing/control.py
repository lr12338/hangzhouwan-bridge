# -*- coding: utf-8 -*-
"""Unix socket RPC 服务（length-prefixed JSONL framing）。

仿 ``business_enrichment.protocol`` 的格式：4 字节大端长度 + UTF-8 JSONL 帧。
每个 socket 连接由独立线程处理，主线程负责 accept 循环。
"""
from __future__ import annotations

import json
import logging
import os
import socket
import struct
import threading
import time
from typing import Callable, Dict, Optional

_LOG = logging.getLogger("bridge_crossing.control")

_HEADER_FMT = "!I"
_HEADER_SIZE = 4
_MAX_PAYLOAD = 4 * 1024 * 1024  # 4 MiB


def _encode(obj: dict) -> bytes:
    payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > _MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)}")
    return struct.pack(_HEADER_FMT, len(payload)) + payload


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return buf
        buf += chunk
    return buf


def _recv_message(sock: socket.socket, timeout: float = 5.0) -> Optional[dict]:
    sock.settimeout(timeout)
    try:
        header = _recv_exact(sock, _HEADER_SIZE)
    except socket.timeout:
        return None
    if len(header) < _HEADER_SIZE:
        return None
    (length,) = struct.unpack(_HEADER_FMT, header)
    if length <= 0 or length > _MAX_PAYLOAD:
        raise ValueError(f"bad frame length: {length}")
    body = _recv_exact(sock, length)
    if len(body) < length:
        return None
    return json.loads(body.decode("utf-8"))


def _send_message(sock: socket.socket, obj: dict) -> None:
    sock.sendall(_encode(obj))


class ControlServer:
    """Unix socket RPC 服务。

    使用::

        server = ControlServer("/run/hangzhouwan/bridge.sock")
        server.register("health", lambda req: {...})
        server.start()
    """

    def __init__(self, socket_path: str, socket_mode: int = 0o660):
        self.socket_path = socket_path
        self.socket_mode = socket_mode
        self._handlers: Dict[str, Callable[[dict], dict]] = {}
        self._server_sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._connections = 0
        self._max_connections = 8
        self._connection_lock = threading.Lock()
        self.start_time = time.time()
        self._register_defaults()

    # ---- 注册 ----
    def register(self, name: str, handler: Callable[[dict], dict]) -> None:
        self._handlers[name] = handler

    def _register_defaults(self) -> None:
        # ping 提供给所有实例
        self._handlers.setdefault("ping", self._cmd_ping)
        self._handlers.setdefault("health", self._cmd_health)
        self._handlers.setdefault("status", self._cmd_status)
        self._handlers.setdefault("stats", self._cmd_stats)
        self._handlers.setdefault("events", self._cmd_events)
        self._handlers.setdefault("inspect", self._cmd_inspect)
        self._handlers.setdefault("reload", self._cmd_reload)
        self._handlers.setdefault("version", self._cmd_version)

    # 默认 handler 的注入点 (运行时由 daemon / service 替换)
    def set_handler(self, name: str, handler: Callable[[dict], dict]) -> None:
        self._handlers[name] = handler

    # ---- 默认实现（无外部注入时返回空 stub） ----
    def _cmd_ping(self, req: dict) -> dict:
        return {"pong": True, "ts_ms": int(time.time() * 1000)}

    def _cmd_health(self, req: dict) -> dict:
        return {
            "status": "UNKNOWN",
            "uptime_s": round(time.time() - self.start_time, 1),
            "version": "unknown",
        }

    def _cmd_status(self, req: dict) -> dict:
        return self._cmd_health(req)

    def _cmd_stats(self, req: dict) -> dict:
        return {"error": "stats handler not bound", "code": -1}

    def _cmd_events(self, req: dict) -> dict:
        return {"recent": []}

    def _cmd_inspect(self, req: dict) -> dict:
        mmsi = (req or {}).get("mmsi", "")
        return {"mmsi": mmsi, "events": []}

    def _cmd_reload(self, req: dict) -> dict:
        return {"reloaded": False, "note": "reload handler not bound"}

    def _cmd_version(self, req: dict) -> dict:
        from . import __version__
        return {"version": __version__}

    # ---- 生命周期 ----
    def start(self) -> None:
        # 清理旧 socket
        if os.path.exists(self.socket_path):
            try:
                os.unlink(self.socket_path)
            except OSError as e:
                _LOG.warning("unlink old socket %s: %s", self.socket_path, e)
        sock_dir = os.path.dirname(self.socket_path) or "/run/hangzhouwan"
        os.makedirs(sock_dir, exist_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.socket_path)
        os.chmod(self.socket_path, self.socket_mode)
        try:
            import grp
            gid = grp.getgrnam("hangzhouwan").gr_gid
            os.chown(self.socket_path, -1, gid)
        except (KeyError, OSError, PermissionError):
            pass
        srv.listen(8)
        srv.settimeout(0.5)
        self._server_sock = srv
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve_loop, name="bridge-control", daemon=True)
        self._thread.start()
        _LOG.info("control server listening on %s", self.socket_path)

    def stop(self) -> None:
        self._stop.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if os.path.exists(self.socket_path):
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass

    def _serve_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except (socket.timeout, OSError):
                continue
            with self._connection_lock:
                if self._connections >= self._max_connections:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    continue
                self._connections += 1
            t = threading.Thread(
                target=self._handle_client, args=(conn,), daemon=True
            )
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        try:
            try:
                req = _recv_message(conn, timeout=10.0)
            except ValueError as e:
                _send_message(conn, {"error": f"bad frame: {e}", "code": -3})
                return
            except Exception as e:
                _LOG.warning("recv failed: %s", e)
                _send_message(conn, {"error": f"recv failed: {e}", "code": -3})
                return
            if req is None:
                _send_message(conn, {"error": "empty request", "code": -1})
                return
            cmd = req.get("cmd") or req.get("action") or ""
            handler = self._handlers.get(cmd)
            if handler is None:
                _send_message(conn, {"error": f"unknown cmd: {cmd!r}", "code": -1})
                return
            try:
                resp = handler(req) or {}
            except Exception as e:
                _LOG.exception("handler %s failed", cmd)
                resp = {"error": f"{type(e).__name__}: {e}", "code": -2}
            _send_message(conn, resp)
        except Exception as e:
            _LOG.warning("client handler error: %s", e)
        finally:
            try:
                conn.close()
            except Exception:
                pass
            with self._connection_lock:
                self._connections = max(0, self._connections - 1)


# ---- 客户端 ----
class ControlClient:
    """简单的 socket 客户端，供 bridge-ctl 使用。"""

    def __init__(self, socket_path: str, timeout: float = 5.0):
        self.socket_path = socket_path
        self.timeout = timeout

    def call(self, cmd: str, **kwargs) -> dict:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self.socket_path)
            req = {"cmd": cmd}
            req.update(kwargs)
            _send_message(sock, req)
            # 读 header
            header = _recv_exact(sock, _HEADER_SIZE)
            if len(header) < _HEADER_SIZE:
                raise ConnectionError("server closed without response")
            (length,) = struct.unpack(_HEADER_FMT, header)
            body = _recv_exact(sock, length)
            if len(body) < length:
                raise ConnectionError("incomplete response")
            return json.loads(body.decode("utf-8"))
        finally:
            try:
                sock.close()
            except Exception:
                pass
