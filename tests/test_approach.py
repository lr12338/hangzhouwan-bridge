# -*- coding: utf-8 -*-
"""ApproachDetector 趋近预警状态机测试。

覆盖需求清单：正常上行/下行、离开、AIS 抖动、重复 AIS、低速、停船、掉头、
过孔后冷却、north/south 隔离、同 MMSI 不同桥、ETA、Replay 提前量。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.approach import ApproachDetector, ApproachParams, ApproachState, KNOTS_TO_MPS
from bridge_crossing.detector import CrossingDetector
from bridge_crossing.gate import GateLine
from bridge_crossing.geo import _m_per_deg_lon, _M_PER_DEG_LAT
from bridge_crossing.models import AisRecord
from bridge_crossing.persistence import InMemoryCrossingStore


def _gates():
    return [
        GateLine(
            bridge="north",
            down_lon=121.05417, down_lat=30.56808,
            nav_lon=121.04725,  nav_lat=30.56507,
            up_lon=121.03568,   up_lat=30.55877,
            range_along_axis_m=2000.0,
        ),
        GateLine(
            bridge="south",
            down_lon=121.12133, down_lat=30.47972,
            nav_lon=121.11212,  nav_lat=30.47307,
            up_lon=121.09817,   up_lat=30.46418,
            range_along_axis_m=2000.0,
        ),
    ]


def _params(**kw):
    base = dict(arm_eta_sec=90, max_distance_m=1200, min_samples=3,
                min_forward_displacement_m=30, max_cross_track_m=500,
                session_timeout_sec=180, cooldown_sec=60)
    base.update(kw)
    return ApproachParams(**base)


def _axis_to_lonlat(gate, along, perp=0.0):
    mx = gate.axis_dx * along - gate.axis_dy * perp
    my = gate.axis_dy * along + gate.axis_dx * perp
    lon = gate.down_lon + mx / _m_per_deg_lon(gate.down_lat)
    lat = gate.down_lat + my / _M_PER_DEG_LAT
    return lon, lat


def _approach_recs(gate, mmsi, direction="upstream", start_distance_m=700,
                   speed_knots=10.0, step_sec=3, n=80, cross_track=0.0,
                   ts0=None, jitter_m=0.0, seed=0):
    """生成沿轴趋近并越过通航孔的轨迹；speed 与位移一致。"""
    if ts0 is None:
        ts0 = int(time.time() * 1000)
    vel = speed_knots * KNOTS_TO_MPS  # m/s, 带 sign
    if direction == "upstream":
        start_along = gate.nav_along - start_distance_m
    else:
        start_along = gate.nav_along + start_distance_m
        vel = -vel
    import random
    rng = random.Random(seed)
    recs = []
    for i in range(n):
        along = start_along + vel * (i * step_sec) + (rng.uniform(-jitter_m, jitter_m) if jitter_m else 0.0)
        perp = cross_track + (rng.uniform(-jitter_m, jitter_m) if jitter_m else 0.0)
        lon, lat = _axis_to_lonlat(gate, along, perp)
        course = 0.0 if direction == "upstream" else 180.0
        recs.append(AisRecord(
            mmsi=mmsi, lon=lon, lat=lat, speed=speed_knots, course=course,
            ais_timestamp=ts0 + i * step_sec * 1000, source_topic="test",
            ship_name=f"S-{mmsi}",
        ))
    return recs


def _run(det, recs):
    out = []
    for r in recs:
        ev = det.on_record(r)
        if ev:
            out.append(ev)
    return out


# ---- 正常上行 / 下行 ----
def test_normal_upstream_arms_before_crossing():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(), "south": _params()})
    recs = _approach_recs(north, "1001", direction="upstream", speed_knots=10.0, step_sec=3)
    arms = _run(det, recs)
    assert len(arms) == 1
    a = arms[0]
    assert a.bridge == "north"
    assert a.direction == "upstream"
    assert a.state == ApproachState.ARMED.value
    # ARM 必须早于实际过孔（过孔 = along 越过 nav_along）
    cdet = CrossingDetector(gates=gates, min_crossing_interval_sec=5, min_displacement_m=5)
    crossings = [e for e in (cdet.on_record(r) for r in recs) if e]
    assert len(crossings) == 1
    assert a.trigger_ts_ms < crossings[0].nav_hole_ts_ms
    assert a.distance_to_gate_m > 0


def test_normal_downstream_arms_before_crossing():
    gates = _gates()
    south = next(g for g in gates if g.bridge == "south")
    det = ApproachDetector(gates=gates, params={"north": _params(), "south": _params()})
    recs = _approach_recs(south, "2002", direction="downstream", speed_knots=12.0, step_sec=3)
    arms = _run(det, recs)
    assert len(arms) == 1
    assert arms[0].bridge == "south"
    assert arms[0].direction == "downstream"
    cdet = CrossingDetector(gates=gates, min_crossing_interval_sec=5, min_displacement_m=5)
    crossings = [e for e in (cdet.on_record(r) for r in recs) if e]
    assert len(crossings) == 1
    assert arms[0].trigger_ts_ms < crossings[0].nav_hole_ts_ms


# ---- 离开通航孔 ----
def test_leaving_ship_no_arm():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(), "south": _params()})
    # 从距孔 300m 处向远离方向移动（下游侧向更下游）
    ts0 = int(time.time() * 1000)
    recs = []
    start_along = north.nav_along - 300
    vel = -10.0 * KNOTS_TO_MPS  # 向 -along（远离）
    for i in range(30):
        along = start_along + vel * (i * 3)
        lon, lat = _axis_to_lonlat(north, along)
        recs.append(AisRecord(mmsi="3001", lon=lon, lat=lat, speed=10.0, course=180.0,
                              ais_timestamp=ts0 + i * 3000, source_topic="t"))
    arms = _run(det, recs)
    assert arms == []


# ---- AIS 抖动 ----
def test_jitter_does_not_false_arm():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(min_forward_displacement_m=30), "south": _params()})
    # 远处抖动不走：距孔 1000m，原地大幅抖动但净位移趋近 0
    ts0 = int(time.time() * 1000)
    import random
    rng = random.Random(1)
    recs = []
    base = north.nav_along - 1000
    for i in range(20):
        along = base + rng.uniform(-25, 25)
        lon, lat = _axis_to_lonlat(north, along)
        recs.append(AisRecord(mmsi="4001", lon=lon, lat=lat, speed=8.0, course=0.0,
                              ais_timestamp=ts0 + i * 3000, source_topic="t"))
    arms = _run(det, recs)
    assert arms == []


def test_jitter_real_approach_still_arms():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(min_forward_displacement_m=30), "south": _params()})
    recs = _approach_recs(north, "4002", direction="upstream", speed_knots=10.0,
                          step_sec=3, jitter_m=8.0, seed=7)
    arms = _run(det, recs)
    assert len(arms) == 1
    assert arms[0].direction == "upstream"


# ---- 重复 AIS ----
def test_duplicate_ais_no_double_arm():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(), "south": _params()})
    recs = _approach_recs(north, "5001", direction="upstream", speed_knots=10.0, step_sec=3)
    # 每条记录紧跟一条完全相同的重复
    dup = []
    for r in recs:
        dup.append(r)
        dup.append(AisRecord(mmsi=r.mmsi, lon=r.lon, lat=r.lat, speed=r.speed, course=r.course,
                             ais_timestamp=r.ais_timestamp, source_topic=r.source_topic))
    arms = _run(det, dup)
    assert len(arms) == 1


# ---- 低速 ----
def test_low_speed_far_no_arm():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(arm_eta_sec=90), "south": _params()})
    # 2 节，距孔 700m：ETA=700/(2*0.514)=681s >> 90，全程不过孔也不 ARM
    recs = _approach_recs(north, "6001", direction="upstream", start_distance_m=700,
                          speed_knots=2.0, step_sec=5, n=20)
    arms = _run(det, recs)
    assert arms == []


# ---- 停船 ----
def test_stopped_ship_no_arm():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(), "south": _params()})
    ts0 = int(time.time() * 1000)
    lon, lat = _axis_to_lonlat(north, north.nav_along - 400)
    recs = [AisRecord(mmsi="7001", lon=lon, lat=lat, speed=0.0, course=0.0,
                      ais_timestamp=ts0 + i * 3000, source_topic="t") for i in range(15)]
    arms = _run(det, recs)
    assert arms == []


# ---- 掉头 ----
def test_turnaround_before_arm_no_arm():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(arm_eta_sec=30), "south": _params()})
    # 趋近到距孔 200m（ETA=200/5.14=39s > 30，未 ARM），然后掉头远离
    ts0 = int(time.time() * 1000)
    recs = []
    vel = 10.0 * KNOTS_TO_MPS
    start = north.nav_along - 700
    for i in range(24):  # 趋近 72s，到距孔 ~700-10.29*24=453m... 调整
        along = start + vel * (i * 3)
        lon, lat = _axis_to_lonlat(north, along)
        recs.append(AisRecord(mmsi="8001", lon=lon, lat=lat, speed=10.0, course=0.0,
                              ais_timestamp=ts0 + i * 3000, source_topic="t"))
    # 掉头远离
    for i in range(24, 48):
        along = start + vel * (24 * 3) - vel * ((i - 24) * 3)
        lon, lat = _axis_to_lonlat(north, along)
        recs.append(AisRecord(mmsi="8001", lon=lon, lat=lat, speed=10.0, course=180.0,
                              ais_timestamp=ts0 + i * 3000, source_topic="t"))
    arms = _run(det, recs)
    assert arms == [], f"unexpected arms: {arms}"


# ---- 过孔后冷却 ----
def test_cooldown_after_crossing():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(cooldown_sec=300), "south": _params()})
    recs = _approach_recs(north, "9001", direction="upstream", speed_knots=10.0, step_sec=3, n=80)
    arms = _run(det, recs)
    assert len(arms) == 1
    # 过孔后冷却内（同船反向趋近）不应再 ARM
    last_ts = recs[-1].ais_timestamp
    recs2 = _approach_recs(north, "9001", direction="downstream", start_distance_m=500,
                           speed_knots=10.0, step_sec=3, n=30, ts0=last_ts + 3000)
    arms2 = _run(det, recs2)
    assert arms2 == [], f"re-armed within cooldown: {arms2}"
    # 冷却结束后（>300s）新一次趋近应能重新 ARM
    recs3 = _approach_recs(north, "9001", direction="upstream", start_distance_m=600,
                           speed_knots=10.0, step_sec=3, n=80, ts0=last_ts + 360000)
    arms3 = _run(det, recs3)
    assert len(arms3) == 1, f"expected re-arm after cooldown, got {arms3}"


# ---- north/south 隔离 ----
def test_north_south_param_isolation():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={
        "north": _params(arm_eta_sec=90, max_distance_m=1200),
        "south": _params(arm_eta_sec=120, max_distance_m=1200),
    })
    recs_n = _approach_recs(north, "1101", direction="upstream", speed_knots=10.0, step_sec=3)
    arms_n = _run(det, recs_n)
    assert len(arms_n) == 1 and arms_n[0].bridge == "north"


# ---- 同 MMSI 不同桥 ----
def test_same_mmsi_different_bridge():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    south = next(g for g in gates if g.bridge == "south")
    det = ApproachDetector(gates=gates, params={"north": _params(), "south": _params()})
    recs = _approach_recs(north, "1200", direction="upstream", speed_knots=10.0, step_sec=3, n=80)
    recs += _approach_recs(south, "1200", direction="downstream", speed_knots=10.0, step_sec=3, n=80,
                           ts0=recs[-1].ais_timestamp + 60000)
    arms = _run(det, recs)
    bridges = {a.bridge for a in arms}
    assert bridges == {"north", "south"}
    assert len(arms) == 2


# ---- ETA ----
def test_eta_reasonable():
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    det = ApproachDetector(gates=gates, params={"north": _params(arm_eta_sec=90), "south": _params()})
    recs = _approach_recs(north, "1301", direction="upstream", speed_knots=10.0, step_sec=3, n=80)
    arms = _run(det, recs)
    assert len(arms) == 1
    a = arms[0]
    # ETA 应接近 arm_eta_sec（<=90 且因步进略小于 90）
    assert 0 < a.eta_sec <= 90
    # distance / (speed*0.514) 近似 ETA
    expected = a.distance_to_gate_m / (10.0 * KNOTS_TO_MPS)
    assert abs(a.eta_sec - expected) < 1.0


# ---- Replay 提前量 ----
def test_replay_lead_time():
    """多船真实速率回放：Approach 全部早于 Crossing，无 missing/false arm。"""
    gates = _gates()
    north = next(g for g in gates if g.bridge == "north")
    south = next(g for g in gates if g.bridge == "south")
    params = {"north": _params(arm_eta_sec=90), "south": _params(arm_eta_sec=120)}
    adet = ApproachDetector(gates=gates, params=params)
    cdet = CrossingDetector(gates=gates, min_crossing_interval_sec=5, min_displacement_m=5)
    store = InMemoryCrossingStore()

    ts0 = int(time.time() * 1000)
    fleet = [
        (north, "2101", "upstream", 10.0, 3, 700),
        (north, "2102", "downstream", 14.0, 3, 900),
        (south, "2201", "upstream", 8.0, 4, 1000),
        (south, "2202", "downstream", 12.0, 3, 1100),
    ]
    all_recs = []
    t = ts0
    for gate, mmsi, direction, spd, step, dist in fleet:
        all_recs += _approach_recs(gate, mmsi, direction=direction, speed_knots=spd,
                                   step_sec=step, start_distance_m=dist, n=120, ts0=t)
        t += 600000
    # 按时间排序后喂给两个检测器（同一流）
    all_recs.sort(key=lambda r: r.ais_timestamp)

    arms = []
    for r in all_recs:
        a = adet.on_record(r)
        if a:
            arms.append(a)
        c = cdet.on_record(r)
        if c:
            store.write(c)

    assert len(store.events) == 4, f"expected 4 crossings, got {len(store.events)}"
    amap = {(a.mmsi, a.bridge): a for a in arms}
    leads = []
    for c in store.events:
        a = amap.get((c.mmsi, c.bridge))
        assert a is not None, f"missing approach for {c.bridge} mmsi={c.mmsi}"
        lead = (c.nav_hole_ts_ms - a.trigger_ts_ms) / 1000.0
        assert lead > 0, f"approach not before crossing for {c.mmsi}"
        leads.append(lead)
    # 无 false arm：arm 数 == crossing 数
    assert len(arms) == len(store.events), f"false/extra arms: {len(arms)} vs {len(store.events)}"
    # 提前量应接近各桥 arm_eta_sec（受步进量化影响有容差）
    for c in store.events:
        a = amap[(c.mmsi, c.bridge)]
        target = 90 if c.bridge == "north" else 120
        lead = (c.nav_hole_ts_ms - a.trigger_ts_ms) / 1000.0
        # lead ≈ arm_eta_sec + CrossingDetector 沿轴 50m 带宽过孔延迟（~speed 相关）
        assert target - 20 < lead < target + 25, f"lead {lead} out of range for {c.mmsi} (target {target})"


# ---- 0.4.0 新增：approach detector 透传 ship_type 到 ApproachEvent ----

def test_approach_event_carries_ship_type():
    """ApproachEvent 必须携带 ship_type（0=未知/缺 Type 5；非 0=来自 AIS 报）。"""
    from bridge_crossing.models import ApproachEvent, AisRecord
    # 模拟：tug 通过 north
    north = _gates()[0]
    recs = _approach_recs(north, "413999999", direction="upstream", speed_knots=10.0, n=80)
    # 在每个 rec 上注入 ship_type
    for r in recs:
        r.ship_type = 52  # tug
    params = {"north": _params(arm_eta_sec=90)}
    adet = ApproachDetector(gates=[north], params=params)
    armed = None
    for r in recs:
        ev = adet.on_record(r)
        if ev:
            armed = ev
            break
    assert armed is not None
    assert int(armed.ship_type) == 52, f"expected ship_type=52, got {armed.ship_type}"


def test_approach_event_ship_type_zero_when_no_type5():
    """缺 Type 5 时：AisRecord.ship_type=0 → ApproachEvent.ship_type=0。"""
    north = _gates()[0]
    recs = _approach_recs(north, "413999998", direction="upstream", speed_knots=10.0, n=80)
    # 不设置 ship_type（保持默认 0）
    params = {"north": _params(arm_eta_sec=90)}
    adet = ApproachDetector(gates=[north], params=params)
    armed = None
    for r in recs:
        ev = adet.on_record(r)
        if ev:
            armed = ev
            break
    assert armed is not None
    assert int(armed.ship_type) == 0
