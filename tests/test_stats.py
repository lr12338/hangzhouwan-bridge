# -*- coding: utf-8 -*-
"""EventStats 单元测试。"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.models import CrossingEvent
from bridge_crossing.stats import EventStats


def _ev(mmsi, name="", bridge="north", direction="upstream", ts=None):
    ts = ts or int(time.time() * 1000)
    return CrossingEvent.new(
        mmsi=str(mmsi), ship_name=name, bridge=bridge, direction=direction,
        entry_ts_ms=ts, nav_hole_ts_ms=ts,
        entry_point=(0, 0), nav_hole_point=(0, 0),
        lon=121, lat=30, course=180, speed=10, source_topic="t",
    )


def test_record_and_snapshot():
    s = EventStats()
    for i in range(5):
        s.record_event(_ev(1000, "shipA", "north", "upstream"))
    for i in range(3):
        s.record_event(_ev(2000, "shipB", "south", "downstream"))
    snap = s.snapshot()
    assert snap["events_total"] == 8
    assert snap["by_bridge"]["north"] == 5
    assert snap["by_bridge"]["south"] == 3
    assert snap["by_direction"]["upstream"] == 5
    assert snap["by_direction"]["downstream"] == 3
    assert snap["by_bridge_direction"]["north/upstream"] == 5
    assert snap["events_recent_kept"] == 8
    assert snap["tracked_mmsi"] == 2


def test_top_ships_ordering():
    s = EventStats()
    for _ in range(5):
        s.record_event(_ev(1000, "shipA"))
    for _ in range(2):
        s.record_event(_ev(2000, "shipB"))
    s.record_event(_ev(3000, "shipC"))
    top = s.top_ships(3)
    assert top[0]["mmsi"] == "1000" and top[0]["count"] == 5
    assert top[1]["mmsi"] == "2000" and top[1]["count"] == 2
    assert top[2]["mmsi"] == "3000" and top[2]["count"] == 1


def test_hourly_rolling():
    s = EventStats(hourly_capacity=3)
    now = int(time.time() * 1000)
    for h in range(5):
        s.record_event(_ev(1000, ts=now - h * 3600 * 1000))
    buckets = s.hourly_buckets(10)
    # 容量 3 限
    assert len(buckets) <= 3
    assert sum(b["count"] for b in buckets) == 3  # capacity=3, 5 spread across 5 hours, 2 oldest dropped


def test_recent_events_capacity():
    s = EventStats(recent_capacity=5)
    for i in range(10):
        s.record_event(_ev(i, name=f"ship{i}"))
    recent = s.recent_events(100)
    assert len(recent) == 5
    # 最近插入的最后
    assert recent[-1]["ship_name"] == "ship9"


def test_events_for_mmsi():
    s = EventStats()
    s.record_event(_ev(1000, "shipA", "north", "upstream"))
    s.record_event(_ev(1000, "shipA", "south", "downstream"))
    s.record_event(_ev(2000, "shipB"))
    items = s.events_for_mmsi("1000")
    assert len(items) == 2
    assert items[0]["bridge"] == "north"
    assert items[1]["bridge"] == "south"
    assert s.events_for_mmsi("9999") == []


def test_concurrent_record():
    s = EventStats()
    N = 1000

    def worker():
        for i in range(N // 4):
            s.record_event(_ev(i, "shipA"))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert s.total() == N
    snap = s.snapshot()
    assert snap["events_total"] == N
