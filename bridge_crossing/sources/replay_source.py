# -*- coding: utf-8 -*-
"""JSONL 回放数据源：读 ``events/stream_*.jsonl.gz`` 等历史 AIS 事件流。

回放文件可为以下两种格式之一：
  1) 业务事件 JSONL (``schema_version`` + ``detections``)，从中提取 ``lon/lat/mmsi``；
  2) 标准 AIVDM payload JSONL，每行 ``{"payload": "!AIVDM,..."}``，直接 decode。
"""
from __future__ import annotations

import gzip
import json
import os
import time
from typing import Iterator, List, Optional

from ..decoder import decode_payload
from ..models import AisRecord
from . import AisSource


def _open_text(path: str):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, "r", encoding="utf-8")


class JsonlReplaySource(AisSource):
    def __init__(
        self,
        paths: List[str],
        speed: float = 0.0,
        loop: bool = False,
        max_records: Optional[int] = None,
    ) -> None:
        self.paths = list(paths)
        self.speed = float(speed)  # 0 = 尽快
        self.loop = bool(loop)
        self.max_records = max_records
        self._stop = False
        self._emitted = 0

    def stream(self) -> Iterator[AisRecord]:
        while not self._stop:
            yielded_any = False
            for path in self.paths:
                if self._stop:
                    break
                if not os.path.isfile(path):
                    continue
                with _open_text(path) as f:
                    for line in f:
                        if self._stop:
                            return
                        line = line.strip()
                        if not line:
                            continue
                        rec = self._parse_line(line, path)
                        if rec is None:
                            continue
                        yielded_any = True
                        yield rec
                        self._emitted += 1
                        if self.max_records and self._emitted >= self.max_records:
                            return
            if not self.loop or not yielded_any:
                return

    def stop(self) -> None:
        self._stop = True

    # ---- 内部 ----
    def _parse_line(self, line: str, path: str) -> Optional[AisRecord]:
        try:
            obj = json.loads(line)
        except Exception:
            return None
        if not isinstance(obj, dict):
            return None

        # 1) AIVDM payload 形式
        if "payload" in obj and isinstance(obj["payload"], str):
            data = decode_payload(obj["payload"])
            if not data:
                return None
            return AisRecord(
                mmsi=data["mmsi"],
                lon=data["lon"],
                lat=data["lat"],
                speed=data.get("speed", 0.0),
                course=data.get("course", 0.0),
                heading=data.get("heading", 511),
                ais_timestamp=data.get("ais_timestamp", 0) or int(obj.get("timestamp_ms", 0)),
                receive_timestamp=int(obj.get("timestamp_ms", 0) or time.time() * 1000),
                source_topic=obj.get("topic", f"replay:{os.path.basename(path)}"),
                ship_name=data.get("ship_name", ""),
                decode_status="ok",
                ship_type=int(data.get("ship_type", 0) or 0),
            )

        # 2) 业务事件形式：取首个 detection
        detections = obj.get("detections") or []
        if detections:
            d = detections[0]
            lon = d.get("longitude")
            lat = d.get("latitude")
            mmsi = d.get("mmsi") or ""
            if lon is None or lat is None or not mmsi:
                return None
            return AisRecord(
                mmsi=str(mmsi),
                lon=float(lon),
                lat=float(lat),
                speed=float(d.get("speed", 0.0) or 0.0),
                course=float(d.get("course", 0.0) or 0.0),
                heading=511,
                ais_timestamp=int(obj.get("timestamp_ms", 0)),
                receive_timestamp=int(obj.get("timestamp_ms", 0) or time.time() * 1000),
                source_topic=f"replay:{os.path.basename(path)}",
                ship_name=d.get("ship_name", ""),
                decode_status="ok",
                ship_type=int(d.get("ship_type", 0) or 0),
            )

        # 3) 纯 AisRecord 形式：{mmsi, lon, lat, speed, course, ais_timestamp, ...}
        #    （seed_demo.py 产出格式；使 scripts/replay.py 可直接回放该数据）
        if obj.get("mmsi") is not None and obj.get("lon") is not None and obj.get("lat") is not None:
            return AisRecord(
                mmsi=str(obj["mmsi"]),
                lon=float(obj["lon"]),
                lat=float(obj["lat"]),
                speed=float(obj.get("speed", 0.0) or 0.0),
                course=float(obj.get("course", 0.0) or 0.0),
                heading=int(obj.get("heading", 511) or 511),
                ais_timestamp=int(obj.get("ais_timestamp", 0) or obj.get("timestamp_ms", 0) or 0),
                receive_timestamp=int(obj.get("receive_timestamp", 0) or obj.get("timestamp_ms", 0) or 0),
                source_topic=obj.get("source_topic", f"replay:{os.path.basename(path)}"),
                ship_name=obj.get("ship_name", ""),
                decode_status="ok",
                ship_type=int(obj.get("ship_type", 0) or 0),
            )

        return None
