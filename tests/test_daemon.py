# -*- coding: utf-8 -*-
"""daemon.py 端到端测试 (使用 stub source)。"""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.config import (
    BridgeCrossingConfig, AlertsConfig, ControlConfig, DaemonConfig,
    MqttConfig, GateConfig, StorageConfig, BridgeConfig,
)
from bridge_crossing.daemon import DaemonContext
from bridge_crossing.gate import GateLine
from bridge_crossing.models import AisRecord
from bridge_crossing.sources import StubAisSource


def _make_config(control_path, output_dir, alerts_dir, source_records):
    cfg = BridgeCrossingConfig(
        environment="test",
        log_level="WARNING",
        mqtt=MqttConfig(host="127.0.0.1", port=1, client_id="t", username="", password=""),
        gate=GateConfig(),
        storage=StorageConfig(output_dir=output_dir, flush_every=1),
        bridges={
            "north": BridgeConfig(
                name="north",
                down=[121.05417, 30.56808],
                nav=[121.04725, 30.56507],
                up=[121.03568, 30.55877],
            ),
        },
        source_kind="stub",
        alerts=AlertsConfig(output_dir=alerts_dir),
        control=ControlConfig(socket_path=control_path),
        daemon=DaemonConfig(stats_log_interval_sec=1, event_log_every=1),
    )
    return cfg


def _traverse(gate, mmsi, n=15):
    recs = []
    ts = int(time.time() * 1000)
    for i in range(n):
        f = i / (n - 1)
        recs.append(AisRecord(
            mmsi=mmsi,
            lon=gate.down_lon + (gate.up_lon - gate.down_lon) * f,
            lat=gate.down_lat + (gate.up_lat - gate.down_lat) * f,
            ais_timestamp=ts + i * 1000,
            source_topic="test",
        ))
    return recs


def test_daemon_e2e():
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "bridge.sock")
        events_dir = os.path.join(tmp, "events")
        alerts_dir = os.path.join(tmp, "alerts")
        os.makedirs(events_dir); os.makedirs(alerts_dir)
        gate = GateLine(
            bridge="north",
            down_lon=121.05417, down_lat=30.56808,
            nav_lon=121.04725,  nav_lat=30.56507,
            up_lon=121.03568,   up_lat=30.55877,
        )
        recs = _traverse(gate, "9001", n=15)
        cfg = _make_config(sock, events_dir, alerts_dir, recs)
        # 注入 stub source
        ctx = DaemonContext(cfg)
        from bridge_crossing.service import BridgeCrossingService
        from bridge_crossing.persistence import JsonlRollingStore
        from bridge_crossing.stats import EventStats
        from bridge_crossing.store_alerts import AlertStore
        from bridge_crossing.control import ControlServer

        ctx.stats = EventStats()
        ctx.alerts = AlertStore(output_dir=alerts_dir) if cfg.alerts.enabled else None
        ctx.control = ControlServer(sock)
        ctx._bind_control_handlers()
        ctx.control.start()
        ctx.store = JsonlRollingStore(output_dir=events_dir, flush_every=1)
        ctx.service = BridgeCrossingService(
            cfg, ctx.store,
            source=StubAisSource(records=recs),
            on_event=ctx._on_event,
            on_source_status=ctx._on_source_status,
        )
        # 后台跑
        t = threading.Thread(target=ctx.service._run, daemon=True)
        t.start()
        time.sleep(2.0)
        ctx.request_stop()
        t.join(timeout=3.0)
        ctx.control.stop()
        ctx.store.close()
        if ctx.alerts: ctx.alerts.close()

        # 验证
        assert ctx.stats.total() == 1
        snap = ctx.stats.snapshot()
        assert snap["by_bridge"].get("north") == 1
        assert snap["by_direction"].get("upstream") == 1
        # events JSONL
        jsonl_files = [f for f in os.listdir(events_dir) if f.endswith(".jsonl")]
        assert jsonl_files
        with open(os.path.join(events_dir, jsonl_files[0])) as f:
            lines = f.readlines()
        assert len(lines) == 1
        obj = __import__("json").loads(lines[0])
        assert obj["mmsi"] == "9001" and obj["bridge"] == "north"
        # alerts JSONL
        alert_files = [f for f in os.listdir(alerts_dir) if f.endswith(".jsonl")]
        assert alert_files
        with open(os.path.join(alerts_dir, alert_files[0])) as f:
            lines = f.readlines()
        assert len(lines) == 1
        a = __import__("json").loads(lines[0])
        assert a["kind"] == "crossing" and a["extra"]["mmsi"] == "9001"


def test_daemon_control_socket_ping():
    """daemon 启动后 control socket 能响应 ping。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "bridge.sock")
        cfg = _make_config(sock, os.path.join(tmp, "e"), os.path.join(tmp, "a"), [])
        from bridge_crossing.control import ControlServer, ControlClient
        srv = ControlServer(sock)
        srv.set_handler("ping", lambda r: {"pong": True, "ts_ms": int(time.time() * 1000)})
        srv.start()
        try:
            r = ControlClient(sock).call("ping")
            assert r["pong"] is True
        finally:
            srv.stop()


def _approach_recs(gate, mmsi, n=80):
    """沿轴趋近并过孔的轨迹（speed 与位移一致），供 daemon approach 测试。"""
    from bridge_crossing.approach import KNOTS_TO_MPS
    from bridge_crossing.geo import _m_per_deg_lon, _M_PER_DEG_LAT
    speed = 10.0
    vel = speed * KNOTS_TO_MPS
    start_along = gate.nav_along - 700
    ts0 = int(time.time() * 1000)
    recs = []
    for i in range(n):
        along = start_along + vel * (i * 3)
        mx = gate.axis_dx * along
        my = gate.axis_dy * along
        lon = gate.down_lon + mx / _m_per_deg_lon(gate.down_lat)
        lat = gate.down_lat + my / _M_PER_DEG_LAT
        recs.append(AisRecord(mmsi=mmsi, lon=lon, lat=lat, speed=speed, course=0.0,
                              ais_timestamp=ts0 + i * 3000, source_topic="test"))
    return recs


def test_daemon_approach_wiring():
    """service on_approach 回调 + control approach 命令端到端。"""
    with tempfile.TemporaryDirectory() as tmp:
        sock = os.path.join(tmp, "bridge.sock")
        events_dir = os.path.join(tmp, "events")
        alerts_dir = os.path.join(tmp, "alerts")
        os.makedirs(events_dir); os.makedirs(alerts_dir)
        gate = GateLine(
            bridge="north",
            down_lon=121.05417, down_lat=30.56808,
            nav_lon=121.04725,  nav_lat=30.56507,
            up_lon=121.03568,   up_lat=30.55877,
            range_along_axis_m=2000.0,
        )
        recs = _approach_recs(gate, "9101", n=80)
        cfg = _make_config(sock, events_dir, alerts_dir, recs)
        cfg.approach.enabled = True
        from bridge_crossing.service import BridgeCrossingService
        from bridge_crossing.persistence import JsonlRollingStore
        from bridge_crossing.stats import EventStats
        from bridge_crossing.store_alerts import AlertStore
        from bridge_crossing.control import ControlServer, ControlClient
        ctx = DaemonContext(cfg)
        ctx.stats = EventStats()
        ctx.alerts = AlertStore(output_dir=alerts_dir)
        ctx.control = ControlServer(sock)
        ctx._bind_control_handlers()
        ctx.control.start()
        ctx.store = JsonlRollingStore(output_dir=events_dir, flush_every=1)
        ctx.service = BridgeCrossingService(
            cfg, ctx.store,
            source=StubAisSource(records=recs),
            on_event=ctx._on_event,
            on_source_status=ctx._on_source_status,
            on_approach=ctx._on_approach,
        )
        t = threading.Thread(target=ctx.service._run, daemon=True)
        t.start()
        time.sleep(2.0)
        ctx.request_stop()
        t.join(timeout=3.0)
        # approach 回调已触发
        assert ctx._approach_total == 1, f"approach_total={ctx._approach_total}"
        assert ctx.service.approach_count == 1
        # control 命令可查
        r = ControlClient(sock).call("approach", n=10)
        assert r["total"] == 1
        assert r["recent"][0]["mmsi"] == "9101"
        assert r["recent"][0]["bridge"] == "north"
        ctx.control.stop()
        ctx.store.close()
        ctx.alerts.close()
