# -*- coding: utf-8 -*-
"""检测器状态机测试。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.config import DEFAULT_BRIDGES
from bridge_crossing.detector import CrossingDetector
from bridge_crossing.gate import GateLine
from bridge_crossing.models import AisRecord
from bridge_crossing.persistence import InMemoryCrossingStore


def _gates():
    return [
        GateLine(
            bridge="north",
            down_lon=121.05417, down_lat=30.56808,
            nav_lon=121.04725,  nav_lat=30.56507,
            up_lon=121.03568,   up_lat=30.55877,
        ),
        GateLine(
            bridge="south",
            down_lon=121.12133, down_lat=30.47972,
            nav_lon=121.11212,  nav_lat=30.47307,
            up_lon=121.09817,   up_lat=30.46418,
        ),
    ]


def _traverse(gate, mmsi, direction="upstream", n=20, step_sec=2):
    """生成直线穿越轨迹。"""
    if direction == "upstream":
        a_lon, a_lat = gate.down_lon, gate.down_lat
        b_lon, b_lat = gate.up_lon, gate.up_lat
    else:
        a_lon, a_lat = gate.up_lon, gate.up_lat
        b_lon, b_lat = gate.down_lon, gate.down_lat
    ts = int(time.time() * 1000)
    out = []
    for i in range(n):
        f = i / (n - 1)
        out.append(AisRecord(
            mmsi=mmsi,
            lon=a_lon + (b_lon - a_lon) * f,
            lat=a_lat + (b_lat - a_lat) * f,
            speed=10.0, course=180.0,
            ais_timestamp=ts + i * step_sec * 1000,
            source_topic="test",
        ))
    return out


def test_upstream_north():
    gates = _gates()
    det = CrossingDetector(gates=gates, min_crossing_interval_sec=5, min_displacement_m=10)
    north = next(g for g in gates if g.bridge == "north")
    recs = _traverse(north, "1001", direction="upstream", n=20, step_sec=2)
    events = [det.on_record(r) for r in recs]
    events = [e for e in events if e is not None]
    assert len(events) == 1
    e = events[0]
    assert e.bridge == "north"
    assert e.direction == "upstream"
    assert e.mmsi == "1001"


def test_downstream_south():
    gates = _gates()
    det = CrossingDetector(gates=gates, min_crossing_interval_sec=5, min_displacement_m=10)
    south = next(g for g in gates if g.bridge == "south")
    recs = _traverse(south, "2002", direction="downstream", n=20, step_sec=2)
    events = [det.on_record(r) for r in recs]
    events = [e for e in events if e is not None]
    assert len(events) == 1
    e = events[0]
    assert e.bridge == "south"
    assert e.direction == "downstream"


def test_far_ship_no_event():
    gates = _gates()
    det = CrossingDetector(gates=gates)
    # 上海外滩
    rec = AisRecord(mmsi="9999", lon=121.4905, lat=31.2363)
    assert det.on_record(rec) is None


def test_min_interval_blocks_repeat():
    gates = _gates()
    det = CrossingDetector(gates=gates, min_crossing_interval_sec=60, min_displacement_m=0)
    north = next(g for g in gates if g.bridge == "north")
    recs1 = _traverse(north, "3001", direction="upstream", n=20, step_sec=1)
    recs2 = _traverse(north, "3001", direction="downstream", n=20, step_sec=1)
    events = [det.on_record(r) for r in recs1 + recs2]
    events = [e for e in events if e is not None]
    # 因为 min_crossing_interval_sec=60, 第二次跨应该被抑制
    assert len(events) == 1


def test_min_displacement_blocks_repeat():
    gates = _gates()
    det = CrossingDetector(gates=gates, min_crossing_interval_sec=0, min_displacement_m=100000)
    north = next(g for g in gates if g.bridge == "north")
    recs = _traverse(north, "4001", direction="upstream", n=20, step_sec=2)
    events = [det.on_record(r) for r in recs]
    events = [e for e in events if e is not None]
    assert events == []


def test_state_isolation_between_bridges():
    """同一 MMSI 跨两座桥时各自产出独立事件。"""
    gates = _gates()
    det = CrossingDetector(gates=gates, min_crossing_interval_sec=5, min_displacement_m=10)
    north = next(g for g in gates if g.bridge == "north")
    south = next(g for g in gates if g.bridge == "south")
    recs = (
        _traverse(north, "5000", direction="upstream", n=15, step_sec=2)
        + _traverse(south, "5000", direction="downstream", n=15, step_sec=2)
    )
    events = [det.on_record(r) for r in recs]
    events = [e for e in events if e is not None]
    bridges_hit = {e.bridge for e in events}
    assert bridges_hit == {"north", "south"}


def test_dedupe_in_store():
    gates = _gates()
    det = CrossingDetector(gates=gates, min_crossing_interval_sec=0, min_displacement_m=0)
    north = next(g for g in gates if g.bridge == "north")
    recs = _traverse(north, "6000", direction="upstream", n=20, step_sec=2)
    store = InMemoryCrossingStore()
    written = 0
    for r in recs:
        e = det.on_record(r)
        if e and store.write(e):
            written += 1
    assert written == 1
    # 再次写同一事件应被去重
    e = det.on_record(recs[-1])
    if e:
        assert store.write(e) is False
