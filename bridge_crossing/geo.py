# -*- coding: utf-8 -*-
"""地理计算工具：DMS↔十进制、haversine、局部平面投影。"""
from __future__ import annotations

import math
import re
from typing import Tuple

EARTH_RADIUS_M = 6371008.8

_M_PER_DEG_LAT = 111132.0


def _m_per_deg_lon(lat_deg: float) -> float:
    return 111319.0 * math.cos(math.radians(lat_deg))


_DMS_CLEAN_RE = re.compile(r"[°′'″\"]")


def dms_to_decimal(dms_str: str) -> float:
    """DMS 字符串转十进制。

    支持 ``30°34.085′N`` / ``121°3.250′E`` 形式 (中英文符号均可)。
    """
    if dms_str is None:
        raise ValueError("dms_str is None")
    s = str(dms_str).strip()
    if not s:
        raise ValueError("empty dms_str")
    # 提取方向
    sign = 1
    last = s[-1]
    if last in ("N", "E", "n", "e"):
        sign = 1
        s = s[:-1]
    elif last in ("S", "W", "s", "w"):
        sign = -1
        s = s[:-1]
    # 去掉所有度分秒符号
    s = _DMS_CLEAN_RE.sub(" ", s)
    s = s.strip()
    parts = [p for p in re.split(r"[\s]+", s) if p]
    if not parts:
        raise ValueError(f"no numeric parts in {dms_str!r}")
    deg = float(parts[0])
    minutes = float(parts[1]) if len(parts) >= 2 else 0.0
    sec = float(parts[2]) if len(parts) >= 3 else 0.0
    return sign * (deg + minutes / 60.0 + sec / 3600.0)


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = rlat2 - rlat1
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    c = 2 * math.asin(min(1.0, math.sqrt(a)))
    return EARTH_RADIUS_M * c


def local_meters(
    lon: float, lat: float, ref_lon: float, ref_lat: float
) -> Tuple[float, float]:
    mx = (lon - ref_lon) * _m_per_deg_lon(ref_lat)
    my = (lat - ref_lat) * _M_PER_DEG_LAT
    return mx, my


def project_onto_axis(
    p_lon: float, p_lat: float,
    origin_lon: float, origin_lat: float,
    axis_dx: float, axis_dy: float,
) -> Tuple[float, float]:
    """将点投影到以 origin 为起点的轴上，返回 (along, perp)。"""
    px, py = local_meters(p_lon, p_lat, origin_lon, origin_lat)
    along = px * axis_dx + py * axis_dy
    perp = px * (-axis_dy) + py * axis_dx
    return along, perp
