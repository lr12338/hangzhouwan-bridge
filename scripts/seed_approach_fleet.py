#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成逼真的趋近/过桥回放数据集（speed 与位移一致），含 decoy 船。

用法::
    python3 scripts/seed_approach_fleet.py [--output tests/fixtures/approach_fleet.jsonl]

供 approach_replay.py 做 Approach vs Crossing 提前量统计。真实历史 AIS 数据接入后
可直接替换该文件。
"""
import argparse
import json
import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from bridge_crossing.config import BridgeCrossingConfig
from bridge_crossing.geo import _m_per_deg_lon, _M_PER_DEG_LAT
from bridge_crossing.approach import KNOTS_TO_MPS


def axis_to_lonlat(gate, along, perp=0.0):
    mx = gate.axis_dx * along - gate.axis_dy * perp
    my = gate.axis_dy * along + gate.axis_dx * perp
    lon = gate.down_lon + mx / _m_per_deg_lon(gate.down_lat)
    lat = gate.down_lat + my / _M_PER_DEG_LAT
    return lon, lat


def traverse(gate, mmsi, direction, speed_knots, step_sec, start_distance_m, n, ts0, cross_track=0.0, ship_name=""):
    vel = speed_knots * KNOTS_TO_MPS
    if direction == "upstream":
        start_along = gate.nav_along - start_distance_m
    else:
        start_along = gate.nav_along + start_distance_m
        vel = -vel
    course = 0.0 if direction == "upstream" else 180.0
    out = []
    for i in range(n):
        along = start_along + vel * (i * step_sec)
        lon, lat = axis_to_lonlat(gate, along, cross_track)
        out.append({
            "mmsi": mmsi, "lon": lon, "lat": lat,
            "speed": speed_knots, "course": course,
            "ais_timestamp": ts0 + i * step_sec * 1000,
            "source_topic": f"fleet/{gate.bridge}", "ship_name": ship_name or f"S-{mmsi}",
        })
    return out


def turnaround(gate, mmsi, speed_knots, step_sec, start_distance_m, turn_at_m, ts0):
    """趋近到 turn_at_m 后掉头远离（decoy：不应 ARM/过孔）。"""
    vel = speed_knots * KNOTS_TO_MPS
    start_along = gate.nav_along - start_distance_m
    out = []
    i = 0
    along = start_along
    while gate.nav_along - along > turn_at_m:
        lon, lat = axis_to_lonlat(gate, along)
        out.append({"mmsi": mmsi, "lon": lon, "lat": lat, "speed": speed_knots, "course": 0.0,
                    "ais_timestamp": ts0 + i * step_sec * 1000,
                    "source_topic": f"fleet/{gate.bridge}", "ship_name": f"S-{mmsi}"})
        along += vel * step_sec
        i += 1
    for k in range(20):
        lon, lat = axis_to_lonlat(gate, along)
        out.append({"mmsi": mmsi, "lon": lon, "lat": lat, "speed": speed_knots, "course": 180.0,
                    "ais_timestamp": ts0 + i * step_sec * 1000,
                    "source_topic": f"fleet/{gate.bridge}", "ship_name": f"S-{mmsi}"})
        along -= vel * step_sec
        i += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/bridge.example.yaml")
    ap.add_argument("--output", default="tests/fixtures/approach_fleet.jsonl")
    args = ap.parse_args()

    cfg = BridgeCrossingConfig.load(args.config)
    gates = {g.bridge: g for g in cfg.build_gates()}
    north, south = gates["north"], gates["south"]

    t = 1786444754000
    fleet = []
    # 正常过桥船（应 ARM 且过孔）
    for gate, mmsi, direction, spd, step, dist in [
        (north, "3101", "upstream", 10.0, 3, 700),
        (north, "3102", "downstream", 14.0, 3, 900),
        (north, "3103", "upstream", 6.0, 4, 600),
        (south, "3201", "upstream", 8.0, 4, 1000),
        (south, "3202", "downstream", 12.0, 3, 1100),
        (south, "3203", "downstream", 9.0, 4, 900),
    ]:
        fleet += traverse(gate, mmsi, direction, spd, step, dist, n=160, ts0=t)
        t += 700000
    # decoy：掉头（不应 ARM/过孔）
    fleet += turnaround(north, "3901", 10.0, 3, 700, 550, t)  # 掉头点 > arm 距离，不应 ARM
    t += 400000
    # decoy：停船（不应 ARM）
    lon, lat = axis_to_lonlat(north, north.nav_along - 400)
    for i in range(20):
        fleet.append({"mmsi": "3902", "lon": lon, "lat": lat, "speed": 0.0, "course": 0.0,
                      "ais_timestamp": t + i * 5000, "source_topic": "fleet/north", "ship_name": "S-3902"})
    t += 200000
    # decoy：横向偏离过大（不应 ARM）
    fleet += traverse(north, "3903", "upstream", 10.0, 3, 700, n=80, ts0=t, cross_track=1300.0, ship_name="S-3903")  # 出范围

    fleet.sort(key=lambda r: r["ais_timestamp"])
    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        for r in fleet:
            f.write(json.dumps(r) + "\n")
    print(f"wrote {len(fleet)} records to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
