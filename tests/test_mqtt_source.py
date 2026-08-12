# -*- coding: utf-8 -*-
"""MQTT 数据源测试 (使用 paho-mqtt 自带 mock broker 如不可用则跳过)。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.sources import StubAisSource
from bridge_crossing.detector import CrossingDetector
from bridge_crossing.gate import GateLine
from bridge_crossing.models import AisRecord
from bridge_crossing.persistence import InMemoryCrossingStore


def test_stub_source_feeds_detector():
    """用 Stub 源验证 source→detector→store 通路。"""
    gate = GateLine(
        bridge="north",
        down_lon=121.05417, down_lat=30.56808,
        nav_lon=121.04725,  nav_lat=30.56507,
        up_lon=121.03568,   up_lat=30.55877,
    )
    recs = []
    ts = int(time.time() * 1000)
    for i in range(15):
        f = i / 14
        recs.append(AisRecord(
            mmsi="7777",
            lon=gate.down_lon + (gate.up_lon - gate.down_lon) * f,
            lat=gate.down_lat + (gate.up_lat - gate.down_lat) * f,
            ais_timestamp=ts + i * 2000,
            source_topic="stub",
        ))
    src = StubAisSource(records=recs)
    det = CrossingDetector(gates=[gate], min_crossing_interval_sec=5, min_displacement_m=10)
    store = InMemoryCrossingStore()
    for r in src.stream():
        ev = det.on_record(r)
        if ev:
            store.write(ev)
    assert len(store.events) == 1
    assert store.events[0].direction == "upstream"


def test_mqtt_source_constructs_without_broker():
    """仅验证 MqttAisSource 在没有 broker 时不抛异常构造错误。"""
    from bridge_crossing.sources import MqttAisSource
    src = MqttAisSource(
        host="127.0.0.1", port=1,  # 不可达端口
        client_id="test-bridge", topics=["upAIS/#"],
    )
    # 构造成功即视为通过
    assert src.host == "127.0.0.1"
    # stream 不会抛错，但会在内部重试；显式 stop 退出
    gen = src.stream()
    src.stop()
    try:
        # 立即关闭生成器
        next(gen)
    except (StopIteration, Exception):
        pass
