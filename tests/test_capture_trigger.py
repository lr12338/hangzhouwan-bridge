# -*- coding: utf-8 -*-
"""CaptureTriggerClient 测试：UDS arm 流程 + 去重 + 容错。"""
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
    def __init__(self, path):
        self.path = path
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


def _make_event(mmsi="414402810", bridge="north", direction="upstream"):
    return ApproachEvent.new(
        mmsi=mmsi, ship_name="TEST", bridge=bridge, direction=direction,
        trigger_ts_ms=1786506953000, lon=121.04, lat=30.56, speed=10.0,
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
            time.sleep(0.3)
            assert len(srv.received) == 1
            req = srv.received[0]
            assert req["cmd"] == "arm"
            assert req["bridge"] == "north"
            assert req["mmsi"] == "414402810"
            assert req["direction"] == "upstream"
            assert req["session_id"]  # 非空
            assert c.stats()["armed_total"] == 1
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
            time.sleep(0.3)
            assert len(srv.received) == 1
            assert c.stats()["armed_total"] == 1
            # 不同 bridge -> 不去重
            ev2 = _make_event(mmsi="414402810", bridge="south")
            c.on_approach(ev2)
            time.sleep(0.3)
            assert len(srv.received) == 2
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
            time.sleep(0.2)
            assert len(srv.received) == 1
            # 过孔确认 -> 清除去重
            c.confirm_crossing("414402810", "north")
            c.on_approach(ev)  # 再次 arm 应发送
            time.sleep(0.2)
            assert len(srv.received) == 2
        finally:
            srv.stop()


def test_capture_unavailable_does_not_raise():
    """capture app 未运行时 on_approach 不抛异常，仅记录 failed。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "nonexistent.sock")
        c = CaptureTriggerClient(socket_path=sock, enabled=True, timeout=1.0)
        ev = _make_event()
        c.on_approach(ev)  # 不应抛异常
        assert c.stats()["failed_total"] == 1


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
        finally:
            srv.stop()
    c2 = CaptureTriggerClient(socket_path="/tmp/nope.sock", enabled=True)
    assert c2.health()["capture_reachable"] is False
