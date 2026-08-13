# -*- coding: utf-8 -*-
"""AIS 趋近预警检测器：在船舶真正穿越通航孔之前产出 ApproachEvent。

设计目标
--------
- 复用 ``GateLine`` 的 ``along / perp / nav_along / in_range`` 几何，零重写。
- 每个 ``(mmsi, bridge)`` 维护独立轻量状态机::

      OUTSIDE -> TRACKING -> APPROACHING -> ARMED -> (CROSSED | EXPIRED)

- 连续多个 AIS 点 + 净前向位移确认“正在接近”，抗单点 GPS/AIS 抖动。
- 不对正在离开 / 停船 / 横向偏离过大的船触发。
- 同一 ``(mmsI, bridge)`` 同一次过桥只 ARM 一次；过孔或超时后进入冷却再复位。
- north/south 独立参数；不修改、不依赖 ``CrossingDetector``，二者可并行运行。

本模块只回答：哪条船、哪个通航孔、什么方向、什么时候即将到达。
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Deque, Dict, List, Optional, Tuple

from .gate import GateLine
from .models import AisRecord, ApproachEvent

KNOTS_TO_MPS = 0.514444  # 1 节 = 0.514444 m/s


class ApproachState(str, Enum):
    OUTSIDE = "OUTSIDE"
    TRACKING = "TRACKING"
    APPROACHING = "APPROACHING"
    ARMED = "ARMED"
    CROSSED = "CROSSED"
    EXPIRED = "EXPIRED"


@dataclass
class ApproachParams:
    """单座通航孔的趋近判定参数。"""
    arm_eta_sec: float = 90.0          # ETA <= 该值时 ARM
    max_distance_m: float = 800.0      # 仅跟踪沿轴距离 <= 该值的船
    min_samples: int = 3               # 确认趋近所需最少样本数
    min_forward_displacement_m: float = 30.0  # 窗口内净前向位移下限
    max_cross_track_m: float = 500.0   # 横向偏离上限（|perp|）
    session_timeout_sec: float = 180.0  # ARM 后无过孔则 EXPIRED 的时限
    cooldown_sec: float = 60.0         # CROSSED/EXPIRED 后冷却，再允许新 ARM


@dataclass
class _Track:
    """单个 (mmsi, bridge) 的趋近跟踪状态。"""
    state: ApproachState = ApproachState.OUTSIDE
    samples: Deque[Tuple[int, float, float]] = field(default_factory=deque)  # (ts_ms, along, perp)
    last_lon: float = 0.0
    last_lat: float = 0.0
    last_ts: int = 0
    last_speed: float = 0.0
    last_course: float = 0.0
    last_ship_name: str = ""
    last_topic: str = ""
    armed_ts_ms: int = 0
    terminal_ts_ms: int = 0  # 进入 CROSSED/EXPIRED 的时刻（用于冷却）
    prev_along: Optional[float] = None  # 用于检测过孔（沿轴越过 nav_along）

    def reset(self) -> None:
        self.state = ApproachState.OUTSIDE
        self.samples.clear()
        self.last_lon = 0.0
        self.last_lat = 0.0
        self.last_ts = 0
        self.last_speed = 0.0
        self.last_course = 0.0
        self.last_ship_name = ""
        self.last_topic = ""
        self.armed_ts_ms = 0
        self.terminal_ts_ms = 0
        self.prev_along = None


class ApproachDetector:
    """趋近预警检测器。

    用法::

        det = ApproachDetector(gates=cfg.build_gates(),
                               params={"north": ApproachParams(...), ...})
        for rec in source.stream():
            ev = det.on_record(rec)   # Optional[ApproachEvent]
    """

    def __init__(
        self,
        gates,
        params: Optional[Dict[str, ApproachParams]] = None,
    ) -> None:
        self.gates: Dict[str, GateLine] = {g.bridge: g for g in gates}
        default = ApproachParams()
        self.params: Dict[str, ApproachParams] = {
            name: (params or {}).get(name, default)
            for name in self.gates
        }
        self._tracks: Dict[Tuple[str, str], _Track] = {}
        # ARM 事件去重：(mmsi, bridge) -> 已 ARM 的 event，保证一次过桥只 ARM 一次
        self._armed: Dict[Tuple[str, str], ApproachEvent] = {}

    # ---- 公共接口 ----
    def on_record(self, rec: AisRecord) -> Optional[ApproachEvent]:
        if rec.decode_status != "ok":
            return None
        if not rec.mmsi:
            return None
        if rec.lon is None or rec.lat is None:
            return None
        event: Optional[ApproachEvent] = None
        for gate in self.gates.values():
            ev = self._process(rec, gate)
            if ev is not None and event is None:
                event = ev
        return event

    def state_count(self) -> int:
        return len(self._tracks)

    def armed_count(self) -> int:
        return len(self._armed)

    def reset(self) -> None:
        self._tracks.clear()
        self._armed.clear()

    # ---- 内部 ----
    def _track(self, mmsi: str, bridge: str) -> _Track:
        key = (str(mmsi), bridge)
        st = self._tracks.get(key)
        if st is None:
            st = _Track()
            self._tracks[key] = st
        return st

    def _process(self, rec: AisRecord, gate: GateLine) -> Optional[ApproachEvent]:
        p = self.params[gate.bridge]
        along, perp = gate.projection(rec.lon, rec.lat)
        distance = abs(along - gate.nav_along)
        ts = rec.effective_ts_ms
        tr = self._track(rec.mmsi, gate.bridge)

        # 过孔判定：沿轴越过 nav_along（仅在已 ARM 时关心，用于转 CROSSED）
        crossed = self._just_crossed(tr, along, gate.nav_along)

        # 更新基础观测
        tr.last_lon, tr.last_lat = rec.lon, rec.lat
        tr.last_ts = ts
        tr.last_speed = rec.speed
        tr.last_course = rec.course
        if rec.ship_name:
            tr.last_ship_name = rec.ship_name
        if rec.source_topic:
            tr.last_topic = rec.source_topic
        # ship_type 来自 AisRecord（decoder 已注入缓存值或 0）。
        # 0=未知/缺 Type 5，按非拖轮放行；50-54=拖轮白名单。
        tr.last_ship_type = int(getattr(rec, 'ship_type', 0) or 0)

        # 重复 AIS：同坐标同时戳 -> 不计入窗口，不改变状态
        if self._is_duplicate(tr, rec, along, perp):
            tr.prev_along = along
            return None

        # 状态机
        if tr.state in (ApproachState.CROSSED, ApproachState.EXPIRED):
            # 冷却期内不再 ARM；冷却结束后复位
            if ts - tr.terminal_ts_ms >= int(p.cooldown_sec * 1000):
                tr.reset()
            else:
                tr.prev_along = along
                return None

        if tr.state == ApproachState.ARMED:
            ev = self._handle_armed(tr, rec, gate, along, perp, distance, ts, crossed, p)
            tr.prev_along = along
            return ev

        # OUTSIDE / TRACKING / APPROACHING：范围外则复位
        if not gate.in_range(rec.lon, rec.lat) or distance > p.max_distance_m:
            if tr.state != ApproachState.OUTSIDE:
                tr.reset()
            tr.prev_along = along
            return None

        # 记录样本到窗口
        self._push_sample(tr, ts, along, perp, p)

        if tr.state == ApproachState.OUTSIDE:
            tr.state = ApproachState.TRACKING

        approaching, direction, forward_disp = self._approaching_confirmed(tr, gate, p)
        cross_track_ok = abs(perp) <= p.max_cross_track_m

        if tr.state == ApproachState.TRACKING and approaching and cross_track_ok:
            tr.state = ApproachState.APPROACHING

        if tr.state == ApproachState.APPROACHING:
            if not approaching or not cross_track_ok:
                # 趋势中断（掉头 / 偏航）-> 回到跟踪
                tr.state = ApproachState.TRACKING
            else:
                eta = self._eta_sec(distance, rec.speed)
                if eta <= p.arm_eta_sec:
                    ev = self._arm(tr, rec, gate, along, perp, distance, eta, direction, ts)
                    tr.prev_along = along
                    return ev

        tr.prev_along = along
        return None

    def _handle_armed(
        self, tr: _Track, rec: AisRecord, gate: GateLine,
        along: float, perp: float, distance: float, ts: int,
        crossed: bool, p: ApproachParams,
    ) -> Optional[ApproachEvent]:
        # 已 ARM：一次过桥只 ARM 一次，不再产出新事件
        if crossed:
            tr.state = ApproachState.CROSSED
            tr.terminal_ts_ms = ts
            self._armed.pop((rec.mmsi, gate.bridge), None)
            return None
        # 超时未过孔 -> EXPIRED
        if ts - tr.armed_ts_ms >= int(p.session_timeout_sec * 1000):
            tr.state = ApproachState.EXPIRED
            tr.terminal_ts_ms = ts
            self._armed.pop((rec.mmsi, gate.bridge), None)
            return None
        # 离开活动区 -> 复位（释放 ARM 占位）
        if not gate.in_range(rec.lon, rec.lat) or distance > p.max_distance_m * 1.5:
            self._armed.pop((rec.mmsi, gate.bridge), None)
            tr.reset()
            return None
        return None

    def _arm(
        self, tr: _Track, rec: AisRecord, gate: GateLine,
        along: float, perp: float, distance: float, eta: float,
        direction: str, ts: int,
    ) -> ApproachEvent:
        ev = ApproachEvent.new(
            mmsi=rec.mmsi,
            ship_name=tr.last_ship_name or rec.ship_name,
            bridge=gate.bridge,
            direction=direction,
            trigger_ts_ms=ts,
            lon=rec.lon,
            lat=rec.lat,
            speed=rec.speed,
            course=rec.course,
            distance_to_gate_m=distance,
            eta_sec=eta,
            state=ApproachState.ARMED.value,
            ship_type=tr.last_ship_type,
        )
        tr.state = ApproachState.ARMED
        tr.armed_ts_ms = ts
        self._armed[(rec.mmsi, gate.bridge)] = ev
        return ev

    # ---- 几何/趋势辅助 ----
    def _is_duplicate(
        self, tr: _Track, rec: AisRecord, along: float, perp: float,
    ) -> bool:
        if not tr.samples:
            return False
        # 同时戳且坐标几乎不变视为重复 AIS
        last_ts, last_along, last_perp = tr.samples[-1] if tr.samples else (0, along, perp)
        if rec.effective_ts_ms == last_ts and math.isclose(along, last_along, abs_tol=1e-3) \
                and math.isclose(perp, last_perp, abs_tol=1e-3):
            return True
        return False

    def _push_sample(
        self, tr: _Track, ts: int, along: float, perp: float, p: ApproachParams,
    ) -> None:
        window = max(int(p.min_samples), 4)
        tr.samples.append((ts, along, perp))
        while len(tr.samples) > window:
            tr.samples.popleft()

    def _approaching_confirmed(
        self, tr: _Track, gate: GateLine, p: ApproachParams,
    ) -> Tuple[bool, str, float]:
        """返回 (是否确认趋近, 方向, 净前向位移)。"""
        if len(tr.samples) < max(int(p.min_samples), 2):
            return False, "unknown", 0.0
        ts0, along0, _ = tr.samples[0]
        ts1, along1, _ = tr.samples[-1]
        # 方向：窗口平均沿轴相对通航孔的位置
        avg_along = sum(a for _, a, _ in tr.samples) / len(tr.samples)
        direction = "upstream" if avg_along < gate.nav_along else "downstream"
        # 净前向位移（朝向通航孔为正）
        sign = 1.0 if along0 < gate.nav_along else -1.0
        forward = sign * (along1 - along0)
        if forward < p.min_forward_displacement_m:
            return False, direction, forward
        # 时间跨度合理（避免极短窗口误判）
        if ts1 - ts0 < 1000:
            return False, direction, forward
        return True, direction, forward

    def _just_crossed(
        self, tr: _Track, along: float, nav_along: float,
    ) -> bool:
        """沿轴是否刚刚越过通航孔（前后样本分居 nav_along 两侧）。"""
        if tr.prev_along is None:
            return False
        return (tr.prev_along - nav_along) * (along - nav_along) < 0

    @staticmethod
    def _eta_sec(distance_m: float, speed_knots: float) -> float:
        if speed_knots <= 0.0:
            return float("inf")
        mps = speed_knots * KNOTS_TO_MPS
        if mps <= 0.0:
            return float("inf")
        return distance_m / mps
