# -*- coding: utf-8 -*-
"""服务编排：source → detector → store 三段式装配 + 可选回调。"""
from __future__ import annotations

import logging
import signal
import threading
import time
from typing import Callable, Optional

from .approach import ApproachDetector
from .config import BridgeCrossingConfig
from .detector import CrossingDetector
from .models import CrossingEvent, ApproachEvent
from .persistence import CrossingStore
from .sources import AisSource, build_source

_LOG = logging.getLogger("bridge_crossing.service")


class BridgeCrossingService:
    """将数据源、检测器、存储器三段连接。"""

    def __init__(
        self,
        config: BridgeCrossingConfig,
        store: CrossingStore,
        source: Optional[AisSource] = None,
        on_event: Optional[Callable[[CrossingEvent], None]] = None,
        on_source_status: Optional[Callable[[dict], None]] = None,
        on_approach: Optional[Callable[[ApproachEvent], None]] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.detector = CrossingDetector(
            gates=config.build_gates(),
            min_crossing_interval_sec=config.gate.min_crossing_interval_sec,
            min_displacement_m=config.gate.min_displacement_m,
        )
        self.approach_detector: Optional[ApproachDetector] = (
            ApproachDetector(
                gates=config.build_gates(),
                params=config.approach.build_params(),
            ) if config.approach.enabled else None
        )
        self.source: AisSource = source or self._build_default_source()
        self.on_event = on_event
        self.on_source_status = on_source_status
        self.on_approach = on_approach
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.events_count = 0
        self.approach_count = 0
        self.records_seen = 0
        self.start_time = time.time()
        self._setup_logging()

    def _setup_logging(self) -> None:
        level = getattr(logging, self.config.log_level.upper(), logging.INFO)
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s %(name)s | %(message)s",
        )

    def _build_default_source(self) -> AisSource:
        if self.config.source_kind == "replay":
            return build_source("replay", paths=self.config.replay_paths)
        if self.config.source_kind == "stub":
            return build_source("stub", records=[])
        m = self.config.mqtt
        return build_source(
            "mqtt",
            host=m.host, port=m.port,
            client_id=m.client_id,
            username=m.username, password=m.password,
            topics=m.topics,
            keepalive=m.keepalive,
            reconnect_sec=m.reconnect_sec,
        )

    # ---- 生命周期 ----
    def install_signal_handlers(self) -> None:
        def _handler(signum, frame):
            _LOG.info("signal %s received; stopping", signum)
            self.stop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _handler)
            except (ValueError, OSError):
                pass

    def start_async(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="bridge-crossing", daemon=True)
        self._thread.start()

    def run(self) -> None:
        self.install_signal_handlers()
        self._run()

    def stop(self) -> None:
        self._stop.set()
        try:
            self.source.stop()
        except Exception:
            pass
        try:
            self.store.flush()
        except Exception:
            pass

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread:
            self._thread.join(timeout=timeout)

    # ---- 核心循环 ----
    def _run(self) -> None:
        _LOG.info(
            "service start: source=%s, bridges=%s",
            self.config.source_kind, list(self.config.bridges.keys()),
        )
        last_stats_t = 0.0
        last_source_status_t = 0.0
        try:
            for rec in self.source.stream():
                if self._stop.is_set():
                    break
                self.records_seen += 1
                event = self.detector.on_record(rec)
                if event is not None:
                    if self.store.write(event):
                        self.events_count += 1
                        _LOG.info(
                            "crossing | bridge=%s direction=%s mmsi=%s name=%s ts=%d",
                            event.bridge, event.direction, event.mmsi,
                            event.ship_name, event.nav_hole_ts_ms,
                        )
                        if self.on_event is not None:
                            try:
                                self.on_event(event)
                            except Exception as e:
                                _LOG.warning("on_event callback failed: %s", e)
                if self.approach_detector is not None:
                    aev = self.approach_detector.on_record(rec)
                    if aev is not None:
                        self.approach_count += 1
                        _LOG.info(
                            "approach | bridge=%s direction=%s mmsi=%s name=%s dist=%.0fm eta=%.0fs ts=%d",
                            aev.bridge, aev.direction, aev.mmsi, aev.ship_name,
                            aev.distance_to_gate_m, aev.eta_sec, aev.trigger_ts_ms,
                        )
                        if self.on_approach is not None:
                            try:
                                self.on_approach(aev)
                            except Exception as e:
                                _LOG.warning("on_approach callback failed: %s", e)
                if time.time() - last_stats_t > 30:
                    self._log_stats()
                    last_stats_t = time.time()
                if self.on_source_status is not None and time.time() - last_source_status_t > 1.0:
                    try:
                        st = getattr(self.source, "stats", lambda: {})()
                        self.on_source_status(st)
                    except Exception:
                        pass
                    last_source_status_t = time.time()
        except Exception as e:
            _LOG.exception("service loop error: %s", e)
        finally:
            try:
                self.store.flush()
            except Exception:
                pass
            self._log_stats()
            _LOG.info("service stopped")

    def _log_stats(self) -> None:
        s = self.store.stats() if hasattr(self.store, "stats") else {}
        _LOG.info(
            "stats | records=%d events=%d approaches=%d states=%d astates=%d store=%s",
            self.records_seen, self.events_count, self.approach_count,
            self.detector.state_count(),
            self.approach_detector.state_count() if self.approach_detector else 0, s,
        )
