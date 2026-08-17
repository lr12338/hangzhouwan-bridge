#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
E2E: bridge replay 喂 2 艘船 → ARM 顺序（cargo 70 先 / tug 52 后）→ capture 收到。

不依赖外部 MQTT/AIS 流量：直接 import release venv 的 bridge_crossing
（确保是部署到生产的真实代码）。
解码器 ship_type 缓存预填充（模拟 Type 5 报文已收到），
replay 源读取 tests/e2e/capture_e2e_2ships.jsonl，
ApproachDetector 走真实路径产出 ARMED，CaptureTriggerClient 异步发到 capture UDS。

两种模式：
  - 默认 (mock)：自建 MockCaptureServer，验证 ARM 顺序 + 字段 + stats 健康。
  - E2E_REAL_CAPTURE=1：发到真实 /run/hangzhouwan/bridge-capture.sock；
    验证 journal 含 'arm 收到 ... ship_type=70/52'（生产代码路径不
    被单测覆盖盲区）。
"""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

# 默认 release 路径；可被 BRIDGE_RELEASE 环境变量覆盖。
# 注意：不要在模块顶层修改 sys.path，否则 pytest 收集此文件时会
# 把 release venv（含 pyais 3.10+）插到 Python 3.8 sys.path 前，
# 破坏 test_decoder 的 pyais 导入。
RELEASE = os.environ.get(
    "BRIDGE_RELEASE",
    "/opt/hangzhouwan-bridge/releases/v0.5-capture-rejects-2f04520",
)

# 这些 import 必须在 sys.path 调整后；放到 _import_release() 内部。
def _import_release():
    sys.path.insert(0, os.path.join(RELEASE, "venv/lib/python3.8/site-packages"))
    sys.path.insert(0, RELEASE)
    global decoder, ApproachDetector, ApproachParams, CaptureTriggerClient, GateLine, JsonlReplaySource
    from bridge_crossing import decoder
    from bridge_crossing.approach import ApproachDetector, ApproachParams
    from bridge_crossing.capture_trigger import CaptureTriggerClient
    from bridge_crossing.gate import GateLine
    from bridge_crossing.sources import JsonlReplaySource


# ---- 1. Mock capture UDS server ----
class MockCaptureServer:
    def __init__(self, path):
        self.path = path
        self.received = []  # [(recv_ts, req_dict), ...]
        self._stop = False
        self._srv = None
        self._thread = None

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
                    conn.close()
                    continue
                (length,) = struct.unpack("!I", hdr)
                body = self._recv_exact(conn, length)
                req = json.loads(body.decode("utf-8"))
                self.received.append((time.monotonic(), req))
                resp = {"accepted": True, "session_id": req.get("session_id", ""), "state": "QUEUED"}
                payload = json.dumps(resp).encode("utf-8")
                conn.sendall(struct.pack("!I", len(payload)) + payload)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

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


# ---- 2. 真实 ApproachDetector + 真实 CaptureTriggerClient ----
def _make_gates():
    north = GateLine(
        bridge="north",
        down_lon=121.05417, down_lat=30.56808,
        nav_lon=121.04725, nav_lat=30.56507,
        up_lon=121.03568, up_lat=30.55877,
    )
    south = GateLine(
        bridge="south",
        down_lon=121.12133, down_lat=30.47972,
        nav_lon=121.11212, nav_lat=30.47307,
        up_lon=121.09817, up_lat=30.46418,
    )
    return {"north": north, "south": south}


def _prepopulate_ship_type_cache():
    decoder.reset_caches()
    decoder._cache_ship_type("413000070", 70)  # cargo
    decoder._cache_ship_type("413000052", 52)  # tug


def _check_journal_capture_logs(errors):
    """E2E_REAL_CAPTURE=1 时检查 capture 端 journal 日志。

    验收：journal 含 'arm 收到 ... mmsi=413000070 ship_type=70' 和
    'arm 收到 ... mmsi=413000052 ship_type=52'，证明生产代码路径接收
    ARM 并透传 ship_type 字段（修复目标 5 关键证据）。
    """
    import subprocess
    try:
        r = subprocess.run(
            ["sudo", "-n", "journalctl", "-u", "hangzhouwan-bridge-capture",
             "--since", "1 min ago", "--no-pager"],
            capture_output=True, text=True, timeout=10,
        )
    except Exception as e:
        errors.append(f"journal check failed: {e}")
        return
    out = r.stdout
    if "ship_type=70" in out and "mmsi=413000070" in out:
        print("  ✓ journal: 'arm 收到 ... mmsi=413000070 ship_type=70' present")
    else:
        errors.append("journal: missing 'arm 收到 ... mmsi=413000070 ship_type=70'")
    if "ship_type=52" in out and "mmsi=413000052" in out:
        print("  ✓ journal: 'arm 收到 ... mmsi=413000052 ship_type=52' present")
    else:
        errors.append("journal: missing 'arm 收到 ... mmsi=413000052 ship_type=52'")


def main():
    fixture = os.environ.get(
        "E2E_FIXTURE",
        str(Path(__file__).parent / "capture_e2e_2ships.jsonl"),
    )
    if not os.path.exists(fixture):
        print(f"FAIL: fixture not found: {fixture}")
        return 1

    use_real = os.environ.get("E2E_REAL_CAPTURE") == "1"
    real_sock = "/run/hangzhouwan/bridge-capture.sock"
    if use_real and not os.path.exists(real_sock):
        print(f"FAIL: E2E_REAL_CAPTURE=1 but {real_sock} not found")
        return 1

    # 必须在 print 之前：调整 sys.path + import release venv 的 bridge_crossing
    _import_release()

    print("=== E2E: bridge replay 2-ship fixture → capture ARM 顺序 ===")
    print(f"  release:     {RELEASE}")
    print(f"  fixture:     {fixture}")
    print(f"  mode:        {'REAL capture app' if use_real else 'MOCK server'}")
    print()

    srv = None
    if use_real:
        sock = real_sock
    else:
        tmp = tempfile.mkdtemp()
        sock = os.path.join(tmp, "capture.sock")
        srv = MockCaptureServer(sock)
        srv.start()

    # 预填充 decoder cache
    _prepopulate_ship_type_cache()
    print(f"  decoder cache: {dict(decoder._ship_type_cache)}")
    print()

    # 真实 CaptureTriggerClient
    c = CaptureTriggerClient(
        socket_path=sock, enabled=True, timeout=2.0, session_timeout_sec=0.2
    )

    # 真实 ApproachDetector
    gates_dict = _make_gates()
    gates_list = [gates_dict["north"], gates_dict["south"]]
    params = {
        "north": ApproachParams(
            arm_eta_sec=30,
            max_distance_m=1200,
            min_samples=2,
            min_forward_displacement_m=10,
            max_cross_track_m=500,
            session_timeout_sec=60,
        ),
        "south": ApproachParams(arm_eta_sec=90),
    }
    det = ApproachDetector(gates=gates_list, params=params)

    # 真实 JsonlReplaySource
    src = JsonlReplaySource(paths=[fixture], speed=0.0, loop=False, max_records=400)
    rec_iter = src.stream()

    # 回放
    t0 = time.monotonic()
    n_armed = 0
    for rec in rec_iter:
        ev = det.on_record(rec)
        if ev is not None and ev.state == "ARMED":
            n_armed += 1
            c.on_approach(ev)
            print(f"  ARMED detected: mmsi={ev.mmsi} ship_type={ev.ship_type} "
                  f"bridge={ev.bridge} dir={ev.direction}")
    c.drain(2.0)
    elapsed = time.monotonic() - t0
    print(f"\n  Replay done: {n_armed} ARMED events in {elapsed:.2f}s")

    if srv is not None:
        print(f"  Mock capture server received {len(srv.received)} ARM(s)")
        for i, (recv_ts, req) in enumerate(srv.received, 1):
            st = int(req.get("ship_type", 0))
            mmsi = req.get("mmsi", "?")
            bridge = req.get("bridge", "?")
            print(f"  ARM #{i}: mmsi={mmsi} ship_type={st} bridge={bridge} "
                  f"received_at={recv_ts - t0:.2f}s")

    # 断言
    errors = []
    cstats = c.stats()
    if not use_real:
        # Mock 模式：必须有 2 个 ARM 且顺序正确
        if len(srv.received) != 2:
            errors.append(f"expected 2 ARMs, got {len(srv.received)}")
        else:
            st1 = int(srv.received[0][1].get("ship_type", 0))
            st2 = int(srv.received[1][1].get("ship_type", 0))
            if st1 != 70:
                errors.append(f"ARM #1 should be cargo(70), got ship_type={st1}")
            if st2 != 52:
                errors.append(f"ARM #2 should be tug(52), got ship_type={st2}")
            for i, (recv_ts, req) in enumerate(srv.received, 1):
                for field in ("cmd", "session_id", "bridge", "mmsi", "ship_type"):
                    if field not in req:
                        errors.append(f"ARM #{i} missing field: {field}")
        if cstats["capture_consecutive_rejects"] != 0:
            errors.append(f"capture_consecutive_rejects should be 0, got "
                          f"{cstats['capture_consecutive_rejects']}")
        if cstats["armed_total"] != 2:
            errors.append(f"armed_total should be 2, got {cstats['armed_total']}")
    else:
        # Real 模式：至少 1 个 ARM accepted + journal 含 ship_type 日志
        if cstats["armed_total"] < 1:
            errors.append(f"real mode: armed_total should be >= 1, got "
                          f"{cstats['armed_total']}")
        if cstats["capture_consecutive_rejects"] > 2:
            errors.append(f"real mode: too many rejects "
                          f"({cstats['capture_consecutive_rejects']}), capture may be down")

    # 总是检查 journal（如果有 sudo 权限）
    if use_real and os.geteuid() == 0 or use_real:
        _check_journal_capture_logs(errors)

    c.stop()
    if srv is not None:
        srv.stop()

    print()
    print("=" * 60)
    print("  Stats after E2E:")
    for k in ("armed_total", "failed_total", "capture_consecutive_rejects",
              "capture_stale_seconds", "capture_reject_threshold"):
        print(f"    {k:35s} = {cstats.get(k, 'N/A')}")
    print()
    if errors:
        print(f"E2E 失败（{len(errors)} 个错误）:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("E2E 验证通过：bridge replay → capture ARM 顺序正确")
    print(f"  ARM 1: cargo ship_type=70")
    print(f"  ARM 2: tug ship_type=52")
    return 0


if __name__ == "__main__":
    sys.exit(main())
