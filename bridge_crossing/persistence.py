# -*- coding: utf-8 -*-
"""过桥事件持久化：抽象接口 + 按天滚动 JSONL 实现。"""
from __future__ import annotations

import abc
import datetime as _dt
import json
import os
import threading
from typing import Dict, Optional, Set

from .models import CrossingEvent


SCHEMA_FILENAME = "crossings.schema.json"

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "Hangzhou Bay Bridge Crossing Event",
    "type": "object",
    "required": [
        "event_id", "mmsi", "bridge", "direction",
        "entry_ts_ms", "nav_hole_ts_ms",
        "lon_at_crossing", "lat_at_crossing",
    ],
    "properties": {
        "event_id": {"type": "string"},
        "mmsi": {"type": "string"},
        "ship_name": {"type": "string"},
        "bridge": {"enum": ["north", "south"]},
        "direction": {"enum": ["upstream", "downstream", "unknown"]},
        "entry_ts_ms": {"type": "integer", "minimum": 0},
        "exit_ts_ms": {"type": "integer", "minimum": 0},
        "nav_hole_ts_ms": {"type": "integer", "minimum": 0},
        "entry_point": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 2,
            "maxItems": 2,
        },
        "nav_hole_point": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 2,
            "maxItems": 2,
        },
        "exit_point": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 2,
            "maxItems": 2,
        },
        "lon_at_crossing": {"type": "number"},
        "lat_at_crossing": {"type": "number"},
        "course_at_crossing": {"type": "number"},
        "speed_at_crossing": {"type": "number"},
        "source_topic": {"type": "string"},
        "schema_version": {"type": "integer"},
    },
    "additionalProperties": False,
}


class CrossingStore(abc.ABC):
    """过桥事件存储抽象。"""

    @abc.abstractmethod
    def write(self, event: CrossingEvent) -> bool: ...

    @abc.abstractmethod
    def flush(self) -> None: ...

    @abc.abstractmethod
    def close(self) -> None: ...

    @abc.abstractmethod
    def stats(self) -> Dict[str, int]: ...


class InMemoryCrossingStore(CrossingStore):
    """仅在内存中保存事件。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: Set[str] = set()
        self.events: list = []

    def write(self, event: CrossingEvent) -> bool:
        key = event.dedupe_key
        with self._lock:
            if key in self._seen:
                return False
            self._seen.add(key)
            self.events.append(event)
            return True

    def flush(self) -> None: ...

    def close(self) -> None: ...

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "written": len(self.events),
                "deduped": 0,
                "current_file": "",
            }


def _today_str(tz_offset_hours: int = 0) -> str:
    return (_dt.datetime.utcnow() + _dt.timedelta(hours=tz_offset_hours)).strftime("%Y%m%d")


def _parse_tz_offset(tz: str) -> int:
    if tz in ("", "UTC", "utc"):
        return 0
    try:
        sign = 1 if tz.startswith("+") else -1
        h = int(tz[1:3])
        m = int(tz[3:5]) if len(tz) >= 5 and tz[3] in "0123456789" else 0
        return sign * (h * 60 + m) // 60
    except Exception:
        return 0


class JsonlRollingStore(CrossingStore):
    """按 UTC 日滚动写入 JSONL 文件，并附带 schema 文件。"""

    def __init__(
        self,
        output_dir: str = "logs/bridge",
        filename_template: str = "crossings-{date}.jsonl",
        rotation_tz: str = "UTC",
        flush_every: int = 10,
    ) -> None:
        self.output_dir = output_dir
        self.filename_template = filename_template
        self._tz_offset_h = _parse_tz_offset(rotation_tz)
        self.flush_every = max(1, int(flush_every))
        self._lock = threading.Lock()
        self._fp = None
        self._current_path: Optional[str] = None
        self._current_date: Optional[str] = None
        self._pending = 0
        self._seen_in_session: Set[str] = set()
        self._total_written = 0
        self._total_deduped = 0
        os.makedirs(self.output_dir, exist_ok=True)
        self._write_schema_file()

    def _write_schema_file(self) -> None:
        path = os.path.join(self.output_dir, SCHEMA_FILENAME)
        if not os.path.isfile(path):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(SCHEMA, f, ensure_ascii=False, indent=2)
                f.write("\n")

    def _file_path(self, date_str: str) -> str:
        fname = self.filename_template.format(date=date_str)
        return os.path.join(self.output_dir, fname)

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
        self._current_path = self._file_path(today)
        self._fp = open(self._current_path, "a", encoding="utf-8", buffering=1)

    def write(self, event: CrossingEvent) -> bool:
        key = event.dedupe_key
        with self._lock:
            if key in self._seen_in_session:
                self._total_deduped += 1
                return False
            today = _today_str(self._tz_offset_h)
            self._rotate_if_needed(today)
            line = json.dumps(event.to_dict(), ensure_ascii=False)
            self._fp.write(line + "\n")
            self._pending += 1
            self._seen_in_session.add(key)
            self._total_written += 1
            if self._pending >= self.flush_every:
                try:
                    self._fp.flush()
                except Exception:
                    pass
                self._pending = 0
            return True

    def flush(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.flush()
                except Exception:
                    pass
            self._pending = 0

    def close(self) -> None:
        with self._lock:
            if self._fp is not None:
                try:
                    self._fp.flush()
                    self._fp.close()
                except Exception:
                    pass
                self._fp = None

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "written": self._total_written,
                "deduped": self._total_deduped,
                "current_file": self._current_path or "",
            }
