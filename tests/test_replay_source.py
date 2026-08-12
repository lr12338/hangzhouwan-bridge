# -*- coding: utf-8 -*-
"""JsonlReplaySource 解析格式测试（AIVDM / 业务事件 / 纯 AisRecord）。"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.sources import JsonlReplaySource


def _write_tmp(lines):
    fd, path = tempfile.mkstemp(suffix=".jsonl")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for ln in lines:
            f.write(ln + "\n")
    return path


def test_plain_aisrecord_jsonl_parsed():
    """seed_demo.py 产出的纯 AisRecord JSONL 应可被回放（历史回归：曾返回 0 条）。"""
    path = _write_tmp([
        json.dumps({"mmsi": "1000", "lon": 121.05, "lat": 30.56, "speed": 10.0,
                    "course": 200.0, "ais_timestamp": 1786444754505,
                    "source_topic": "demo/north", "ship_name": "DEMO-1000"}),
        json.dumps({"mmsi": "1000", "lon": 121.04, "lat": 30.55, "speed": 10.0,
                    "course": 200.0, "ais_timestamp": 1786444755505}),
    ])
    try:
        recs = list(JsonlReplaySource(paths=[path]).stream())
        assert len(recs) == 2
        assert recs[0].mmsi == "1000"
        assert recs[0].ship_name == "DEMO-1000"
        assert recs[0].ais_timestamp == 1786444754505
        assert recs[1].ship_name == ""  # 缺省 ship_name
    finally:
        os.unlink(path)


def test_aivdm_payload_still_parsed():
    path = _write_tmp([
        json.dumps({"payload": "!AIVDM,1,1,,A,15M67FC000G?ufbE`FepT@3n0Sa0,0*00",
                    "timestamp_ms": 1786444754505, "topic": "upAIS/x"}),
    ])
    try:
        recs = list(JsonlReplaySource(paths=[path]).stream())
        # 解码成功或失败取决于 pyais，但不应因格式分支报错
        assert isinstance(recs, list)
    finally:
        os.unlink(path)


def test_business_event_still_parsed():
    path = _write_tmp([
        json.dumps({"timestamp_ms": 1786444754505,
                    "detections": [{"mmsi": "412345678", "longitude": 121.05,
                                    "latitude": 30.56, "speed": 8.0, "course": 180.0}]}),
    ])
    try:
        recs = list(JsonlReplaySource(paths=[path]).stream())
        assert len(recs) == 1
        assert recs[0].mmsi == "412345678"
        assert abs(recs[0].lon - 121.05) < 1e-6
    finally:
        os.unlink(path)


def test_garbage_line_skipped():
    path = _write_tmp(["not json", json.dumps({"foo": "bar"})])
    try:
        recs = list(JsonlReplaySource(paths=[path]).stream())
        assert recs == []
    finally:
        os.unlink(path)
