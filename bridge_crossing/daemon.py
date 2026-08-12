#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""杭州湾大桥过桥检测服务 - 长驻 daemon 入口。

使用::

    python3 -m bridge_crossing.daemon [--config /etc/hangzhouwan/bridge.yaml]

进程模型：单进程，包含 AIS 消费线程 + Unix socket accept 线程。
SIGTERM/SIGINT 触发优雅退出。
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time
from collections import deque
from typing import Optional

from . import __version__
from .models import ApproachEvent
from .config import BridgeCrossingConfig
from .control import ControlServer
from .approach import ApproachDetector
from .capture_trigger import CaptureTriggerClient
from .detector import CrossingDetector
from .models import ApproachEvent
from .persistence import CrossingStore, JsonlRollingStore
from .service import BridgeCrossingService
from .sources import AisSource
from .stats import EventStats
from .store_alerts import AlertStore

_LOG = logging.getLogger("bridge_crossing.daemon")


class DaemonContext:
    """daemon 运行时上下文：聚合 stats / control / alerts / service。"""

    def __init__(self, config: BridgeCrossingConfig):
        self.config = config
        self.stats = EventStats()
        self.alerts: Optional[AlertStore] = None
        self.control: Optional[ControlServer] = None
        self.service: Optional[BridgeCrossingService] = None
        self.store: Optional[CrossingStore] = None
        self._stop = threading.Event()
        self._reload_event = threading.Event()
        self._stats_thread: Optional[threading.Thread] = None
        self._mqtt_connected = False
        self._mqtt_received = 0
        self._mqtt_decoded = 0
        self._mqtt_dropped = 0
        self._records_seen = 0
        self._disk_full = False
        self._approach_total = 0
        self._approach_recent: deque = deque(maxlen=50)
        self.capture_trigger: Optional[CaptureTriggerClient] = None

    # ---- 生命周期 ----
    def install_signal_handlers(self) -> None:
        def _handler(signum, frame):
            _LOG.info("signal %s received; stopping", signum)
            self.request_stop()

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):
                pass
        try:
            signal.signal(signal.SIGUSR1, lambda s, f: self._reload_event.set())
        except (ValueError, OSError):
            pass

    def request_stop(self) -> None:
        self._stop.set()
        if self.service is not None:
            self.service.stop()

    def run(self) -> int:
        self.install_signal_handlers()
        _LOG.info(
            "daemon start | version=%s env=%s config_source=%s",
            __version__, self.config.environment, self.config.config_source,
        )

        # 告警
        if self.config.alerts.enabled:
            self.alerts = AlertStore(
                output_dir=self.config.alerts.output_dir or self.config.storage.output_dir,
                filename_template=self.config.alerts.filename_template,
            )
        else:
            self.alerts = None

        # 主存储
        self.store = JsonlRollingStore(
            output_dir=self.config.storage.output_dir,
            filename_template=self.config.storage.filename_template,
            rotation_tz=self.config.storage.rotation_tz,
            flush_every=self.config.storage.flush_every,
        )

        # 控制面
        if self.config.control.enabled:
            self.control = ControlServer(
                socket_path=self.config.control.socket_path,
                socket_mode=self.config.control.socket_mode,
            )
            self._bind_control_handlers()
            try:
                self.control.start()
            except Exception as e:
                _LOG.error("control server failed to start: %s", e)
                self.cleanup()
                return 1

        # 主服务
        self.service = BridgeCrossingService(
            config=self.config,
            store=self.store,
            on_event=self._on_event,
            on_source_status=self._on_source_status,
            on_approach=self._on_approach,
        )
        # 抓拍触发客户端（capture app 不可用时仅 warning，不影响 AIS 检测）
        if self.config.capture.enabled:
            self.capture_trigger = CaptureTriggerClient(
                socket_path=self.config.capture.socket_path,
                enabled=True,
                timeout=self.config.capture.timeout_sec,
            )
            _LOG.info("capture trigger enabled -> %s", self.config.capture.socket_path)

        # 周期统计日志
        self._stats_thread = threading.Thread(
            target=self._stats_loop, name="bridge-stats-loop", daemon=True
        )
        self._stats_thread.start()
        try:
            self.service.run()
        except KeyboardInterrupt:
            self.request_stop()
        finally:
            self.cleanup()
        return 0

    def cleanup(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        if self.capture_trigger is not None:
            try:
                self.capture_trigger.stop()
            except Exception as e:
                _LOG.warning("capture trigger stop failed: %s", e)
        if self.service is not None:
            self.service.stop()
        if self.control is not None:
            self.control.stop()
        if self.store is not None:
            try:
                self.store.close()
            except Exception:
                pass
        if self.alerts is not None:
            try:
                self.alerts.close()
            except Exception:
                pass
        _LOG.info("daemon stopped cleanly")

    # ---- 事件回调 ----
    def _on_event(self, event) -> None:
        self.stats.record_event(event)
        if self.capture_trigger is not None:
            try:
                self.capture_trigger.confirm_crossing(event.mmsi, event.bridge)
            except Exception:
                pass
        # 每 N 条日志一行采样
        if self.config.daemon.event_log_every > 0:
            if self.stats.total() % self.config.daemon.event_log_every == 0:
                _LOG.info(
                    "crossing sample | bridge=%s direction=%s mmsi=%s name=%s",
                    event.bridge, event.direction, event.mmsi, event.ship_name,
                )
        if self.alerts is not None and self.config.alerts.enabled:
            try:
                self.alerts.write_crossing(event)
            except OSError as e:
                _LOG.error("alerts write failed (disk full?): %s", e)
                self._disk_full = True
            except Exception as e:
                _LOG.exception("alerts write unexpected error: %s", e)

    def _on_approach(self, event: ApproachEvent) -> None:
        self._approach_total += 1
        self._approach_recent.append(event.to_dict())
        _LOG.info(
            "approach arm | bridge=%s direction=%s mmsi=%s dist=%.0fm eta=%.0fs",
            event.bridge, event.direction, event.mmsi,
            event.distance_to_gate_m, event.eta_sec,
        )
        if self.capture_trigger is not None:
            try:
                self.capture_trigger.on_approach(event)
            except Exception as e:
                _LOG.warning("capture trigger on_approach failed: %s", e)

    def _on_source_status(self, status: dict) -> None:
        self._mqtt_connected = bool(status.get("connected"))
        self._mqtt_received = int(status.get("received", 0))
        self._mqtt_decoded = int(status.get("decoded", 0))
        self._mqtt_dropped = int(status.get("dropped", 0))
        self._records_seen = self.service.records_seen if self.service else 0

    # ---- 控制面 ----
    def _bind_control_handlers(self) -> None:
        c = self.control

        def health(req: dict) -> dict:
            return {
                "status": self._health_status(),
                "uptime_s": round(time.time() - self.service.start_time if self.service else 0, 1),
                "version": __version__,
                "mqtt_connected": self._mqtt_connected,
                "mqtt_received": self._mqtt_received,
                "mqtt_decoded": self._mqtt_decoded,
                "mqtt_dropped": self._mqtt_dropped,
                "records_seen": self._records_seen,
                "events_today": self.stats.events_today(),
                "events_total": self.stats.total(),
                "approach_total": self._approach_total,
                "approach_enabled": self.config.approach.enabled,
                "capture": self.capture_trigger.stats() if self.capture_trigger else {"enabled": False},
                "capture_trigger_enabled": self.capture_trigger is not None and self.capture_trigger.enabled,
                "capture_trigger_success": (self.capture_trigger.stats()["armed_total"] if self.capture_trigger else 0),
                "capture_trigger_failed": (self.capture_trigger.stats()["failed_total"] if self.capture_trigger else 0),
                "capture_socket_available": os.path.exists(self.config.capture.socket_path) if self.config.capture.enabled else False,
                "detector_states": self.service.detector.state_count() if self.service else 0,
                "config_source": self.config.config_source,
                "control_socket": self.config.control.socket_path if self.config.control.enabled else None,
            }

        def status(req: dict) -> dict:
            h = health(req)
            h["store"] = self.store.stats() if self.store else {}
            h["alerts"] = self.alerts.stats() if self.alerts else {}
            return h

        def stats(req: dict) -> dict:
            return self.stats.snapshot()

        def events(req: dict) -> dict:
            n = int((req or {}).get("n", 50))
            bridge = (req or {}).get("bridge")
            direction = (req or {}).get("direction")
            items = self.stats.recent_events(max(1, n * 4))
            if bridge:
                items = [e for e in items if e.get("bridge") == bridge]
            if direction:
                items = [e for e in items if e.get("direction") == direction]
            return {"recent": items[-n:], "count": len(items)}

        def inspect(req: dict) -> dict:
            mmsi = (req or {}).get("mmsi", "")
            return {"mmsi": mmsi, "events": self.stats.events_for_mmsi(str(mmsi))}

        def reload(req: dict) -> dict:
            self._reload_event.set()
            return {"reloaded": True, "note": "config reload requested (next loop iteration)"}

        c.set_handler("health", health)
        c.set_handler("status", status)
        c.set_handler("stats", stats)
        c.set_handler("events", events)
        c.set_handler("inspect", inspect)
        def approach(req: dict) -> dict:
            n = int((req or {}).get("n", 20))
            items = list(self._approach_recent)[-max(1, n):]
            return {"total": self._approach_total, "recent": items, "count": len(items)}

        c.set_handler("approach", approach)
        def capture(req: dict) -> dict:
            if self.capture_trigger is not None:
                return self.capture_trigger.stats()
            return {"enabled": False}

        c.set_handler("capture", capture)
        c.set_handler("reload", reload)

    def _health_status(self) -> str:
        if not self._mqtt_connected and self.stats.total() == 0:
            return "STARTING"
        if not self._mqtt_connected:
            return "DEGRADED"
        if self._disk_full:
            return "DEGRADED"
        return "HEALTHY"

    # ---- 周期 ----
    def _stats_loop(self) -> None:
        interval = max(5, int(self.config.daemon.stats_log_interval_sec))
        while not self._stop.is_set():
            time.sleep(interval)
            if self._stop.is_set():
                break
            try:
                snap = self.stats.snapshot()
                _LOG.info(
                    "stats | events=%d today=%d by_bridge=%s by_dir=%s top=%s",
                    snap["events_total"], snap["events_today"],
                    snap["by_bridge"], snap["by_direction"],
                    [(s["mmsi"], s["count"]) for s in snap["top_ships"][:3]],
                )
            except Exception as e:
                _LOG.warning("stats loop error: %s", e)
            if self._reload_event.is_set():
                _LOG.info("reload requested (SIGUSR1 or socket reload)")
                self._reload_event.clear()


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Hangzhou Bay bridge crossing daemon")
    p.add_argument("--config", default=None, help="path to bridge.yaml")
    p.add_argument("--once", action="store_true", help="exit after one second (smoke test)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s | %(message)s",
    )
    if args.config:
        os.environ["BRIDGE_CONFIG"] = args.config
    cfg = BridgeCrossingConfig.load(args.config)
    ctx = DaemonContext(cfg)
    if args.once:
        ctx.install_signal_handlers()
        ctx.run.__wrapped__ if False else None  # noop
        # 1s 烟雾测试：直接初始化并退出
        _LOG.info("once mode: init only, exiting")
        if cfg.control.enabled:
            srv = ControlServer(cfg.control.socket_path, cfg.control.socket_mode)
            srv.start()
            time.sleep(0.5)
            srv.stop()
        return 0
    return ctx.run()


if __name__ == "__main__":
    raise SystemExit(main())
