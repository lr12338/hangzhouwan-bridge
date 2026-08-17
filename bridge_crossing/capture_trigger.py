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

按 AIS 船型优先级 ARM（0.4.0）：
- ARM payload 新增 ``ship_type`` 字段；抓拍端写入 JPEG 文件名供审计。
- 维护 **per-bridge pending queue**：当某 bridge 的抓拍会话进行中时，
  后续 ARM 入队等待；非拖轮（ship_type ∉ [50,54]）优先，拖轮延后。
- session timeout（默认 180s）后强制释放 bridge busy，由 reaper 拉起下一条。
- "非拖轮不抢占进行中的拖轮 session" 自然得到：单 worker 串行处理，
  进行中的 session 不会被新 ARM 中断。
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
from typing import Dict, List, Optional

_LOG = logging.getLogger("bridge_crossing.capture_trigger")

_HEADER_FMT = "!I"
_HEADER_SIZE = 4
_MAX_PAYLOAD = 4 * 1024 * 1024
_DEFAULT_TIMEOUT = 3.0
_DEFAULT_QUEUE_SIZE = 32
# 去重键过期阈值：超过一次完整趋近会话(session_timeout)+cooldown 后视为陈旧，
# 允许同一 (mmsi,bridge) 重新 arm。默认 600s > 任何 session_timeout(<=240)+cooldown(<=60)。
_DEFAULT_STALE_SEC = 600.0
# 拖轮白名单（AIS Type 5 ship_type）：pilot/SAR/tug/port tender/law enforcement
_TUG_SHIP_TYPES = frozenset({50, 51, 52, 53, 54})

# 连续拒绝告警阈值：bridge 端 ARM 连续 _CAPTURE_REJECT_THRESHOLD 次被 capture 拒收
# 触发 _LOG.error。原因通常是 capture app 不可用 / state 卡死 / 异常。
# 3 次 ≈ 12+ 小时静默卡死（生产 1-5 次 ARM/天），阈值=灵敏度与误报的折衷。
# 暴露为 CaptureTriggerClient 构造参数，便于运维调优。
_DEFAULT_REJECT_THRESHOLD = 3


def _is_tug(ship_type: int) -> bool:
    return int(ship_type or 0) in _TUG_SHIP_TYPES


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


def _sort_pending(pending: List["ApproachEvent"]) -> List["ApproachEvent"]:
    """排序：非拖轮先（保持入队相对顺序），拖轮后（保持入队相对顺序）。"""
    if len(pending) <= 1:
        return pending
    non_tug = [e for e in pending if not _is_tug(int(getattr(e, "ship_type", 0) or 0))]
    tug = [e for e in pending if _is_tug(int(getattr(e, "ship_type", 0) or 0))]
    return non_tug + tug


class CaptureTriggerClient:
    """将 ApproachEvent 转为 arm 命令异步发送给 bridge_capture_app。

    线程安全：内部用锁保护去重集合与计数器。``on_approach`` 可被 daemon 的
    AIS 主线程直接调用，绝不阻塞等待 UDS 响应。

    per-bridge session 控制（0.4.0 新增）：
    - ``_busy_until[bridge]`` 记录当前会话的截止时刻（=发送成功时刻 + timeout_sec）。
    - ``_pending[bridge]`` 是该 bridge 的等待队列（已排序）。
    - worker 发送 ARM 成功后会注册 busy；``confirm_crossing`` / reaper 检测到期时
      释放 busy 并尝试从 pending 中取下一条。
    """

    def __init__(
        self,
        socket_path: str = "/run/hangzhouwan/bridge-capture.sock",
        enabled: bool = True,
        timeout: float = _DEFAULT_TIMEOUT,
        queue_size: int = _DEFAULT_QUEUE_SIZE,
        stale_sec: float = _DEFAULT_STALE_SEC,
        session_timeout_sec: float = 180.0,
        reject_threshold: int = _DEFAULT_REJECT_THRESHOLD,
    ) -> None:
        self.socket_path = socket_path
        self.enabled = enabled
        self.timeout = timeout
        self._queue_size = max(1, int(queue_size))
        self._stale_sec = float(stale_sec)
        self._session_timeout_sec = float(session_timeout_sec)
        # 连续拒绝告警窗口（修复 bridge 4 天 silent 卡死 0/0 告警）：
        # - 任何 arm accepted / bridge reaper 释放 / pending 成功投递 都重置为 0
        # - 任何 arm rejected（capture 拒收 reason="bridge busy" 等）/ 发送失败 / 不可用
        #   都递增；连续 >= reject_threshold 触发 _LOG.error
        self._reject_threshold = max(1, int(reject_threshold))
        self._capture_consecutive_rejects: int = 0
        # 最近一次成功 arm 发送的 monotonic 时刻（任何 bridge 都算）；0 表示从未发过
        # stats() 中暴露 capture_stale_seconds = now - _last_arm_sent_ts
        self._last_arm_sent_ts: float = 0.0
        self._lock = threading.Lock()
        self._armed: Dict[str, float] = {}  # (mmsi,bridge) -> monotonic arm 时刻
        self._busy_until: Dict[str, float] = {}  # bridge -> monotonic 截止时刻
        self._busy_session: Dict[str, str] = {}  # bridge -> 当前 session_id
        self._pending: Dict[str, List["ApproachEvent"]] = {}  # bridge -> list[event]
        self._pending_keys: Dict[str, set] = {}  # bridge -> {(mmsi, ts_ms)} 排重
        self._armed_total = 0
        self._failed_total = 0
        self._dropped_total = 0
        self._queued_total = 0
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
            # 已在 pending 中？（防止同一 (mmsi,bridge) 重复入队）
            pset = self._pending_keys.setdefault(event.bridge, set())
            pkey = f"{event.mmsi}:{int(event.trigger_ts_ms)}"
            if pkey in pset:
                return
            # bridge 空闲 + 没有进行中的 ARM -> 走原 worker 队列
            if not self._is_busy_locked(event.bridge, now):
                # 通过 worker 队列发送（不立即发送，避免阻塞 AIS 主循环）
                pass
            else:
                # bridge busy -> 进 pending
                pset.add(pkey)
                self._pending.setdefault(event.bridge, []).append(event)
                self._queued_total += 1
                # 按非拖轮先/拖轮后 排序
                self._pending[event.bridge] = _sort_pending(self._pending[event.bridge])
                _LOG.info(
                    "arm queued (bridge busy) | %s %s mmsi=%s ship_type=%d pending=%d",
                    event.bridge, getattr(event, "direction", "?"), event.mmsi,
                    int(getattr(event, "ship_type", 0) or 0),
                    len(self._pending[event.bridge]),
                )
                return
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
        """CrossingEvent 到达时清除该 (mmsi,bridge) 的 arm 去重，允许下次过桥重新 arm。

        同时尝试释放该 bridge 的 busy 状态并拉起 pending 队列下一条。
        """
        key = f"{mmsi}:{bridge}"
        with self._lock:
            self._armed.pop(key, None)
            # 释放 bridge busy（仅当当前 session 的 mmsi 匹配；防止误释放其他船的 session）
            if self._busy_session.get(bridge) and self._is_match_session_locked(bridge, mmsi):
                self._release_bridge_locked(bridge)
        # 释放后尝试拉起下一条
        self._kick_pending(bridge)

    def stats(self) -> dict:
        with self._lock:
            armed_total = self._armed_total
            failed_total = self._failed_total
            dropped_total = self._dropped_total
            queued_total = self._queued_total
            pending = len(self._armed)
            busy = dict(self._busy_until)
            busy_sessions = dict(self._busy_session)
            pending_by_bridge = {b: len(p) for b, p in self._pending.items()}
            consecutive_rejects = self._capture_consecutive_rejects
            last_arm_sent = self._last_arm_sent_ts
        # capture_stale_seconds: 自上次成功 arm 以来经过的秒数；从未 send 为 0.0
        # 用于监控 capture 静默卡死（应 < 24h，超过触发人工介入）
        if last_arm_sent <= 0.0:
            capture_stale_seconds = 0.0
        else:
            capture_stale_seconds = max(0.0, time.monotonic() - last_arm_sent)
        return {
            "enabled": self.enabled,
            "socket_path": self.socket_path,
            "armed_total": armed_total,
            "failed_total": failed_total,
            "dropped_total": dropped_total,
            "queued_total": queued_total,
            "pending_keys": pending,
            "busy_until": busy,
            "busy_session": busy_sessions,
            "pending_by_bridge": pending_by_bridge,
            "queue_size": self._queue_size,
            "queue_used": self._queue.qsize(),
            "worker_alive": self._worker is not None and self._worker.is_alive(),
            "socket_available": os.path.exists(self.socket_path),
            # 2026-08-17 capture-reliability 新增：连续拒绝窗口 + 最后 arm 时间
            "capture_consecutive_rejects": consecutive_rejects,
            "capture_stale_seconds": capture_stale_seconds,
            "capture_reject_threshold": self._reject_threshold,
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
                # 顺便做 reaper：检查 bridge busy 是否到期
                self._reap_expired()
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

    def _maybe_log_reject_alarm(self, why: str) -> None:
        """连续拒绝窗口达阈值 → 触发 ERROR 日志（仅在锁内调用）。

        修复 4 天 silent 卡死 0/0 告警：bridge 端 ARM 一直失败但 _LOG 仅 warning，
        累计 failed_total=72 也无 ERROR。此函数基于滚动窗口（连续）触发 ERROR，
        让人工/sre 在第一时刻收到告警。
        """
        if self._capture_consecutive_rejects >= self._reject_threshold:
            _LOG.error(
                "capture 连续拒绝告警 | consecutive=%d threshold=%d why=%s "
                "armed_total=%d failed_total=%d last_arm_sent_age_sec=%.1f",
                self._capture_consecutive_rejects, self._reject_threshold, why,
                self._armed_total, self._failed_total,
                (time.monotonic() - self._last_arm_sent_ts) if self._last_arm_sent_ts else 0.0,
            )

    def _deliver(self, event) -> None:
        """实际发送 arm 命令并更新计数（仅 worker 线程调用）。

        接受 ARM 前先做 bridge busy 检查（main loop 已经过滤过；这里是兜底）：
        - 若 bridge 已被其他 ARM 占用，把当前事件入 pending 并返回。
        - 否则发送 ARM，成功后注册 busy_until。
        """
        now = time.monotonic()
        with self._lock:
            if self._is_busy_locked(event.bridge, now):
                pset = self._pending_keys.setdefault(event.bridge, set())
                pkey = f"{event.mmsi}:{int(event.trigger_ts_ms)}"
                if pkey not in pset:
                    pset.add(pkey)
                    self._pending.setdefault(event.bridge, []).append(event)
                    self._pending[event.bridge] = _sort_pending(self._pending[event.bridge])
                    self._queued_total += 1
                    _LOG.info(
                        "arm queued (worker) | %s mmsi=%s ship_type=%d pending=%d",
                        event.bridge, event.mmsi,
                        int(getattr(event, "ship_type", 0) or 0),
                        len(self._pending[event.bridge]),
                    )
                return

        # 抓拍端最长会话时长 = 本地 session_timeout（缺省 180s，与 0.3.1 一致）。
        # bridge busy 时长由本参数决定（reaper 同源），不再写死 180。
        arm_timeout = int(self._session_timeout_sec) if self._session_timeout_sec > 0 else 180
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
            "timeout_sec": arm_timeout,
            "ship_type": int(getattr(event, "ship_type", 0) or 0),
        }
        try:
            resp = _send_recv(self.socket_path, req, self.timeout)
        except Exception as e:
            _LOG.warning("arm 发送异常 (capture app 是否在运行?): %s", e)
            with self._lock:
                self._failed_total += 1
                self._capture_consecutive_rejects += 1
                self._maybe_log_reject_alarm("send exception")
            return
        if resp is None:
            _LOG.warning(
                "arm 未送达 %s/%s mmsi=%s (capture socket %s 不可用，AIS 检测继续)",
                event.bridge, event.direction, event.mmsi, self.socket_path,
            )
            with self._lock:
                self._failed_total += 1
                self._capture_consecutive_rejects += 1
                self._maybe_log_reject_alarm("socket unavailable / no response")
            return
        accepted = bool(resp.get("accepted"))
        reject_reason = ""
        with self._lock:
            if accepted:
                self._armed_total += 1
                # 注册 bridge busy：与 req.timeout_sec 同源
                self._busy_until[event.bridge] = time.monotonic() + arm_timeout
                self._busy_session[event.bridge] = f"{event.mmsi}:{event.trigger_ts_ms}"
                # arm accepted → 重置连续拒绝窗口 + 记录最近发送时刻
                self._capture_consecutive_rejects = 0
                self._last_arm_sent_ts = time.monotonic()
            else:
                self._failed_total += 1
                self._capture_consecutive_rejects += 1
                reject_reason = str(resp.get("reason", "?"))
                self._maybe_log_reject_alarm(f"capture rejected: {reject_reason}")
        if accepted:
            _LOG.info(
                "arm accepted | %s %s mmsi=%s ship_type=%d session=%s state=%s",
                event.bridge, event.direction, event.mmsi,
                int(getattr(event, "ship_type", 0) or 0),
                session_id[:8], resp.get("state", "?"),
            )
            # bridge 被占：等 confirm_crossing / reaper 拉下一条
        else:
            _LOG.info(
                "arm rejected | %s mmsi=%s reason=%s consecutive=%d",
                event.bridge, event.mmsi, reject_reason,
                self._capture_consecutive_rejects,
            )
            # 拒绝通常意味着桥端阻塞/不健康；bridge busy 不再更新（先前 ARM 还在跑）
            # 这里不主动拉 pending：等下次 confirm 或 reaper

    # ---- 内部：busy / pending / reaper ----
    def _is_busy_locked(self, bridge: str, now: float) -> bool:
        until = self._busy_until.get(bridge)
        if until is None:
            return False
        if now >= until:
            # 过期 -> 释放
            self._busy_until.pop(bridge, None)
            self._busy_session.pop(bridge, None)
            return False
        return True

    def _is_match_session_locked(self, bridge: str, mmsi: str) -> bool:
        s = self._busy_session.get(bridge, "")
        return s.startswith(f"{mmsi}:")

    def _release_bridge_locked(self, bridge: str) -> None:
        self._busy_until.pop(bridge, None)
        self._busy_session.pop(bridge, None)

    def _kick_pending(self, bridge: str) -> None:
        """尝试从 bridge 的 pending 队列拉一条送入 worker 队列。"""
        with self._lock:
            now = time.monotonic()
            if self._is_busy_locked(bridge, now):
                return
            queue_list = self._pending.get(bridge) or []
            while queue_list:
                ev = queue_list.pop(0)
                pset = self._pending_keys.get(bridge)
                if pset is not None:
                    pset.discard(f"{ev.mmsi}:{int(ev.trigger_ts_ms)}")
                # _armed 的去重已经在 on_approach 入队前/入队时检查过；这里只需投递。
                # 若在 pending 期间又来了一次 on_approach（不同 trigger_ts_ms），会因
                # pkey 不同进入 pending 等待本次 ARM；新事件自己也会被加入 pending。
                try:
                    self._queue.put_nowait(ev)
                    self._idle.clear()
                except queue.Full:
                    self._dropped_total += 1
                    _LOG.warning("capture trigger queue full; dropping pending arm %s mmsi=%s",
                                 bridge, ev.mmsi)
                return

    def _reap_expired(self) -> None:
        """扫描所有 bridge busy 到期项；到期后释放并尝试拉起 pending。

        reaper 成功释放 bridge busy 时也重置 _capture_consecutive_rejects 窗口：
        场景：capture 端之前因 state 卡死连续拒收，session timeout 后 reaper 释放
        bridge，pending 队列中的事件被 kick；下一轮若 capture 已恢复并接受 arm，
        不应再因"之前连续拒收"叠加触发 ERROR。
        """
        expired: List[str] = []
        with self._lock:
            now = time.monotonic()
            for bridge, until in list(self._busy_until.items()):
                if now >= until:
                    expired.append(bridge)
        for bridge in expired:
            _LOG.info("capture session timeout reaper | bridge=%s (>=%.0fs)",
                      bridge, self._session_timeout_sec)
            with self._lock:
                self._release_bridge_locked(bridge)
                # reaper 重置：bridge 已被释放，等待下次 deliver 验证 capture 健康
                if self._capture_consecutive_rejects > 0:
                    _LOG.info("reaper 重置连续拒绝窗口 (was %d)", self._capture_consecutive_rejects)
                    self._capture_consecutive_rejects = 0
            self._kick_pending(bridge)
