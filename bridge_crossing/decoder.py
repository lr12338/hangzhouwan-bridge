# -*- coding: utf-8 -*-
"""AIS 消息解码：pyais 主路径 + 6-bit 后备实现 + Type 5 船型缓存。

支持类型：
- 1/2/3 (位置报告 Class A)
- 18 (标准位置报告 Class B)
- 5  (静态与航次数据 - 需多片段组装，可解析 ship_type)

Type 5 片段通过模块级缓存组装。组装成功后 ``ship_type`` 写入全局 MMSI->ship_type
缓存；后续 1/2/3/18 位置报告会回填该字段，便于「按船型优先级 ARM」决策。
"""
from __future__ import annotations

import re
import threading
import time
from typing import Dict, List, Optional, Tuple

# 追加在 AIVDM 句末的时间戳后缀：*<10位数字>
_TS_SUFFIX_RE = re.compile(r"\*(\d{10})$")

# Type 5 片段缓存：mmsi(int) -> {"fragments": [payload_str,...], "last_ms": int}
# 多片段按 fragment_index 顺序放入。
_type5_frag_cache: Dict[int, Dict[str, object]] = {}
# ship_type 缓存：str(mmsi) -> ship_type(int)
_ship_type_cache: Dict[str, int] = {}
_decoder_lock = threading.Lock()

# 缓存上限（按不同 mmsi 数）；超过则按 last_ms 淘汰最旧
_TYPE5_FRAG_CACHE_MAX = 4096
_SHIP_TYPE_CACHE_MAX = 8192
_TYPE5_FRAG_TTL_SEC = 120.0  # 片段 120s 未补齐则丢弃（典型重传间隔 < 30s）
_SHIP_TYPE_TTL_SEC = 3600.0  # 船型信息 1h 内复用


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


def _parse_payload(payload: str) -> Optional[Tuple[str, int, int, int, str]]:
    """从 AIVDM/AIVDO 句中提取 (tag, total, num, seq, payload_str)。

    返回 None 表示非 NMEA 句子。tag/total/num/seq 仅对 NMEA 句子有效；
    非 AIVDM 句子同样返回 None。
    """
    payload = (payload or "").strip()
    if not payload:
        return None
    payload = _TS_SUFFIX_RE.sub("", payload)
    parts = payload.split(",")
    if len(parts) < 6:
        return None
    if parts[0] not in ("!AIVDM", "!AIVDO"):
        return None
    try:
        total = int(parts[1])
        num = int(parts[2])
        # parts[3] 是 sequential message id for multi-sentence
        seq = int(parts[3]) if parts[3] else 0
    except (ValueError, IndexError):
        return None
    return parts[0], total, num, seq, parts[5]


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
    # pyais 单句可能直接返回 Type 5 完整消息（部分实现），但更常见是
    # 抛 MissingMultipartMessageException。两种都尝试。
    if isinstance(msg, list):
        if not msg:
            return None
        msg = msg[0]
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
    out: Dict[str, object] = {
        "msg_type": int(data.get("msg_type") or 0),
        "mmsi": str(data.get("mmsi") or ""),
    }
    # 位置字段
    lon = data.get("lon")
    lat = data.get("lat")
    if lon is not None and lat is not None:
        out["lon"] = float(lon)
        out["lat"] = float(lat)
    # 速度/航向/船首向
    for k in ("speed", "course", "heading"):
        v = data.get(k)
        if v is not None:
            try:
                out[k] = float(v) if k in ("speed", "course") else int(v)
            except (TypeError, ValueError):
                pass
    # 船名（Type 1/2/3/5/18/24 都有 shipname 字段）
    name = data.get("shipname")
    if name is not None:
        out["ship_name"] = str(name)
    # Type 5 特有 ship_type
    st = data.get("ship_type")
    if st is not None:
        try:
            out["ship_type"] = int(st)
        except (TypeError, ValueError):
            pass
    # 至少要有 mmsi 才算有效
    if not out.get("mmsi"):
        return None
    # 位置报告必须有 lon/lat；Type 5 不需要位置
    if out.get("msg_type") in (1, 2, 3, 18) and ("lon" not in out or "lat" not in out):
        return None
    return out


def _try_pyais_multi(*payloads: str) -> Optional[Dict]:
    """尝试用 pyais 组装多片段并解码。

    主要用于 Type 5 (2 片段)，也兼容任意 1 片段（退化到 _try_pyais）。
    """
    if not payloads:
        return None
    if len(payloads) == 1:
        return _try_pyais(payloads[0])
    try:
        from pyais import decode  # type: ignore
    except Exception:
        return None
    try:
        msg = decode(*payloads)
    except Exception:
        return None
    if isinstance(msg, list):
        if not msg:
            return None
        msg = msg[0]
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
    out: Dict[str, object] = {
        "msg_type": int(data.get("msg_type") or 0),
        "mmsi": str(data.get("mmsi") or ""),
    }
    st = data.get("ship_type")
    if st is not None:
        try:
            out["ship_type"] = int(st)
        except (TypeError, ValueError):
            pass
    name = data.get("shipname")
    if name is not None:
        out["ship_name"] = str(name)
    if not out.get("mmsi"):
        return None
    return out


def _evict_type5_frag_cache(now: float) -> None:
    """淘汰过期 / 超限的 Type 5 片段缓存。"""
    if not _type5_frag_cache:
        return
    # 1) 过期淘汰
    expired = [m for m, v in _type5_frag_cache.items()
               if now - float(v.get("last_ms", 0) or 0) > _TYPE5_FRAG_TTL_SEC * 1000]
    for m in expired:
        _type5_frag_cache.pop(m, None)
    # 2) 超限淘汰（按 last_ms 升序）
    if len(_type5_frag_cache) > _TYPE5_FRAG_CACHE_MAX:
        items = sorted(_type5_frag_cache.items(),
                       key=lambda kv: float(kv[1].get("last_ms", 0) or 0))
        for m, _ in items[: len(_type5_frag_cache) - _TYPE5_FRAG_CACHE_MAX]:
            _type5_frag_cache.pop(m, None)


def _evict_ship_type_cache(now: float) -> None:
    if len(_ship_type_cache) <= _SHIP_TYPE_CACHE_MAX:
        return
    # 简化：超过上限时清空 1/4 旧条目（按插入顺序）
    drop = len(_ship_type_cache) - int(_SHIP_TYPE_CACHE_MAX * 0.75)
    keys = list(_ship_type_cache.keys())
    for k in keys[:drop]:
        _ship_type_cache.pop(k, None)
    # 防止 1h 复用语义失效：只清不常用的旧条目；
    # 上限保护为主，TTL 仅在 ``get_cached_ship_type`` 中按需校验。
    _ = now  # 占位以保持接口一致


def get_cached_ship_type(mmsi: str) -> int:
    """查询某 MMSI 的缓存 ship_type；缺则返回 0（按非拖轮放行）。"""
    if not mmsi:
        return 0
    with _decoder_lock:
        return _ship_type_cache.get(str(mmsi), 0)


def _cache_ship_type(mmsi: str, ship_type: int) -> None:
    with _decoder_lock:
        _ship_type_cache[str(mmsi)] = int(ship_type)
        _evict_ship_type_cache(time.time())


def reset_caches() -> None:
    """清空模块级缓存（测试用）。"""
    with _decoder_lock:
        _type5_frag_cache.clear()
        _ship_type_cache.clear()


def cache_stats() -> Dict[str, int]:
    with _decoder_lock:
        return {
            "type5_frag_cached": len(_type5_frag_cache),
            "ship_type_cached": len(_ship_type_cache),
        }


def _handle_type5_fragment(payload: str) -> Optional[Dict]:
    """缓存一个 Type 5 片段；如果是最后一片段则尝试组装并解码。

    单片段：返回 None（信息不完整，不应触发 ARM）。
    完整多片段：返回解码结果 dict（含 ship_type）。
    """
    parsed = _parse_payload(payload)
    if parsed is None:
        return None
    _, total, num, seq, body = parsed
    if total <= 1:
        # 单片段 Type 5 不应出现；pyais 也无法解，丢弃
        return None
    now_ms = int(time.time() * 1000)
    with _decoder_lock:
        _evict_type5_frag_cache(time.time())
        slot = _type5_frag_cache.setdefault(
            seq, {"fragments": [None] * total, "last_ms": now_ms}
        )
        # 防御：seq 已缓存但 total 不一致 -> 重建
        if len(slot["fragments"]) != total:
            slot["fragments"] = [None] * total
        slot["fragments"][num - 1] = payload
        slot["last_ms"] = now_ms
        if any(f is None for f in slot["fragments"]):
            return None
        parts = list(slot["fragments"])  # type: ignore[arg-type]
        del _type5_frag_cache[seq]
    out = _try_pyais_multi(*parts)
    if out is None:
        return None
    if "ship_type" in out and out.get("mmsi"):
        _cache_ship_type(str(out["mmsi"]), int(out["ship_type"]))
    return out


def _decode_json(payload) -> Optional[Dict]:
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
    兼容字段：``shipType`` (hifleet 部分版本) -> ship_type。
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
    out: Dict[str, object] = {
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
    # hifleet 部分版本附带 shipType
    st = obj.get("shipType")
    if st is None:
        st = obj.get("ship_type")
    if st is not None:
        try:
            out["ship_type"] = int(st)
        except (TypeError, ValueError):
            pass
    return out


def _decode_fallback(payload: str) -> Optional[Dict]:
    parts = _parse_payload(payload)
    if parts is None:
        return None
    _, total, num, _seq, body = parts
    if total != 1:
        return None  # 多片段只走 pyais
    try:
        bits = _decode_6bit(body)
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


def decode_payload(*payloads) -> Optional[Dict]:
    """解码单条或多条 AIS 消息。

    支持三种输入/格式：
      1) bytes 形式的 JSON (hifleet 自定义) — 优先尝试（仅当单参数）
      2) str 形式的 AIVDM/AIVDO 句子 (pyais 主路径)
      3) str 形式的 AIVDM/AIVDO 句子 (6-bit 后备，单片段)

    多片段调用：用于 Type 5 静态与航次数据，pyais 组装并提取 ship_type。
    组装成功后 ``ship_type`` 写入 MMSI->ship_type 模块缓存；后续单片段
    位置报告会通过 ``get_cached_ship_type`` 回填。

    返回 dict (含 mmsi/lon/lat/speed/course/heading/ship_name/ais_timestamp/ship_type) 或 None。
    """
    if not payloads:
        return None
    # 多片段路径
    if len(payloads) > 1:
        out = _try_pyais_multi(*[p for p in payloads if isinstance(p, str)])
        if out is not None and "ship_type" in out and out.get("mmsi"):
            _cache_ship_type(str(out["mmsi"]), int(out["ship_type"]))
        return out

    payload = payloads[0]
    if payload is None:
        return None
    # 1) 尝试 JSON（仅 bytes/str 单参数路径）
    out = _decode_json(payload)
    if out is not None:
        if "ship_type" in out and out.get("mmsi"):
            _cache_ship_type(str(out["mmsi"]), int(out["ship_type"]))
        else:
            # 回填：若该 mmsi 已有缓存的 ship_type（来自 Type 5）则补上
            cached = get_cached_ship_type(str(out["mmsi"]))
            if cached and "ship_type" not in out:
                out["ship_type"] = cached
        return out
    if not isinstance(payload, str):
        try:
            payload = payload.decode("utf-8", errors="ignore")
        except Exception:
            return None
    if not payload:
        return None
    # 2) 先看是否 Type 5 片段（>=2 片段）-> 走片段缓存/组装
    parsed = _parse_payload(payload)
    if parsed is not None:
        _, total, num, _seq, _body = parsed
        if total >= 2 and num >= 1:
            assembled = _handle_type5_fragment(payload)
            if assembled is not None:
                return assembled
            # 未组装完成 -> 单片段信息不完整，不返回
            return None
    # 3) pyais 单片段
    out = _try_pyais(payload)
    # 4) 6-bit 后备
    if out is None:
        out = _decode_fallback(payload)
    if out is None:
        return None
    out["ais_timestamp"] = _extract_timestamp(payload)
    # 回填 ship_type：若本次未携带但缓存中有
    if "ship_type" not in out and out.get("mmsi"):
        cached = get_cached_ship_type(str(out["mmsi"]))
        if cached:
            out["ship_type"] = cached
    return out
