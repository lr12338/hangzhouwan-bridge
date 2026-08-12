# -*- coding: utf-8 -*-
"""抓拍触发客户端：将 ApproachEvent 通过 UDS 发给 bridge_capture_app。

协议与 ``control.ControlServer`` 同 framing（4 字节大端长度 + UTF-8 JSON），
但连接独立 socket：``/run/hangzhouwan/bridge-capture.sock``。

设计约束（见 goal-objective 八/二十）：
- **禁止 RPC 阻塞等待抓拍完成**：arm 命令立即返回 accepted/QUEUED。
- capture app 不可用（socket 不存在/连接失败）时**不得拖垮 bridge AIS 检测**：
  仅记录 warning 并返回；AIS 过桥检测继续正常运行。
- 同一 ``(mmsi, bridge)`` 一次过桥只 arm 一次（由 ApproachDetector 保证；
  本客户端额外做已发去重，防重复 ARM）。
"""
from __future__ import annotations

import json
import logging
import os
import socket
import struct
import threading
import time
import uuid
from typing import Dict, Optional

_LOG = logging.getLogger("bridge_crossing.capture_trigger")

_HEADER_FMT = "!I"
_HEADER_SIZE = 4
_MAX_PAYLOAD = 4 * 1024 * 1024
_DEFAULT_TIMEOUT = 3.0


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


def _send_recv(sock_path: str, req: dict, timeout: float = _DEFAULT_TIMEOUT) -> Optional[dict]:
    """连接 UDS -> 发送一帧 -> 读一帧响应 -> 关闭。失败返回 None。"""
    if not os.path.exists(sock_path):
        return None
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(sock_path)
        sock.sendall(_encode(req))
        header = _recv_exact(sock, _HEADER_SIZE)
        if len(header) < _HEADER_SIZE:
            return None
        (length,) = struct.unpack(_HEADER_FMT, header)
        if length <= 0 or length > _MAX_PAYLOAD:
            return None
        body = _recv_exact(sock, length)
        if len(body) < length:
            return None
        return json.loads(body.decode("utf-8"))
    except (OSError, socket.timeout) as e:
        _LOG.debug("capture socket %s 通信失败: %s", sock_path, e)
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


class CaptureTriggerClient:
    """将 ApproachEvent 转为 arm 命令发送给 bridge_capture_app。

    线程安全：内部用锁保护已发去重集合。可被 daemon 的 on_approach 回调直接调用。
    """

    def __init__(
        self,
        socket_path: str = "/run/hangzhouwan/bridge-capture.sock",
        enabled: bool = True,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        self.socket_path = socket_path
        self.enabled = enabled
        self.timeout = timeout
        self._lock = threading.Lock()
        self._armed: Dict[str, int] = {}  # (mmsi,bridge) -> trigger_ts_ms
        self._armed_total = 0
        self._failed_total = 0

    def on_approach(self, event) -> None:
        """收到 ApproachEvent -> 发送 arm 命令（非阻塞，失败不影响 AIS 检测）。"""
        if not self.enabled:
            return
        key = f"{event.mmsi}:{event.bridge}"
        with self._lock:
            if key in self._armed:
                return  # 同一次过桥已 arm，去重
            self._armed[key] = event.trigger_ts_ms
        session_id = str(uuid.uuid4())
        req = {
            "cmd": "arm",
            "session_id": session_id,
            "bridge": event.bridge,
            "mmsi": event.mmsi,
            "direction": event.direction,
            "trigger_ts_ms": event.trigger_ts_ms,
            "distance_to_gate_m": event.distance_to_gate_m,
            "eta_sec": event.eta_sec,
            "timeout_sec": 180,
        }
        try:
            resp = _send_recv(self.socket_path, req, self.timeout)
        except Exception as e:
            _LOG.warning("arm 发送异常 (capture app 是否在运行?): %s", e)
            with self._lock:
                self._failed_total += 1
            return
        if resp is None:
            _LOG.warning(
                "arm 未送达 %s/%s mmsi=%s (capture socket %s 不可用，AIS 检测继续)",
                event.bridge, event.direction, event.mmsi, self.socket_path,
            )
            with self._lock:
                self._failed_total += 1
            return
        accepted = bool(resp.get("accepted"))
        with self._lock:
            if accepted:
                self._armed_total += 1
            else:
                self._failed_total += 1
        if accepted:
            _LOG.info(
                "arm accepted | %s %s mmsi=%s session=%s state=%s",
                event.bridge, event.direction, event.mmsi,
                session_id[:8], resp.get("state", "?"),
            )
        else:
            _LOG.info(
                "arm rejected | %s mmsi=%s reason=%s",
                event.bridge, event.mmsi, resp.get("reason", "?"),
            )

    def confirm_crossing(self, mmsi: str, bridge: str) -> None:
        """CrossingEvent 到达时清除该 (mmsi,bridge) 的 arm 去重，允许下次过桥重新 arm。"""
        key = f"{mmsi}:{bridge}"
        with self._lock:
            self._armed.pop(key, None)

    def stats(self) -> dict:
        with self._lock:
            return {
                "enabled": self.enabled,
                "socket_path": self.socket_path,
                "armed_total": self._armed_total,
                "failed_total": self._failed_total,
                "pending_keys": len(self._armed),
            }

    def health(self) -> dict:
        """探测 capture app 是否在监听（不发送 arm）。"""
        if not self.enabled:
            return {"capture_enabled": False, "capture_reachable": False}
        reachable = os.path.exists(self.socket_path)
        return {
            "capture_enabled": True,
            "capture_reachable": reachable,
            "capture_socket": self.socket_path,
        }
