# -*- coding: utf-8 -*-
"""抓拍触发客户端：将 ApproachEvent 通过 UDS 发给 bridge_capture_app。

协议与 ``control.ControlServer`` 同 framing（4 字节大端长度 + UTF-8 JSON），
但连接独立 socket：``/run/hangzhouwan/bridge-capture.sock``。

设计约束（见 goal-objective 八/十一/二十）：
- **禁止 RPC 阻塞 AIS 主循环**：``on_approach`` 只做去重 + 有界队列入队即返回；
  实际 UDS connect/send/recv 由独立 worker 线程完成。队列满则丢弃并计数。
- capture app 不可用（socket 不存在/连接失败/超时）时**不得拖垮 bridge AIS 检测**：
  仅记录 warning 并计数；AIS / Crossing 检测继续正常运行。
- 同一 ``(mmsi, bridge)`` 一次过桥只 arm 一次（由 ApproachDetector 保证；
  本客户端额外做已发去重，防重复 ARM；过孔确认或会话过期后释放去重）。
- 不引入 Celery/Redis/DB：单 worker + ``queue.Queue`` 即可。
"""
from __future__ import annotations

import json
import logging
import os
import queue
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
_DEFAULT_QUEUE_SIZE = 32
# 去重键过期阈值：超过一次完整趋近会话(session_timeout)+cooldown 后视为陈旧，
# 允许同一 (mmsi,bridge) 重新 arm。默认 600s > 任何 session_timeout(<=240)+cooldown(<=60)。
_DEFAULT_STALE_SEC = 600.0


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
    """将 ApproachEvent 转为 arm 命令异步发送给 bridge_capture_app。

    线程安全：内部用锁保护去重集合与计数器。``on_approach`` 可被 daemon 的
    AIS 主线程直接调用，绝不阻塞等待 UDS 响应。
    """

    def __init__(
        self,
        socket_path: str = "/run/hangzhouwan/bridge-capture.sock",
        enabled: bool = True,
        timeout: float = _DEFAULT_TIMEOUT,
        queue_size: int = _DEFAULT_QUEUE_SIZE,
        stale_sec: float = _DEFAULT_STALE_SEC,
    ) -> None:
        self.socket_path = socket_path
        self.enabled = enabled
        self.timeout = timeout
        self._queue_size = max(1, int(queue_size))
        self._stale_sec = float(stale_sec)
        self._lock = threading.Lock()
        self._armed: Dict[str, float] = {}  # (mmsi,bridge) -> monotonic arm 时刻
        self._armed_total = 0
        self._failed_total = 0
        self._dropped_total = 0
        self._queue: "queue.Queue[Optional[object]]" = queue.Queue(maxsize=self._queue_size)
        self._idle = threading.Event()
        self._idle.set()
        self._stop_worker = threading.Event()
        self._worker: Optional[threading.Thread] = None
        if self.enabled:
            self.start()

    # ---- 生命周期 ----
    def start(self) -> None:
        if not self.enabled or self._worker is not None:
            return
        self._worker = threading.Thread(
            target=self._worker_loop, name="capture-trigger", daemon=True
        )
        self._worker.start()

    def stop(self, timeout: Optional[float] = 2.0) -> None:
        """通知 worker 退出并等待其结束（daemon 进程退出时可不显式调用）。"""
        self._stop_worker.set()
        try:
            self._queue.put_nowait(None)  # sentinel 唤醒阻塞的 worker
        except queue.Full:
            pass
        if self._worker is not None:
            self._worker.join(timeout=timeout)
            self._worker = None

    def drain(self, timeout: float = 2.0) -> bool:
        """等待队列排空且 worker 空闲（测试/优雅停机用）。返回是否确实空闲。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._idle.is_set() and self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return self._idle.is_set() and self._queue.unfinished_tasks == 0

    # ---- 公共接口 ----
    def on_approach(self, event) -> None:
        """收到 ApproachEvent -> 入队由 worker 异步发送（非阻塞，失败不影响 AIS）。"""
        if not self.enabled:
            return
        key = f"{event.mmsi}:{event.bridge}"
        now = time.monotonic()
        with self._lock:
            prev = self._armed.get(key)
            if prev is not None and (now - prev) < self._stale_sec:
                return  # 同一次过桥周期内已 arm，去重
            self._armed[key] = now
        self._idle.clear()
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            with self._lock:
                self._dropped_total += 1
                self._armed.pop(key, None)  # 释放占位，允许后续重试
            _LOG.warning(
                "capture trigger queue full; dropping arm %s/%s mmsi=%s (AIS 检测继续)",
                event.bridge, getattr(event, "direction", "?"), event.mmsi,
            )

    def confirm_crossing(self, mmsi: str, bridge: str) -> None:
        """CrossingEvent 到达时清除该 (mmsi,bridge) 的 arm 去重，允许下次过桥重新 arm。"""
        key = f"{mmsi}:{bridge}"
        with self._lock:
            self._armed.pop(key, None)

    def stats(self) -> dict:
        with self._lock:
            armed_total = self._armed_total
            failed_total = self._failed_total
            dropped_total = self._dropped_total
            pending = len(self._armed)
        return {
            "enabled": self.enabled,
            "socket_path": self.socket_path,
            "armed_total": armed_total,
            "failed_total": failed_total,
            "dropped_total": dropped_total,
            "pending_keys": pending,
            "queue_size": self._queue_size,
            "queue_used": self._queue.qsize(),
            "worker_alive": self._worker is not None and self._worker.is_alive(),
            "socket_available": os.path.exists(self.socket_path),
        }

    def health(self) -> dict:
        """探测 capture app 是否在监听（不发送 arm）。"""
        reachable = os.path.exists(self.socket_path)
        return {
            "capture_enabled": self.enabled,
            "capture_reachable": reachable,
            "capture_socket_available": reachable,
            "capture_socket": self.socket_path,
        }

    # ---- worker ----
    def _worker_loop(self) -> None:
        while not self._stop_worker.is_set():
            try:
                event = self._queue.get(timeout=0.25)
            except queue.Empty:
                self._idle.set()
                continue
            try:
                if event is None:
                    break
                self._deliver(event)
            except Exception as e:
                _LOG.warning("capture trigger worker error: %s", e)
            finally:
                self._queue.task_done()
        self._idle.set()

    def _deliver(self, event) -> None:
        """实际发送 arm 命令并更新计数（仅 worker 线程调用）。"""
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
