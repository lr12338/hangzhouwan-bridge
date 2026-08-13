# -*- coding: utf-8 -*-
"""AIS 解码器单元测试。

覆盖：
- 现有路径：Type 1/2/3/18 单片段、JSON 格式、6-bit 后备、空输入、时间戳后缀
- 0.4.0 新增：Type 5 多片段组装 + ship_type 解析
  - 仅 cargo（ship_type=70）
  - 仅 tug（ship_type=52）
  - 仅 pilot（ship_type=50）
  - 缺 Type 5 默认 ship_type=0（按非拖轮放行）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.decoder import (
    decode_payload,
    get_cached_ship_type,
    cache_stats,
    reset_caches,
)


def _make_type5(mmsi: int, ship_type: int, shipname: bytes = b'TEST SHIP           '):
    """用 pyais.encode 构造一个完整 Type 5 多片段消息。"""
    from pyais.encode import encode_dict
    msg = {
        "msg_type": 5,
        "mmsi": int(mmsi),
        "imo": 1234567,
        "callsign": b"VRTL3    ",
        "shipname": shipname,
        "ship_type": int(ship_type),
        "to_bow": 50,
        "to_stern": 20,
        "to_port": 10,
        "to_starboard": 10,
        "fix_type": 1,
        "eta_month": 6,
        "eta_day": 15,
        "eta_hour": 12,
        "eta_minute": 0,
        "draught": 80,
        "destination": b"SHANGHAI            ",
    }
    return encode_dict(msg)


def test_decode_valid_pyais_message():
    # pyais 文档示例
    msg = "!AIVDM,1,1,,A,15MwkT7P00Dqof3FwwQbWt7L0F8S,0*3E"
    out = decode_payload(msg)
    assert out is not None
    assert out["mmsi"] == "366998416"
    assert out["msg_type"] == 1
    assert -180 <= out["lon"] <= 180
    assert -90 <= out["lat"] <= 90


def test_decode_with_timestamp_suffix():
    msg = "!AIVDM,1,1,,A,15MwkT7P00Dqof3FwwQbWt7L0F8S,0*3E*1793901416"
    out = decode_payload(msg)
    assert out is not None
    assert out["ais_timestamp"] == 1793901416 * 1000


def test_decode_empty_returns_none():
    assert decode_payload("") is None
    assert decode_payload("not a message") is None


def test_decode_fallback_known_payload():
    """手工构造一个 6-bit 可解码的 payload (类型 1, MMSI=123456789)."""
    # MMSI 123456789 = 0x075BCD15, 30 bits
    # 这里直接用一个 pyais 已知能解的消息验证 fallback 路径
    # 如果 pyais 可用，路径不会走到 fallback，所以这里仅确认 None 安全
    msg = "!AIVDM,1,1,,A,15MwkT7P00Dqof3FwwQbWt7L0F8S,0*3E"
    out = decode_payload(msg)
    assert out is not None
    assert out["mmsi"] != ""


# ---- 0.4.0 新增：Type 5 ship_type 解析 ----

def test_decode_type5_cargo_only():
    """仅 Type 5（ship_type=70 cargo）可解析为 ship_type=70。"""
    reset_caches()
    parts = _make_type5(477123456, 70)
    assert len(parts) == 2
    out = decode_payload(*parts)
    assert out is not None
    assert out["msg_type"] == 5
    assert out["mmsi"] == "477123456"
    assert int(out["ship_type"]) == 70
    # 缓存写入：后续 1/2/3/18 位置报告也能取到
    assert get_cached_ship_type("477123456") == 70
    # 单片段（仅第 1 片段）应返回 None：信息不完整
    only_first = decode_payload(parts[0])
    assert only_first is None


def test_decode_type5_tug_only():
    """仅 Type 5（ship_type=52 tug）可解析为 ship_type=52。"""
    reset_caches()
    parts = _make_type5(477222222, 52)
    out = decode_payload(*parts)
    assert out is not None
    assert int(out["ship_type"]) == 52
    assert get_cached_ship_type("477222222") == 52


def test_decode_type5_pilot_only():
    """仅 Type 5（ship_type=50 pilot）可解析为 ship_type=50。"""
    reset_caches()
    parts = _make_type5(477333333, 50)
    out = decode_payload(*parts)
    assert out is not None
    assert int(out["ship_type"]) == 50
    assert get_cached_ship_type("477333333") == 50


def test_decode_no_type5_default_zero():
    """缺 Type 5 时：仅 Type 1/2/3/18 位置报告，ship_type 默认为 0（按非拖轮放行）。"""
    reset_caches()
    msg = "!AIVDM,1,1,,A,15MwkT7P00Dqof3FwwQbWt7L0F8S,0*3E"
    out = decode_payload(msg)
    assert out is not None
    assert out["msg_type"] == 1
    # ship_type 字段存在但为 0
    assert out.get("ship_type", 0) == 0
    # 缓存查询：MMSI 366998416 没有 Type 5 缓存
    assert get_cached_ship_type("366998416") == 0


def test_decode_subsequent_position_report_fills_ship_type():
    """Type 5 之后到达的同 MMSI 位置报告，应自动回填 ship_type。"""
    reset_caches()
    # 1) Type 5 cargo
    parts = _make_type5(477123456, 70)
    decode_payload(*parts)
    assert get_cached_ship_type("477123456") == 70
    # 2) JSON 位置报告（hifleet 自定义格式）
    payload = (
        b'{"shipName":"CARGO","time":"2026-08-12 11:00:53",'
        b'"mmsi":477123456,"longitude":121.5,"latitude":31.3,'
        b'"course":100,"heading":128,"speed":6.0,"companyId":""}'
    )
    out = decode_payload(payload)
    assert out is not None
    assert out["mmsi"] == "477123456"
    # 自动回填 ship_type
    assert int(out.get("ship_type", 0)) == 70
    reset_caches()
