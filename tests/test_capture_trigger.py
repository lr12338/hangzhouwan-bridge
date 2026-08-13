# -*- coding: utf-8 -*-
"""CaptureTriggerClient 测试：异步 UDS arm 流程 + 去重 + 容错 + 隔离。"""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.capture_trigger import CaptureTriggerClient
from bridge_crossing.models import ApproachEvent


class MockCaptureServer:
    """模拟 bridge_capture_app 的 UDS server（4B 长度前缀 JSON）。"""
    def __init__(self, path, delay=0.0):
        self.path = path
        self.delay = delay
        self.received = []
        self._stop = False
        self._thread = None
        self._srv = None
        self.respond_accepted = True

    def start(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(self.path)
        self._srv.listen(4)
        self._srv.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except (socket.timeout, OSError):
                continue
            try:
                if self.delay:
                    time.sleep(self.delay)
                hdr = self._recv_exact(conn, 4)
                if len(hdr) < 4:
                    conn.close(); continue
                (length,) = struct.unpack("!I", hdr)
                body = self._recv_exact(conn, length)
                req = json.loads(body.decode("utf-8"))
                self.received.append(req)
                resp = {"accepted": self.respond_accepted,
                        "session_id": req.get("session_id", ""),
                        "state": "QUEUED" if self.respond_accepted else "FAILED"}
                payload = json.dumps(resp).encode("utf-8")
                conn.sendall(struct.pack("!I", len(payload)) + payload)
            except Exception:
                pass
            finally:
                conn.close()

    @staticmethod
    def _recv_exact(sock, n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    def stop(self):
        self._stop = True
        if self._srv:
            self._srv.close()
        if self._thread:
            self._thread.join(timeout=2)
        if os.path.exists(self.path):
            os.unlink(self.path)


def _make_event(mmsi="414402810", bridge="north", direction="upstream", ts=1786506953000):
    return ApproachEvent.new(
        mmsi=mmsi, ship_name="TEST", bridge=bridge, direction=direction,
        trigger_ts_ms=ts, lon=121.04, lat=30.56, speed=10.0,
        course=0.0, distance_to_gate_m=458.0, eta_sec=89.0, state="ARMED")


def test_arm_sent_and_accepted():
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0)
            ev = _make_event()
            c.on_approach(ev)
            assert c.drain(1.0)
            assert len(srv.received) == 1
            req = srv.received[0]
            assert req["cmd"] == "arm"
            assert req["bridge"] == "north"
            assert req["mmsi"] == "414402810"
            assert req["direction"] == "upstream"
            assert req["session_id"]  # 非空
            assert c.stats()["armed_total"] == 1
            c.stop()
        finally:
            srv.stop()


def test_dedup_same_mmsi_bridge():
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0)
            ev = _make_event()
            c.on_approach(ev)
            c.on_approach(ev)  # 重复 -> 去重
            assert c.drain(1.0)
            assert len(srv.received) == 1
            assert c.stats()["armed_total"] == 1
            # 不同 bridge -> 不去重
            ev2 = _make_event(mmsi="414402810", bridge="south")
            c.on_approach(ev2)
            assert c.drain(1.0)
            assert len(srv.received) == 2
            c.stop()
        finally:
            srv.stop()


def test_crossing_clears_dedup():
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0)
            ev = _make_event()
            c.on_approach(ev)
            assert c.drain(1.0)
            assert len(srv.received) == 1
            # 过孔确认 -> 清除去重
            c.confirm_crossing("414402810", "north")
            c.on_approach(ev)  # 再次 arm 应发送
            assert c.drain(1.0)
            assert len(srv.received) == 2
            c.stop()
        finally:
            srv.stop()


def test_capture_unavailable_does_not_raise():
    """capture app 未运行时 on_approach 不抛异常，仅记录 failed。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "nonexistent.sock")
        c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=1.0)
        ev = _make_event()
        c.on_approach(ev)  # 不应抛异常
        assert c.drain(1.0)
        assert c.stats()["failed_total"] == 1
        c.stop()


def test_disabled_no_send():
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=False)
            c.on_approach(_make_event())
            time.sleep(0.2)
            assert len(srv.received) == 0
            assert c.stats()["worker_alive"] is False
        finally:
            srv.stop()


def test_health_reachable():
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True)
            h = c.health()
            assert h["capture_reachable"] is True
            assert h["capture_socket_available"] is True
            c.stop()
        finally:
            srv.stop()
    c2 = CaptureTriggerClient(socket_path="/tmp/nope.sock", enabled=True)
    assert c2.health()["capture_reachable"] is False
    c2.stop()


def test_on_approach_nonblocking_under_slow_server():
    """P5 隔离：worker 慢/挂起时 on_approach 必须立即返回，不阻塞调用方。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock, delay=2.0)  # 每次响应 2s
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0)
            ev = _make_event()
            t0 = time.monotonic()
            c.on_approach(ev)           # 入队即返回
            c.on_approach(_make_event(mmsi="999000001", bridge="south"))  # 第二条也入队
            dt = time.monotonic() - t0
            assert dt < 0.2, f"on_approach blocked {dt:.3f}s (must be non-blocking)"
            # worker 仍在处理第一条；AIS 主循环未被阻塞
            assert c.stats()["queue_used"] >= 1
            c.stop(timeout=5.0)
        finally:
            srv.stop()


def test_queue_full_drops_and_counts():
    """队列满时丢弃新 arm 并计数，不阻塞调用方。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock, delay=1.0)  # 慢响应让队列堆积
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=1.0, queue_size=2)
            sent = 0
            t0 = time.monotonic()
            for i in range(20):
                c.on_approach(_make_event(mmsi=f"{200000000+i}", bridge="north"))
                sent += 1
            dt = time.monotonic() - t0
            assert dt < 1.0, f"on_approach blocked {dt:.3f}s"
            st = c.stats()
            assert st["dropped_total"] > 0, "expected drops when queue full"
            c.stop(timeout=5.0)
        finally:
            srv.stop()


def test_stale_dedup_evicts():
    """陈旧去重键过期后允许同一 (mmsi,bridge) 重新 arm。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0,
                                      stale_sec=0.2, session_timeout_sec=0.1)
            ev = _make_event()
            c.on_approach(ev)
            assert c.drain(1.0)
            assert len(srv.received) == 1
            time.sleep(0.3)  # 超过 stale_sec
            c.on_approach(ev)  # 陈旧键过期 -> 重新发送
            assert c.drain(1.0)
            assert len(srv.received) == 2
            c.stop()
        finally:
            srv.stop()


# ---- 0.4.0 新增：ship_type + per-bridge pending queue ----

class _MockCaptureServerWithDelay(MockCaptureServer):
    """可配置响应延迟的 mock；用于在第 1 个 ARM 响应后注入 confirm_crossing。"""

    def __init__(self, path, delay=0.0, accept=True):
        super().__init__(path, delay=delay)
        self.respond_accepted = accept
        # 记录每次 accept 的 (mmsi, bridge) 供测试断言
        self.accepted = []


def _make_event_with_ship_type(mmsi, bridge, ship_type, ts=1786506953000):
    return ApproachEvent.new(
        mmsi=mmsi, ship_name=f"S-{mmsi}", bridge=bridge, direction="upstream",
        trigger_ts_ms=ts, lon=121.04, lat=30.56, speed=10.0, course=0.0,
        distance_to_gate_m=458.0, eta_sec=89.0, state="ARMED", ship_type=ship_type,
    )


def test_arm_payload_includes_ship_type():
    """ARM JSON 载荷包含 ship_type 字段。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = _MockCaptureServerWithDelay(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0,
                                      session_timeout_sec=0.2)
            ev = _make_event_with_ship_type("414402810", "north", ship_type=70)
            c.on_approach(ev)
            assert c.drain(1.0)
            assert len(srv.received) == 1
            req = srv.received[0]
            assert req["cmd"] == "arm"
            assert req["mmsi"] == "414402810"
            assert req["bridge"] == "north"
            # ship_type 必须出现在载荷中
            assert "ship_type" in req
            assert int(req["ship_type"]) == 70
        finally:
            srv.stop()


def test_priority_cargo_first_then_tug_queued():
    """cargo(70) 先到 / tug(52) 后到 / 模拟 cargo session 完成 -> ARM 顺序：cargo, tug。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = _MockCaptureServerWithDelay(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0,
                                      session_timeout_sec=10.0)
            # 1) cargo (MMSI_B, ship_type=70) - bridge 空闲 -> 立即 ARM
            ev_cargo = _make_event_with_ship_type(
                "413000070", "north", ship_type=70, ts=1786506953000
            )
            c.on_approach(ev_cargo)
            assert c.drain(1.0)
            assert len(srv.received) == 1
            assert int(srv.received[0]["ship_type"]) == 70
            # 此时 bridge busy，stats 应反映
            st = c.stats()
            assert "north" in st["busy_until"]
            # 2) tug (MMSI_A, ship_type=52) - bridge busy -> 进 pending
            ev_tug = _make_event_with_ship_type(
                "413000052", "north", ship_type=52, ts=1786506953001
            )
            c.on_approach(ev_tug)
            # 等待 worker 处理一次空轮询
            time.sleep(0.1)
            # 仍未发出（被 pending）
            assert len(srv.received) == 1
            assert st["pending_by_bridge"].get("north", 0) == 0  # 因 cargo 已发出，pending 是新的
            st = c.stats()
            assert st["pending_by_bridge"].get("north", 0) == 1
            # 3) 模拟 cargo session 完成（confirm_crossing）
            c.confirm_crossing("413000070", "north")
            time.sleep(0.1)
            # 4) tug ARM 已发出
            c.drain(1.0)
            assert len(srv.received) == 2, f"expected 2 arms, got {len(srv.received)}: {srv.received}"
            # 顺序：cargo 先, tug 后
            assert int(srv.received[0]["ship_type"]) == 70
            assert int(srv.received[1]["ship_type"]) == 52
            assert srv.received[0]["mmsi"] == "413000070"
            assert srv.received[1]["mmsi"] == "413000052"
        finally:
            srv.stop()


def test_priority_pending_sorted_non_tug_first():
    """同 bridge 多船入队：非拖轮排前，拖轮排后。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = _MockCaptureServerWithDelay(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0,
                                      session_timeout_sec=10.0)
            # 第一个 cargo（先发先占 bridge busy）
            c.on_approach(_make_event_with_ship_type("B1", "north", 70, ts=1))
            assert c.drain(1.0)
            assert len(srv.received) == 1
            # 然后入队：tug T1, non-tug N1, tug T2, non-tug N2（乱序）
            c.on_approach(_make_event_with_ship_type("T1", "north", 52, ts=2))
            c.on_approach(_make_event_with_ship_type("N1", "north", 70, ts=3))
            c.on_approach(_make_event_with_ship_type("T2", "north", 50, ts=4))
            c.on_approach(_make_event_with_ship_type("N2", "north", 80, ts=5))
            time.sleep(0.1)
            # bridge busy 时 pending 长度 = 4
            st = c.stats()
            assert st["pending_by_bridge"]["north"] == 4
            # 释放 bridge 后，弹出顺序应为：N1, N2, T1, T2（非拖轮先，拖轮后）
            # 每次 ARM 接受后需 confirm_crossing 才能拉起下一条（与生产相同）。
            c.confirm_crossing("B1", "north")
            c.drain(0.5)
            assert len(srv.received) == 2  # B1 + N1
            assert srv.received[1]["mmsi"] == "N1"
            c.confirm_crossing("N1", "north")
            c.drain(0.5)
            assert len(srv.received) == 3  # + N2
            assert srv.received[2]["mmsi"] == "N2"
            c.confirm_crossing("N2", "north")
            c.drain(0.5)
            assert len(srv.received) == 4  # + T1
            assert srv.received[3]["mmsi"] == "T1"
            c.confirm_crossing("T1", "north")
            c.drain(0.5)
            assert len(srv.received) == 5  # + T2
            assert srv.received[4]["mmsi"] == "T2"
        finally:
            srv.stop()


def test_priority_session_reaper_releases_busy():
    """session_timeout 后 reaper 强制释放 bridge busy 并拉起 pending。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "capture.sock")
        srv = _MockCaptureServerWithDelay(sock)
        srv.start()
        try:
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0,
                                      session_timeout_sec=0.2)
            # 第一个 cargo -> 立即 ARM
            c.on_approach(_make_event_with_ship_type("B1", "north", 70, ts=1))
            assert c.drain(1.0)
            assert len(srv.received) == 1
            # 第二个 tug -> pending
            c.on_approach(_make_event_with_ship_type("T1", "north", 52, ts=2))
            time.sleep(0.1)
            # 等 session_timeout (0.2s) + reaper 周期 (<0.3s) -> 拉起 tug
            time.sleep(0.5)
            c.drain(1.0)
            assert len(srv.received) == 2
            assert srv.received[1]["mmsi"] == "T1"
            assert int(srv.received[1]["ship_type"]) == 52
        finally:
            srv.stop()
