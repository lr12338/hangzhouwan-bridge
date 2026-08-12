# -*- coding: utf-8 -*-
"""告警 JSONL 追加器：与现有 supervisor alerts.current.jsonl schema 兼容。

每条告警一行 JSON：
    {"ts_ms": ..., "level": "info", "kind": "crossing|disk_full|service_error|...",
     "message": "...",
     "mmsi": "...", "ship_name": "...", "bridge": "...", "direction": "...",
     "extra": {...}}
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Optional

from .models import CrossingEvent


SCHEMA_VERSION = 1


class AlertStore:
    """线程安全的告警 JSONL 追加器（按 UTC 日滚动）。"""

    def __init__(self, output_dir: str, filename_template: str = "alerts-{date}.jsonl"):
        self.output_dir = output_dir
        self.filename_template = filename_template
        os.makedirs(self.output_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._fp = None
        self._current_date: Optional[str] = None
        self._path: Optional[str] = None
        self._total_written = 0

    def _today_str(self) -> str:
        return time.strftime("%Y%m%d", time.gmtime())

    def _rotate_if_needed(self, today: str) -> None:
        if self._fp is not None and self._current_date == today:
            return
        if self._fp is not None:
            try:
                self._fp.flush()
                self._fp.close()
            except Exception:
                pass
            self._fp = None
        self._current_date = today
        self._path = os.path.join(
            self.output_dir, self.filename_template.format(date=today)
        )
        self._fp = open(self._path, "a", encoding="utf-8", buffering=1)

    def write(self, kind: str, message: str, level: str = "info", **extra) -> bool:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "ts_ms": int(time.time() * 1000),
            "level": level,
            "kind": kind,
            "message": message,
        }
        if extra:
            payload["extra"] = extra
        line = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            try:
                self._rotate_if_needed(self._today_str())
                self._fp.write(line + "\n")
                self._total_written += 1
                return True
            except OSError as e:
                _LOG = _get_logger()
                _LOG.error("alert write failed: %s", e)
                return False

    def write_crossing(self, event: CrossingEvent) -> bool:
        return self.write(
            kind="crossing",
            message=f"bridge crossing: {event.bridge} {event.direction} mmsi={event.mmsi}",
            level="info",
            mmsi=event.mmsi,
            ship_name=event.ship_name,
            bridge=event.bridge,
            direction=event.direction,
            lon=event.lon_at_crossing,
            lat=event.lat_at_crossing,
            speed=event.speed_at_crossing,
            course=event.course_at_crossing,
            entry_ts_ms=event.entry_ts_ms,
            nav_hole_ts_ms=event.nav_hole_ts_ms,
        )

    def write_error(self, kind: str, message: str, **extra) -> bool:
        return self.write(kind=kind, message=message, level="error", **extra)

    def flush(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.flush()
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.flush()
                    self._fp.close()
                except Exception:
                    pass
                self._fp = None

    def stats(self) -> dict:
        with self._lock:
            return {
                "written": self._total_written,
                "current_file": self._path or "",
            }


def _get_logger():
    import logging
    return logging.getLogger("bridge_crossing.alerts")
