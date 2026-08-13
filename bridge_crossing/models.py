# -*- coding: utf-8 -*-
"""数据模型：AIS 记录与过桥事件。"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Tuple


class Bridge(str, Enum):
    NORTH = "north"
    SOUTH = "south"


class Direction(str, Enum):
    """过桥方向。

    - ``upstream``   上行：船从「下」端跨向「上」端 (桥轴投影从 + → -)
    - ``downstream`` 下行：船从「上」端跨向「下」端 (桥轴投影从 - → +)
    """
    UPSTREAM = "upstream"
    DOWNSTREAM = "downstream"


@dataclass
class AisRecord:
    """一条解码后的 AIS 位置报告。"""
    mmsi: str
    lon: float
    lat: float
    speed: float = 0.0
    course: float = 0.0
    heading: int = 511
    ais_timestamp: int = 0
    receive_timestamp: int = 0
    source_topic: str = ""
    ship_name: str = ""
    decode_status: str = "ok"
    ship_type: int = 0  # 0=未知/未上报；50-54=拖轮白名单

    def __post_init__(self) -> None:
        self.mmsi = str(self.mmsi)
        if not self.receive_timestamp:
            self.receive_timestamp = int(time.time() * 1000)
        if not self.ais_timestamp:
            self.ais_timestamp = self.receive_timestamp

    @property
    def effective_ts_ms(self) -> int:
        return self.ais_timestamp or self.receive_timestamp


@dataclass
class CrossingEvent:
    """一次完整的过桥事件。"""
    event_id: str
    mmsi: str
    ship_name: str
    bridge: str
    direction: str
    entry_ts_ms: int
    exit_ts_ms: int = 0
    nav_hole_ts_ms: int = 0
    entry_point: Tuple[float, float] = (0.0, 0.0)
    nav_hole_point: Tuple[float, float] = (0.0, 0.0)
    exit_point: Tuple[float, float] = (0.0, 0.0)
    lon_at_crossing: float = 0.0
    lat_at_crossing: float = 0.0
    course_at_crossing: float = 0.0
    speed_at_crossing: float = 0.0
    source_topic: str = ""
    schema_version: int = field(default=1)
    ship_type: int = 0

    @classmethod
    def new(
        cls,
        mmsi: str,
        ship_name: str,
        bridge: str,
        direction: str,
        entry_ts_ms: int,
        nav_hole_ts_ms: int,
        entry_point: Tuple[float, float],
        nav_hole_point: Tuple[float, float],
        lon: float,
        lat: float,
        course: float,
        speed: float,
        source_topic: str = "",
        ship_type: int = 0,
    ) -> "CrossingEvent":
        return cls(
            event_id=str(uuid.uuid4()),
            mmsi=str(mmsi),
            ship_name=ship_name or "",
            bridge=bridge,
            direction=direction,
            entry_ts_ms=int(entry_ts_ms),
            nav_hole_ts_ms=int(nav_hole_ts_ms),
            entry_point=(float(entry_point[0]), float(entry_point[1])),
            nav_hole_point=(float(nav_hole_point[0]), float(nav_hole_point[1])),
            lon_at_crossing=float(lon),
            lat_at_crossing=float(lat),
            course_at_crossing=float(course),
            speed_at_crossing=float(speed),
            source_topic=source_topic or "",
            ship_type=int(ship_type),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def dedupe_key(self) -> str:
        return f"{self.mmsi}:{self.nav_hole_ts_ms}:{self.bridge}"


@dataclass
class ApproachEvent:
    """船舶即将穿越通航孔的预警事件（早于 CrossingEvent，用于驱动视频抓拍）。"""
    event_id: str
    mmsi: str
    ship_name: str
    bridge: str
    direction: str
    trigger_ts_ms: int
    lon: float
    lat: float
    speed: float
    course: float
    distance_to_gate_m: float
    eta_sec: float
    state: str = "ARMED"
    schema_version: int = field(default=1)
    ship_type: int = 0  # 0=未知/缺 Type 5；50-54=拖轮白名单

    @classmethod
    def new(
        cls,
        mmsi: str,
        ship_name: str,
        bridge: str,
        direction: str,
        trigger_ts_ms: int,
        lon: float,
        lat: float,
        speed: float,
        course: float,
        distance_to_gate_m: float,
        eta_sec: float,
        state: str = "ARMED",
        ship_type: int = 0,
    ) -> "ApproachEvent":
        return cls(
            event_id=str(uuid.uuid4()),
            mmsi=str(mmsi),
            ship_name=ship_name or "",
            bridge=bridge,
            direction=direction,
            trigger_ts_ms=int(trigger_ts_ms),
            lon=float(lon),
            lat=float(lat),
            speed=float(speed),
            course=float(course),
            distance_to_gate_m=float(distance_to_gate_m),
            eta_sec=float(eta_sec),
            state=state,
            ship_type=int(ship_type),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def dedupe_key(self) -> str:
        return f"{self.mmsi}:{self.bridge}:{self.trigger_ts_ms}"
