#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线回放入口：读 events/stream_*.jsonl.gz 并跑过桥检测。

用法::

    python3 scripts/replay.py /path/to/events/*.jsonl.gz [--config bridge.yaml]
"""
import argparse
import glob
import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from bridge_crossing.config import BridgeCrossingConfig
from bridge_crossing.detector import CrossingDetector
from bridge_crossing.persistence import InMemoryCrossingStore
from bridge_crossing.sources import JsonlReplaySource


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay AIS events through crossing detector")
    parser.add_argument("patterns", nargs="+", help="file globs to replay")
    parser.add_argument("--config", default="config/bridge.example.yaml")
    args = parser.parse_args()

    cfg = BridgeCrossingConfig.load(args.config)
    paths = []
    for p in args.patterns:
        if os.path.isfile(p):
            paths.append(p)
        else:
            paths.extend(sorted(glob.glob(p)))
    if not paths:
        print("no files matched", file=sys.stderr)
        return 2

    source = JsonlReplaySource(paths=paths)
    det = CrossingDetector(
        gates=cfg.build_gates(),
        min_crossing_interval_sec=cfg.gate.min_crossing_interval_sec,
        min_displacement_m=cfg.gate.min_displacement_m,
    )
    store = InMemoryCrossingStore()
    seen = 0
    for rec in source.stream():
        seen += 1
        ev = det.on_record(rec)
        if ev:
            store.write(ev)
    print(f"records={seen} events={len(store.events)}")
    for ev in store.events:
        print(
            f"  {ev.bridge:5s} {ev.direction:10s} mmsi={ev.mmsi} "
            f"entry_ts={ev.entry_ts_ms} nav_ts={ev.nav_hole_ts_ms} "
            f"point=({ev.lat_at_crossing:.5f},{ev.lon_at_crossing:.5f})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
