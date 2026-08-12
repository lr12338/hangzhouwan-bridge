# -*- coding: utf-8 -*-
"""AIS 消息解码：pyais 主路径 + 6-bit 后备实现。

支持类型 1/2/3 (位置报告) 和 18 (标准位置报告)。
"""
from __future__ import annotations

import re
from typing import Optional, Dict, List, Tuple


# 追加在 AIVDM 句末的时间戳后缀：*<10位数字>
_TS_SUFFIX_RE = re.compile(r"\*(\d{10})$")


def _decode_6bit(text: str) -> List[int]:
    bits: List[int] = []
    for c in text:
        v = ord(c)
        if v < 88:
            val = v - 48
        else:
            val = v - 56
        val &= 0x3F
        for i in range(6):
            bits.append((val >> (5 - i)) & 1)
    return bits


def _bits_to_uint(bits: List[int], start: int, length: int) -> int:
    val = 0
    for i in range(length):
        val = (val << 1) | bits[start + i]
    return val


def _bits_to_int(bits: List[int], start: int, length: int) -> int:
    val = _bits_to_uint(bits, start, length)
    if val & (1 << (length - 1)):
        val -= (1 << length)
    return val


def _parse_payload(payload: str) -> Optional[List[str]]:
    """从 AIVDM/AIVDO 句中提取 6-bit 编码载荷。"""
    payload = (payload or "").strip()
    if not payload:
        return None
    # 去掉可选的 *<ts> 后缀
    payload = _TS_SUFFIX_RE.sub("", payload)
    # 拆分逗号
    parts = payload.split(",")
    if len(parts) < 6:
        return None
    # 第 6 个字段是 6-bit 编码的负载
    if parts[0] not in ("!AIVDM", "!AIVDO"):
        return None
    return [parts[5]]


def _extract_timestamp(payload: str) -> int:
    m = _TS_SUFFIX_RE.search(payload or "")
    if m:
        try:
            return int(m.group(1)) * 1000
        except Exception:
            return 0
    return 0


def _try_pyais(payload: str) -> Optional[Dict]:
    try:
        from pyais import decode  # type: ignore
    except Exception:
        return None
    try:
        msg = decode(payload)
    except Exception:
        return None
    if not msg:
        return None
    # pyais>=2: NMEAMessage 对象列表
    if isinstance(msg, list):
        msg = msg[0] if msg else None
    if msg is None:
        return None
    d = getattr(msg, "asdict", None)
    if not d:
        return None
    try:
        data = d()
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    lon = data.get("lon")
    lat = data.get("lat")
    if lon is None or lat is None:
        return None
    mmsi = data.get("mmsi")
    return {
        "msg_type": int(data.get("msg_type") or 0),
        "mmsi": str(mmsi) if mmsi is not None else "",
        "lon": float(lon),
        "lat": float(lat),
        "speed": float(data.get("speed") or 0.0),
        "course": float(data.get("course") or 0.0),
        "heading": int(data.get("heading") or 511),
        "ship_name": str(data.get("shipname") or ""),
    }


def _decode_json(payload: bytes) -> Optional[Dict]:
    """JSON 格式 (hifleet 自定义)：
        {
          "shipName": "...",
          "time": "2026-08-12 11:00:53",
          "mmsi": 413966366,
          "longitude": 121.549...,
          "latitude": 31.335...,
          "course": 206.5,
          "heading": 511,
          "speed": 0.0,
          "companyId": ""
        }
    """
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = payload.decode("utf-8", errors="ignore")
        except Exception:
            return None
    if not payload or payload[0] not in "{[":
        return None
    import json as _json
    try:
        obj = _json.loads(payload)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    mmsi = obj.get("mmsi")
    lon = obj.get("longitude")
    lat = obj.get("latitude")
    if mmsi is None or lon is None or lat is None:
        return None
    # 时间戳：time 形如 "2026-08-12 11:00:53"
    ts_ms = 0
    t = obj.get("time")
    if t:
        try:
            from datetime import datetime
            ts_ms = int(datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
                        .replace(tzinfo=__import__("datetime").timezone.utc)
                        .timestamp() * 1000)
        except Exception:
            ts_ms = 0
    try:
        return {
            "msg_type": 0,  # 非标准 AIS
            "mmsi": str(mmsi),
            "lon": float(lon),
            "lat": float(lat),
            "speed": float(obj.get("speed") or 0.0),
            "course": float(obj.get("course") or 0.0),
            "heading": int(obj.get("heading") or 511),
            "ship_name": str(obj.get("shipName") or ""),
            "ais_timestamp": ts_ms,
        }
    except Exception:
        return None


def _decode_fallback(payload: str) -> Optional[Dict]:
    parts = _parse_payload(payload)
    if not parts:
        return None
    try:
        bits = _decode_6bit(parts[0])
    except Exception:
        return None
    if len(bits) < 168:
        return None
    msg_type = _bits_to_uint(bits, 0, 6)
    if msg_type not in (1, 2, 3, 18):
        return None
    mmsi = _bits_to_uint(bits, 8, 30)
    lon_raw = _bits_to_int(bits, 61, 28)
    lat_raw = _bits_to_int(bits, 89, 27)
    if lon_raw == 0x6791AC0 or lat_raw == 0x3412140:
        return None
    lon = lon_raw / 600000.0
    lat = lat_raw / 600000.0
    speed_raw = _bits_to_uint(bits, 50, 10)
    course_raw = _bits_to_uint(bits, 116, 12)
    heading_raw = _bits_to_uint(bits, 128, 9) if msg_type in (1, 2, 3) else 511
    speed = speed_raw / 10.0 if msg_type in (1, 2, 3) else 0.0
    course = course_raw / 10.0
    return {
        "msg_type": msg_type,
        "mmsi": str(mmsi),
        "lon": lon,
        "lat": lat,
        "speed": speed,
        "course": course,
        "heading": heading_raw,
        "ship_name": "",
    }


def decode_payload(payload) -> Optional[Dict]:
    """解码单条 AIS 消息。

    支持三种输入/格式：
      1) bytes 形式的 JSON (hifleet 自定义) — 优先尝试
      2) str 形式的 AIVDM/AIVDO 句子 (pyais 主路径)
      3) str 形式的 AIVDM/AIVDO 句子 (6-bit 后备)

    返回 dict (含 mmsi/lon/lat/speed/course/heading/ship_name/ais_timestamp) 或 None。
    """
    if payload is None:
        return None
    # 1) 尝试 JSON
    out = _decode_json(payload)
    if out is not None:
        return out
    if not isinstance(payload, str):
        try:
            payload = payload.decode("utf-8", errors="ignore")
        except Exception:
            return None
    if not payload:
        return None
    # 2) pyais
    out = _try_pyais(payload)
    # 3) fallback
    if out is None:
        out = _decode_fallback(payload)
    if out is None:
        return None
    out["ais_timestamp"] = _extract_timestamp(payload)
    return out
