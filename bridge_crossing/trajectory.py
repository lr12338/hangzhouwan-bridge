# -*- coding: utf-8 -*-
"""单座桥、单 MMSI 的状态记录。"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional


@dataclass
class MmsiState:
    """单座桥上单个 MMSI 的最近一次已知状态。"""
    last_side: Optional[int] = None
    last_along: Optional[float] = None
    last_lon: Optional[float] = None
    last_lat: Optional[float] = None
    last_ts: int = 0
    last_course: float = 0.0
    last_speed: float = 0.0
    last_topic: str = ""
    last_ship_name: str = ""

    entry_ts_ms: int = 0
    entry_lon: float = 0.0
    entry_lat: float = 0.0

    # 该 MMSI 在该桥上最近一次跨越事件的时间 (毫秒)
    last_crossing_ts_ms: int = 0

    def reset(self) -> None:
        self.last_side = None
        self.last_along = None
        self.last_lon = None
        self.last_lat = None
        self.last_ts = 0
        self.last_course = 0.0
        self.last_speed = 0.0
        self.last_topic = ""
        self.last_ship_name = ""
        self.entry_ts_ms = 0
        self.entry_lon = 0.0
        self.entry_lat = 0.0
        # 注意：last_crossing_ts_ms 在跨桥后保留，用于防抖
