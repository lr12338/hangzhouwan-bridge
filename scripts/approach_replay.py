#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Approach vs Crossing 提前量回放验证门禁。

对同一 AIS 流同时跑 ApproachDetector 与 CrossingDetector，配对 (mmsi, bridge)
统计 ApproachEvent 相对 CrossingEvent 的提前量::

    python3 scripts/approach_replay.py tests/fixtures/approach_fleet.jsonl [--config ...]

输出：count / min / P50 / P95 / max 提前量、distance_at_arm、eta_at_arm、
false_arm、missing_arm。证明 ApproachEvent 能稳定早于 CrossingEvent。
"""
import argparse
import glob
import os
import statistics
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from bridge_crossing.approach import ApproachDetector
from bridge_crossing.config import BridgeCrossingConfig
from bridge_crossing.detector import CrossingDetector
from bridge_crossing.persistence import InMemoryCrossingStore
from bridge_crossing.sources import JsonlReplaySource


def pct(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def main() -> int:
    ap = argparse.ArgumentParser(description="Approach lead-time replay gate")
    ap.add_argument("patterns", nargs="+", help="replay file globs")
    ap.add_argument("--config", default="config/bridge.example.yaml")
    args = ap.parse_args()

    cfg = BridgeCrossingConfig.load(args.config)
    paths = []
    for pat in args.patterns:
        if os.path.isfile(pat):
            paths.append(pat)
        else:
            paths.extend(sorted(glob.glob(pat)))
    if not paths:
        print("no files matched", file=sys.stderr)
        return 2

    params = cfg.approach.build_params() if cfg.approach.enabled else None
    adet = ApproachDetector(gates=cfg.build_gates(), params=params)
    cdet = CrossingDetector(
        gates=cfg.build_gates(),
        min_crossing_interval_sec=cfg.gate.min_crossing_interval_sec,
        min_displacement_m=cfg.gate.min_displacement_m,
    )
    store = InMemoryCrossingStore()
    arms = []
    records = 0
    for rec in JsonlReplaySource(paths=paths).stream():
        records += 1
        a = adet.on_record(rec)
        if a:
            arms.append(a)
        c = cdet.on_record(rec)
        if c:
            store.write(c)

    crossings = store.events
    amap = {(a.mmsi, a.bridge): a for a in arms}
    leads, dist_at_arm, eta_at_arm, missing = [], [], [], 0
    for c in crossings:
        a = amap.pop((c.mmsi, c.bridge), None)
        if a is None:
            missing += 1
            continue
        leads.append((c.nav_hole_ts_ms - a.trigger_ts_ms) / 1000.0)
        dist_at_arm.append(a.distance_to_gate_m)
        eta_at_arm.append(a.eta_sec)
    false_arm = len(amap)  # 配对后剩余的 ARM = 无对应过孔 = 误触发

    print(f"records            = {records}")
    print(f"approach_total     = {len(arms)}")
    print(f"crossing_total     = {len(crossings)}")
    print(f"missing_arm        = {missing}   (有过孔无 ARM)")
    print(f"false_arm          = {false_arm} (有 ARM 无过孔)")
    print(f"capture_success    = {len(leads)}")
    if leads:
        sl = sorted(leads)
        print("--- lead_time_sec ---")
        print(f"  min  = {sl[0]:.1f}")
        print(f"  P50  = {pct(sl, 0.50):.1f}")
        print(f"  P95  = {pct(sl, 0.95):.1f}")
        print(f"  max  = {sl[-1]:.1f}")
        print(f"  mean = {statistics.mean(sl):.1f}")
        print("--- distance_at_arm_m ---")
        sd = sorted(dist_at_arm)
        print(f"  min  = {sd[0]:.0f}  P50 = {pct(sd,0.5):.0f}  max = {sd[-1]:.0f}")
        print("--- eta_at_arm_sec ---")
        se = sorted(eta_at_arm)
        print(f"  min  = {se[0]:.0f}  P50 = {pct(se,0.5):.0f}  max = {se[-1]:.0f}")
    print()
    print("per-crossing:")
    for c in crossings:
        a = next((x for x in arms if x.mmsi == c.mmsi and x.bridge == c.bridge), None)
        lead = f"{(c.nav_hole_ts_ms - a.trigger_ts_ms)/1000:.1f}s" if a else "MISSING"
        print(f"  {c.bridge:5s} {c.direction:10s} mmsi={c.mmsi} lead={lead}")

    ok = missing == 0 and false_arm == 0 and all(l > 0 for l in leads)
    print()
    print("GATE:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
