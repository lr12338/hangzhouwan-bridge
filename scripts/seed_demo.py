#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成合成轨迹，演示南北桥上下行穿越。"""
import argparse
import json
import os
import sys
import time

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from bridge_crossing.config import BridgeCrossingConfig
from bridge_crossing.sources import StubAisSource
from bridge_crossing.detector import CrossingDetector
from bridge_crossing.persistence import InMemoryCrossingStore
from bridge_crossing.models import AisRecord


def make_records(gate, mmsi: str, n: int = 30, direction: str = "upstream"):
    if direction == "upstream":
        a_lon, a_lat = gate.down_lon, gate.down_lat
        b_lon, b_lat = gate.up_lon, gate.up_lat
    else:
        a_lon, a_lat = gate.up_lon, gate.up_lat
        b_lon, b_lat = gate.down_lon, gate.down_lat

    recs = []
    ts = int(time.time() * 1000)
    for i in range(n):
        f = i / (n - 1)
        recs.append({
            "mmsi": mmsi,
            "lon": a_lon + (b_lon - a_lon) * f,
            "lat": a_lat + (b_lat - a_lat) * f,
            "speed": 10.0,
            "course": 200.0,
            "ais_timestamp": ts + i * 1000,
            "source_topic": f"demo/{gate.bridge}",
            "ship_name": f"DEMO-{mmsi}",
        })
    return recs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config/bridge.example.yaml")
    parser.add_argument("--output", default="tests/fixtures/demo.jsonl")
    args = parser.parse_args()

    cfg = BridgeCrossingConfig.load(args.config)
    gates = {g.bridge: g for g in cfg.build_gates()}

    all_records = []
    for r in make_records(gates["north"], mmsi="1000", direction="upstream"):
        all_records.append(r)
    for r in make_records(gates["north"], mmsi="1001", direction="downstream"):
        all_records.append(r)
    for r in make_records(gates["south"], mmsi="2000", direction="upstream"):
        all_records.append(r)
    for r in make_records(gates["south"], mmsi="2001", direction="downstream"):
        all_records.append(r)

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        for r in all_records:
            f.write(json.dumps(r) + "\n")
    print(f"wrote {len(all_records)} records to {args.output}")

    stub = StubAisSource(records=[AisRecord(**r) for r in all_records])
    det = CrossingDetector(
        gates=cfg.build_gates(),
        min_crossing_interval_sec=cfg.gate.min_crossing_interval_sec,
        min_displacement_m=cfg.gate.min_displacement_m,
    )
    store = InMemoryCrossingStore()
    for rec in stub.stream():
        ev = det.on_record(rec)
        if ev:
            store.write(ev)
    print(f"detector produced {len(store.events)} events")
    for ev in store.events:
        print(f"  {ev.bridge:5s} {ev.direction:10s} mmsi={ev.mmsi} name={ev.ship_name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
