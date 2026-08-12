# -*- coding: utf-8 -*-
"""事件统计聚合器 (纯内存，线程安全)。"""
from __future__ import annotations

import collections
import time
from threading import RLock
from typing import Dict, List, Optional, Tuple

from .models import CrossingEvent


SCHEMA_VERSION = 1


class EventStats:
    """长驻服务的事件统计。

    - per-bridge / per-direction 计数
    - 最近 24h 每小时桶 (滚动)
    - 最多 100 条 MMSI × ship_name 命中计数
    - 最近 200 条事件 (用于 events / inspect)
    """

    def __init__(self, hourly_capacity: int = 24, top_ships_capacity: int = 100, recent_capacity: int = 200):
        self._lock = RLock()
        self._by_bridge: Dict[str, int] = collections.defaultdict(int)
        self._by_direction: Dict[str, int] = collections.defaultdict(int)
        self._by_bridge_direction: Dict[Tuple[str, str], int] = collections.defaultdict(int)
        self._hourly_capacity = int(hourly_capacity)
        # 环形桶: key=(YYYYMMDDHH), value=count
        self._hourly: collections.OrderedDict = collections.OrderedDict()
        self._top_capacity = int(top_ships_capacity)
        self._top_ships: Dict[str, Dict[str, int]] = {}  # mmsi -> {name, count}
        self._recent_capacity = int(recent_capacity)
        self._recent: collections.deque = collections.deque(maxlen=self._recent_capacity)
        # 按 MMSI 的事件索引 (key=mmsi, value=deque of events)
        self._by_mmsi: Dict[str, collections.deque] = collections.defaultdict(
            lambda: collections.deque(maxlen=50)
        )
        self._start_ts_ms = int(time.time() * 1000)
        self._events_total = 0

    # ---- 写入 ----
    def record_event(self, event: CrossingEvent) -> None:
        with self._lock:
            self._by_bridge[event.bridge] += 1
            self._by_direction[event.direction] += 1
            self._by_bridge_direction[(event.bridge, event.direction)] += 1
            self._bump_hourly(event.nav_hole_ts_ms)
            self._bump_top_ship(event.mmsi, event.ship_name or "")
            self._recent.append(event)
            self._by_mmsi[str(event.mmsi)].append(event)
            self._events_total += 1

    def _bump_hourly(self, ts_ms: int) -> None:
        if not ts_ms:
            return
        bucket = time.strftime("%Y%m%d%H", time.gmtime(ts_ms / 1000.0))
        if bucket in self._hourly:
            self._hourly[bucket] += 1
        else:
            self._hourly[bucket] = 1
            # 滚动裁剪
            while len(self._hourly) > self._hourly_capacity:
                self._hourly.popitem(last=False)

    def _bump_top_ship(self, mmsi: str, name: str) -> None:
        if not mmsi:
            return
        rec = self._top_ships.get(mmsi)
        if rec is None:
            if len(self._top_ships) >= self._top_capacity:
                # 满则淘汰最小计数
                victim = min(self._top_ships.items(), key=lambda kv: kv[1]["count"])[0]
                if self._top_ships[victim]["count"] <= 1:
                    self._top_ships.pop(victim, None)
                else:
                    self._top_ships[victim]["count"] -= 1
            self._top_ships[mmsi] = {"name": name, "count": 1}
        else:
            rec["count"] += 1
            if name and not rec.get("name"):
                rec["name"] = name

    # ---- 读取 ----
    def snapshot(self) -> dict:
        with self._lock:
            return {
                "schema_version": SCHEMA_VERSION,
                "uptime_s": int((time.time() * 1000 - self._start_ts_ms) / 1000),
                "events_total": self._events_total,
                "events_today": self.events_today(),
                "events_recent_kept": len(self._recent),
                "by_bridge": dict(self._by_bridge),
                "by_direction": dict(self._by_direction),
                "by_bridge_direction": {
                    f"{b}/{d}": c for (b, d), c in self._by_bridge_direction.items()
                },
                "hourly": self.hourly_buckets(self._hourly_capacity),
                "top_ships": self.top_ships(10),
                "tracked_mmsi": len(self._by_mmsi),
            }

    def hourly_buckets(self, n: int = 24) -> List[dict]:
        with self._lock:
            items = list(self._hourly.items())[-n:]
            return [{"bucket": k, "count": v} for k, v in items]

    def top_ships(self, limit: int = 10) -> List[dict]:
        with self._lock:
            items = sorted(
                self._top_ships.items(),
                key=lambda kv: (-kv[1]["count"], kv[0]),
            )
            return [
                {"mmsi": m, "name": rec.get("name", ""), "count": rec["count"]}
                for m, rec in items[: max(0, int(limit))]
            ]

    def recent_events(self, n: int = 50) -> List[dict]:
        with self._lock:
            return [e.to_dict() for e in list(self._recent)[-max(0, int(n)):]]

    def events_for_mmsi(self, mmsi: str, limit: int = 50) -> List[dict]:
        with self._lock:
            dq = self._by_mmsi.get(str(mmsi))
            if not dq:
                return []
            return [e.to_dict() for e in list(dq)[-max(0, int(limit)):]]

    def events_today(self) -> int:
        with self._lock:
            today = time.strftime("%Y%m%d", time.gmtime())
            return sum(v for k, v in self._hourly.items() if k.startswith(today))

    def total(self) -> int:
        with self._lock:
            return self._events_total

    def reset(self) -> None:
        with self._lock:
            self._by_bridge.clear()
            self._by_direction.clear()
            self._by_bridge_direction.clear()
            self._hourly.clear()
            self._top_ships.clear()
            self._recent.clear()
            self._by_mmsi.clear()
            self._events_total = 0
            self._start_ts_ms = int(time.time() * 1000)
