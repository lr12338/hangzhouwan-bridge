# -*- coding: utf-8 -*-
"""过桥检测器：纯状态机，输入 AisRecord，产出 CrossingEvent。"""
from __future__ import annotations

from typing import Dict, Optional

from .gate import GateLine
from .models import AisRecord, CrossingEvent
from .trajectory import MmsiState


class CrossingDetector:
    """南北桥墩过桥检测器。"""

    def __init__(
        self,
        gates,
        min_crossing_interval_sec: float = 30.0,
        min_displacement_m: float = 20.0,
    ):
        self.gates: Dict[str, GateLine] = {g.bridge: g for g in gates}
        self.min_crossing_interval_sec = float(min_crossing_interval_sec)
        self.min_displacement_m = float(min_displacement_m)
        self._states: Dict[tuple, MmsiState] = {}

    def _state(self, mmsi: str, bridge: str) -> MmsiState:
        key = (str(mmsi), bridge)
        st = self._states.get(key)
        if st is None:
            st = MmsiState()
            self._states[key] = st
        return st

    def _displacement_m(self, st: MmsiState, rec: AisRecord) -> float:
        if st.last_lon is None:
            return 0.0
        from .geo import haversine_m
        return haversine_m(st.last_lon, st.last_lat, rec.lon, rec.lat)

    def on_record(self, rec: AisRecord) -> Optional[CrossingEvent]:
        if rec.decode_status != "ok":
            return None
        if not rec.mmsi:
            return None
        if rec.lon is None or rec.lat is None:
            return None
        for gate in self.gates.values():
            event = self._process(rec, gate)
            if event is not None:
                return event
        return None

    def _process(self, rec: AisRecord, gate: GateLine) -> Optional[CrossingEvent]:
        if not gate.in_range(rec.lon, rec.lat):
            self._state(rec.mmsi, gate.bridge).reset()
            return None

        st = self._state(rec.mmsi, gate.bridge)
        side = gate.side(rec.lon, rec.lat)

        if st.last_side is None:
            st.entry_ts_ms = rec.effective_ts_ms
            st.entry_lon, st.entry_lat = rec.lon, rec.lat
            st.last_side = side
            st.last_lon, st.last_lat = rec.lon, rec.lat
            st.last_ts = rec.effective_ts_ms
            st.last_along, _ = gate.projection(rec.lon, rec.lat)
            st.last_course = rec.course
            st.last_speed = rec.speed
            st.last_topic = rec.source_topic
            st.last_ship_name = rec.ship_name
            return None

        if side == 0:
            # 在通航孔附近 (沿轴小带宽内)，只更新位置/时间，不更新 last_side
            st.last_lon, st.last_lat = rec.lon, rec.lat
            st.last_ts = rec.effective_ts_ms
            st.last_course = rec.course
            st.last_speed = rec.speed
            st.last_topic = rec.source_topic
            st.last_ship_name = rec.ship_name
            st.last_along, _ = gate.projection(rec.lon, rec.lat)
            return None

        if side == st.last_side:
            st.last_lon, st.last_lat = rec.lon, rec.lat
            st.last_ts = rec.effective_ts_ms
            st.last_along, _ = gate.projection(rec.lon, rec.lat)
            st.last_course = rec.course
            st.last_speed = rec.speed
            st.last_topic = rec.source_topic
            st.last_ship_name = rec.ship_name
            return None

        # ---- 侧翻转：候选跨越事件 ----
        # 防抖 1：跨桥时间间隔 (基于上一次的跨越事件，而不是最后一条 AIS)
        if st.last_crossing_ts_ms and (rec.effective_ts_ms - st.last_crossing_ts_ms) < int(self.min_crossing_interval_sec * 1000):
            # 更新 last_side 但不产出事件
            st.last_side = side
            st.last_lon, st.last_lat = rec.lon, rec.lat
            st.last_ts = rec.effective_ts_ms
            st.last_along, _ = gate.projection(rec.lon, rec.lat)
            return None

        # 防抖 2：跨越前后位移太小 (AIS 抖动)
        if self._displacement_m(st, rec) < self.min_displacement_m:
            return None

        from_side = st.last_side
        to_side = side
        if from_side == -1 and to_side == 1:
            direction = "upstream"
        elif from_side == 1 and to_side == -1:
            direction = "downstream"
        else:
            direction = "unknown"

        event = CrossingEvent.new(
            mmsi=rec.mmsi,
            ship_name=st.last_ship_name or rec.ship_name,
            bridge=gate.bridge,
            direction=direction,
            entry_ts_ms=st.entry_ts_ms or rec.effective_ts_ms,
            nav_hole_ts_ms=rec.effective_ts_ms,
            entry_point=(st.entry_lon, st.entry_lat),
            nav_hole_point=(rec.lon, rec.lat),
            lon=rec.lon,
            lat=rec.lat,
            course=rec.course,
            speed=rec.speed,
            source_topic=rec.source_topic,
            ship_type=int(getattr(rec, 'ship_type', 0) or 0),
        )

        st.last_crossing_ts_ms = rec.effective_ts_ms
        st.reset()
        return event

    def state_count(self) -> int:
        return len(self._states)

    def reset(self) -> None:
        self._states.clear()
