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
            c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=2.0, stale_sec=0.2)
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
