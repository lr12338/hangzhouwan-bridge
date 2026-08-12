#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bridge-ctl: 杭州湾大桥过桥检测服务 运维 CLI。

子命令：
  start / stop / restart / enable / disable
  status          systemctl is-active + 关键计数
  health          通过 control socket 查询健康 (json|text)
  stats           统计聚合 (json|table)
  events          最近事件 (--n 20 --bridge north --direction upstream)
  approach        最近趋近预警/抓拍ARM (--n 20 --json)
  inspect MMSI    查询单船已知事件
  logs            journalctl -u hangzhouwan-bridge (-n 200 -f)
  preflight       启动前自检 (YAML / env / 网络 / 写权限)
  version
"""
import argparse
import json
import os
import subprocess
import sys
import time

# 让脚本可直接运行：把项目根目录加入 sys.path
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from bridge_crossing import __version__
from bridge_crossing.config import BridgeCrossingConfig
from bridge_crossing.control import ControlClient

SERVICE_NAME = "hangzhouwan-bridge.service"
DEFAULT_CONFIG = os.environ.get("BRIDGE_CONFIG", "/etc/hangzhouwan/bridge.yaml")
DEFAULT_SOCKET = os.environ.get("BRIDGE_CONTROL_SOCKET", "/run/hangzhouwan/bridge.sock")
JOURNAL_UNIT = "hangzhouwan-bridge"


def run(cmd, timeout=10, check=False, capture=True):
    try:
        r = subprocess.run(
            cmd, shell=True, capture_output=capture, text=True, timeout=timeout
        )
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:
        return 1, "", str(e)


def systemctl(*args):
    return run(f"systemctl {' '.join(args)} {SERVICE_NAME}", timeout=15)


def fmt_table(rows, headers):
    widths = [max(len(str(h)), max((len(str(r[i])) for r in rows), default=0)) for i, h in enumerate(headers)]
    line = "  ".join(str(h).ljust(w) for h, w in zip(headers, widths))
    sep = "  ".join("-" * w for w in widths)
    body = "\n".join("  ".join(str(r[i]).ljust(w) for i, w in enumerate(widths)) for r in rows)
    return f"{line}\n{sep}\n{body}"


def cmd_start(args):
    rc, _, err = systemctl("start")
    if rc == 0:
        print(f"started {SERVICE_NAME}")
    else:
        print(f"start failed (rc={rc}): {err}", file=sys.stderr)
    return 0 if rc == 0 else 1


def cmd_stop(args):
    rc, _, err = systemctl("stop")
    if rc == 0:
        print(f"stopped {SERVICE_NAME}")
    else:
        print(f"stop failed (rc={rc}): {err}", file=sys.stderr)
    return 0 if rc == 0 else 1


def cmd_restart(args):
    rc, _, err = systemctl("restart")
    if rc == 0:
        print(f"restarted {SERVICE_NAME}")
    else:
        print(f"restart failed (rc={rc}): {err}", file=sys.stderr)
    return 0 if rc == 0 else 1


def cmd_enable(args):
    rc, _, err = systemctl("enable")
    print(f"enable rc={rc} {err}" if err else f"enabled {SERVICE_NAME}")
    return 0 if rc == 0 else 1


def cmd_disable(args):
    rc, _, err = systemctl("disable")
    print(f"disable rc={rc} {err}" if err else f"disabled {SERVICE_NAME}")
    return 0 if rc == 0 else 1


def cmd_status(args):
    rc_a, out_a, _ = systemctl("is-active")
    rc_e, out_e, _ = systemctl("is-enabled")
    print(f"=== {SERVICE_NAME} ===")
    print(f"  active:   {out_a or '(unknown)'}")
    print(f"  enabled:  {out_e or '(unknown)'}")
    # 尝试读 health socket
    if os.path.exists(DEFAULT_SOCKET):
        try:
            cli = ControlClient(DEFAULT_SOCKET, timeout=2.0)
            h = cli.call("status")
            print(f"  health:   {h.get('status', '?')}  (uptime={h.get('uptime_s', '?')}s)")
            print(f"  events:   today={h.get('events_today', 0)} total={h.get('events_total', 0)}")
            print(f"  source:   mqtt_connected={h.get('mqtt_connected')} received={h.get('mqtt_received', 0)} decoded={h.get('mqtt_decoded', 0)}")
            print(f"  states:   {h.get('detector_states', 0)}")
        except Exception as e:
            print(f"  socket:   unreachable ({e})")
    else:
        print(f"  socket:   {DEFAULT_SOCKET} (not present)")
    return 0


def cmd_health(args):
    if not os.path.exists(DEFAULT_SOCKET):
        print(f"control socket not found: {DEFAULT_SOCKET}", file=sys.stderr)
        return 1
    try:
        cli = ControlClient(DEFAULT_SOCKET, timeout=3.0)
        h = cli.call("health")
        if args.json:
            print(json.dumps(h, ensure_ascii=False, indent=2))
        else:
            print(f"status        = {h.get('status', '?')}")
            print(f"uptime        = {h.get('uptime_s', '?')}s")
            print(f"version       = {h.get('version', '?')}")
            print(f"mqtt_connected= {h.get('mqtt_connected')}")
            print(f"records_seen  = {h.get('records_seen', 0)}")
            print(f"events_today  = {h.get('events_today', 0)}")
            print(f"events_total  = {h.get('events_total', 0)}")
        return 0 if h.get("status") in ("HEALTHY", "DEGRADED", "STARTING") else 1
    except Exception as e:
        print(f"health query failed: {e}", file=sys.stderr)
        return 1


def cmd_stats(args):
    if not os.path.exists(DEFAULT_SOCKET):
        print(f"control socket not found", file=sys.stderr); return 1
    try:
        cli = ControlClient(DEFAULT_SOCKET, timeout=5.0)
        s = cli.call("stats")
        if args.json:
            print(json.dumps(s, ensure_ascii=False, indent=2))
            return 0
        print(f"events_total = {s.get('events_total', 0)}")
        print(f"uptime_s     = {s.get('uptime_s', 0)}")
        print(f"by_bridge    = {s.get('by_bridge', {})}")
        print(f"by_direction = {s.get('by_direction', {})}")
        bd = s.get("by_bridge_direction", {})
        if bd:
            print("by_bridge_direction:")
            for k, v in sorted(bd.items()):
                print(f"  {k:25s} {v}")
        top = s.get("top_ships", [])
        if top:
            print("top_ships:")
            print(fmt_table(
                [(t["mmsi"], t.get("name", "")[:30], t["count"]) for t in top],
                ["MMSI", "name", "count"],
            ))
        buckets = s.get("hourly", [])
        if buckets:
            print("hourly:")
            for b in buckets[-12:]:
                print(f"  {b['bucket']} {b['count']}")
        return 0
    except Exception as e:
        print(f"stats query failed: {e}", file=sys.stderr)
        return 1


def cmd_events(args):
    if not os.path.exists(DEFAULT_SOCKET):
        print(f"control socket not found", file=sys.stderr); return 1
    try:
        cli = ControlClient(DEFAULT_SOCKET, timeout=5.0)
        r = cli.call("events", n=args.n, bridge=args.bridge or "", direction=args.direction or "")
        items = r.get("recent", [])
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
            return 0
        if not items:
            print("(no events)")
            return 0
        rows = [
            (
                time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(e["nav_hole_ts_ms"] / 1000)),
                e["bridge"],
                e["direction"],
                e["mmsi"],
                (e.get("ship_name") or "")[:30],
                f"{e.get('lat_at_crossing', 0):.4f}",
                f"{e.get('lon_at_crossing', 0):.4f}",
                f"{e.get('speed_at_crossing', 0):.1f}",
            )
            for e in items
        ]
        print(fmt_table(rows, ["time_utc", "bridge", "dir", "mmsi", "name", "lat", "lon", "spd"]))
        return 0
    except Exception as e:
        print(f"events query failed: {e}", file=sys.stderr)
        return 1


def cmd_approach(args):
    if not os.path.exists(DEFAULT_SOCKET):
        print("control socket not found", file=sys.stderr); return 1
    try:
        cli = ControlClient(DEFAULT_SOCKET, timeout=5.0)
        r = cli.call("approach", n=args.n)
        if r.get("error"):
            print(f"server error: {r.get('error')}", file=sys.stderr); return 1
        items = r.get("recent", [])
        if args.json:
            print(json.dumps({"total": r.get("total", 0), "recent": items}, ensure_ascii=False, indent=2))
            return 0
        print(f"approach_total = {r.get('total', 0)}")
        if not items:
            print("(no approach events)")
            return 0
        rows = [
            (
                time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(e["trigger_ts_ms"] / 1000)),
                e["bridge"], e["direction"], e["mmsi"],
                (e.get("ship_name") or "")[:24],
                f"{e.get('distance_to_gate_m', 0):.0f}",
                f"{e.get('eta_sec', 0):.0f}",
                e.get("state", ""),
            )
            for e in items
        ]
        print(fmt_table(rows, ["time_utc", "bridge", "dir", "mmsi", "name", "dist_m", "eta_s", "state"]))
        return 0
    except Exception as e:
        print(f"approach query failed: {e}", file=sys.stderr)
        return 1


def cmd_capture(args):
    """抓拍触发子系统状态（capture trigger client -> bridge_capture_app UDS）。"""
    if not os.path.exists(DEFAULT_SOCKET):
        print("control socket not found", file=sys.stderr); return 1
    try:
        cli = ControlClient(DEFAULT_SOCKET, timeout=5.0)
        r = cli.call("capture")
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return 0
        print(f"enabled            = {r.get('enabled', False)}")
        print(f"socket_path        = {r.get('socket_path', '?')}")
        print(f"socket_available   = {r.get('socket_available', '?')}")
        print(f"worker_alive       = {r.get('worker_alive', '?')}")
        print(f"armed_total(成功)  = {r.get('armed_total', 0)}")
        print(f"failed_total(失败) = {r.get('failed_total', 0)}")
        print(f"dropped_total(丢弃)= {r.get('dropped_total', 0)}")
        print(f"pending_keys       = {r.get('pending_keys', 0)}")
        print(f"queue              = {r.get('queue_used', 0)}/{r.get('queue_size', 0)}")
        return 0
    except Exception as e:
        print(f"capture query failed: {e}", file=sys.stderr)
        return 1


def cmd_inspect(args):
    if not args.mmsi:
        print("usage: bridge-ctl inspect MMSI", file=sys.stderr); return 1
    if not os.path.exists(DEFAULT_SOCKET):
        print(f"control socket not found", file=sys.stderr); return 1
    try:
        cli = ControlClient(DEFAULT_SOCKET, timeout=5.0)
        r = cli.call("inspect", mmsi=args.mmsi)
        items = r.get("events", [])
        if args.json:
            print(json.dumps(items, ensure_ascii=False, indent=2))
            return 0
        print(f"=== MMSI {args.mmsi} ===  events={len(items)}")
        for e in items:
            print(f"  {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(e['nav_hole_ts_ms']/1000))}  "
                  f"{e['bridge']} {e['direction']}  "
                  f"({e.get('lat_at_crossing',0):.4f},{e.get('lon_at_crossing',0):.4f})  "
                  f"name={e.get('ship_name','')!r}")
        return 0
    except Exception as e:
        print(f"inspect failed: {e}", file=sys.stderr); return 1


def cmd_logs(args):
    cmd = f"journalctl -u {JOURNAL_UNIT} -n {args.n} --no-pager"
    if args.follow:
        cmd += " -f"
    os.system(cmd)
    return 0


def cmd_preflight(args):
    print("=== preflight ===")
    # 1) config
    cfg_path = args.config or os.environ.get("BRIDGE_CONFIG", DEFAULT_CONFIG)
    print(f"  config:        {cfg_path}  ", end="")
    if os.path.isfile(cfg_path):
        print("[OK]")
        try:
            cfg = BridgeCrossingConfig.load(cfg_path)
            print(f"    bridges:     {list(cfg.bridges.keys())}")
            print(f"    source:      {cfg.source_kind}")
            print(f"    mqtt host:   {cfg.mqtt.host}:{cfg.mqtt.port} user={cfg.mqtt.username}")
            print(f"    output_dir:  {cfg.storage.output_dir}")
            print(f"    control:     {cfg.control.socket_path}")
        except Exception as e:
            print(f"[FAIL] {e}")
            return 1
    else:
        print(f"[MISSING] (will use env-only)")
        cfg = BridgeCrossingConfig()
    # 2) env
    env_keys = [k for k in os.environ if k.startswith("BRIDGE_")]
    print(f"  env:           {len(env_keys)} BRIDGE_* keys  {env_keys[:5]}")
    # 3) 网络 (TCP 到 broker)
    print(f"  broker TCP:    {cfg.mqtt.host}:{cfg.mqtt.port}  ", end="")
    rc, _, _ = run(f"python3 -c \"import socket; s=socket.create_connection(('{cfg.mqtt.host}',{cfg.mqtt.port}),timeout=3); s.close()\"", timeout=5)
    print("[OK]" if rc == 0 else f"[FAIL rc={rc}]")
    # 4) 写权限
    out = cfg.storage.output_dir
    try:
        os.makedirs(out, exist_ok=True)
        test = os.path.join(out, ".bridge-ctl-preflight")
        with open(test, "w") as f: f.write("ok")
        os.unlink(test)
        print(f"  output dir:    {out}  [OK writable]")
    except Exception as e:
        print(f"  output dir:    {out}  [FAIL {e}]")
        return 1
    # 5) control socket 目录
    sock_dir = os.path.dirname(cfg.control.socket_path)
    if not os.path.isdir(sock_dir):
        print(f"  socket dir:    {sock_dir}  [MISSING - will be created on start]")
    else:
        print(f"  socket dir:    {sock_dir}  [OK]")
    print("=== preflight done ===")
    return 0


def cmd_version(args):
    print(f"bridge-ctl {__version__}")
    return 0


def cmd_reload(args):
    if not os.path.exists(DEFAULT_SOCKET):
        print(f"control socket not found", file=sys.stderr); return 1
    cli = ControlClient(DEFAULT_SOCKET, timeout=3.0)
    r = cli.call("reload")
    print(json.dumps(r, ensure_ascii=False))
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="bridge-ctl", description="Hangzhouwan bridge service CLI")
    p.add_argument("--config", default=None, help="config path (default: env BRIDGE_CONFIG or /etc/hangzhouwan/bridge.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start", help="start service via systemd")
    s.set_defaults(func=cmd_start)
    s = sub.add_parser("stop", help="stop service")
    s.set_defaults(func=cmd_stop)
    s = sub.add_parser("restart", help="restart service")
    s.set_defaults(func=cmd_restart)
    s = sub.add_parser("enable", help="enable at boot")
    s.set_defaults(func=cmd_enable)
    s = sub.add_parser("disable", help="disable at boot")
    s.set_defaults(func=cmd_disable)
    s = sub.add_parser("status", help="show service status + key counters")
    s.set_defaults(func=cmd_status)
    s = sub.add_parser("health", help="query health via control socket")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_health)
    s = sub.add_parser("stats", help="show aggregate stats")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_stats)
    s = sub.add_parser("events", help="list recent events")
    s.add_argument("-n", type=int, default=20)
    s.add_argument("-b", "--bridge", default="")
    s.add_argument("-d", "--direction", default="")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_events)
    s = sub.add_parser("approach", help="list recent approach (capture ARM) events")
    s.add_argument("-n", "--n", dest="n", type=int, default=20)
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_approach)
    s = sub.add_parser("capture", help="capture trigger subsystem status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_capture)
    s = sub.add_parser("inspect", help="inspect MMSI history")
    s.add_argument("mmsi", help="MMSI to inspect")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_inspect)
    s = sub.add_parser("logs", help="tail journald logs")
    s.add_argument("-n", type=int, default=200)
    s.add_argument("-f", "--follow", action="store_true")
    s.set_defaults(func=cmd_logs)
    s = sub.add_parser("reload", help="request config reload via socket")
    s.set_defaults(func=cmd_reload)
    s = sub.add_parser("preflight", help="pre-start checks")
    s.set_defaults(func=cmd_preflight)
    s = sub.add_parser("version", help="print version")
    s.set_defaults(func=cmd_version)
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.config:
        os.environ["BRIDGE_CONFIG"] = args.config
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
