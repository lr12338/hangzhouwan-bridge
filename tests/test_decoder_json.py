# -*- coding: utf-8 -*-
"""JSON AIS decoder 测试。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.decoder import decode_payload


def test_decode_json_bytes():
    raw = b'{"shipName":"\xe6\xb2\xaa\xe7\x8e\xaf\xe8\xb4\xa740","time":"2026-08-12 11:00:02","mmsi":413764071,"longitude":121.078495,"latitude":31.015011666666666,"course":283.0,"heading":283.0,"speed":0.1,"companyId":""}'
    out = decode_payload(raw)
    assert out is not None
    assert out["mmsi"] == "413764071"
    assert abs(out["lon"] - 121.078495) < 1e-6
    assert abs(out["lat"] - 31.015011666666666) < 1e-6
    assert out["course"] == 283.0
    assert out["heading"] == 283
    assert out["ship_name"] == "沪环货40"
    assert out["ais_timestamp"] > 0  # 解析了 time


def test_decode_json_string():
    s = '{"mmsi":123456789,"longitude":121.5,"latitude":30.5,"speed":5.0,"course":180.0,"heading":90,"shipName":"test"}'
    out = decode_payload(s)
    assert out is not None
    assert out["mmsi"] == "123456789"
    assert out["lon"] == 121.5
    assert out["lat"] == 30.5


def test_decode_json_missing_position():
    s = '{"mmsi":123456789,"shipName":"no_pos"}'
    out = decode_payload(s)
    assert out is None


def test_decode_malformed():
    assert decode_payload(b"AAABBBBC") is None
    assert decode_payload(b"AIVDO-120") is None
    assert decode_payload(b"not json") is None
    assert decode_payload("") is None
    assert decode_payload(None) is None


def test_decode_aivdm_still_works():
    msg = "!AIVDM,1,1,,A,15MwkT7P00Dqof3FwwQbWt7L0F8S,0*3E"
    out = decode_payload(msg)
    assert out is not None
    assert out["mmsi"] == "366998416"
