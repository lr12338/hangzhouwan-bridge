# -*- coding: utf-8 -*-
"""配置加载：YAML + 环境变量覆盖 + 轻量 schema 校验。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover
    yaml = None


# 默认桥坐标（与 PDF 需求一致）
DEFAULT_BRIDGES: Dict[str, Dict[str, List[float]]] = {
    "north": {
        "down": [121.05417, 30.56808],
        "nav":  [121.04725, 30.56507],
        "up":   [121.03568, 30.55877],
    },
    "south": {
        "down": [121.12133, 30.47972],
        "nav":  [121.11212, 30.47307],
        "up":   [121.09817, 30.46418],
    },
}

DEFAULT_MQTT = {
    "host": "iot.hifleet.com",
    "port": 1883,
    "client_id": "hangzhouwan_bridge_bm1684",
    "username": "hangzhouwan_lurui",
    "password": "hangzhouwan_lurui",
    "topics": ["upAIS/#"],
    "keepalive": 60,
    "reconnect_sec": 5,
}

DEFAULT_GATE = {
    "half_width_m": 600.0,
    "range_along_axis_m": 1500.0,
    "min_crossing_interval_sec": 30.0,
    "min_displacement_m": 20.0,
}

DEFAULT_STORAGE = {
    "output_dir": "logs/bridge",
    "filename_template": "crossings-{date}.jsonl",
    "rotation_tz": "UTC",
    "flush_every": 10,
}

DEFAULT_ALERTS = {
    "enabled": True,
    "output_dir": "logs/bridge",
    "filename_template": "alerts-{date}.jsonl",
}

DEFAULT_CONTROL = {
    "socket_path": "/run/hangzhouwan/bridge.sock",
    "socket_mode": 0o660,
    "enabled": True,
}

DEFAULT_DAEMON = {
    "stats_log_interval_sec": 30,
    "event_log_every": 1000,
    "reload_on_sigusr1": False,
}

DEFAULT_CAPTURE = {
    "enabled": False,
    "socket_path": "/run/hangzhouwan/bridge-capture.sock",
    "timeout_sec": 3,
}

DEFAULT_RAW_CAPTURE = {
    "enabled": False,
    "output_format": "png",  # png | jpg
    "jpeg_quality": 95,      # 仅 output_format=jpg
    "timeout_sec": 5.0,
    "queue_size": 8,
    "north_url_env": "CAPTURE_NORTH_URL",
    "south_url_env": "CAPTURE_SOUTH_URL",
    "capture_dir": "/data/hangzhouwan/bridge/captures",
    "raw_subdir": "raw",
}

DEFAULT_APPROACH = {
    "enabled": True,
    "north": {
        "arm_eta_sec": 90,
        "max_distance_m": 800,
        "min_samples": 3,
        "min_forward_displacement_m": 30,
        "max_cross_track_m": 500,
        "session_timeout_sec": 180,
        "cooldown_sec": 60,
    },
    "south": {
        "arm_eta_sec": 120,
        "max_distance_m": 1200,
        "min_samples": 3,
        "min_forward_displacement_m": 30,
        "max_cross_track_m": 500,
        "session_timeout_sec": 240,
        "cooldown_sec": 60,
    },
}


@dataclass
class MqttConfig:
    host: str = "iot.hifleet.com"
    port: int = 1883
    client_id: str = "hangzhouwan_bridge_bm1684"
    username: str = ""
    password: str = ""
    topics: List[str] = field(default_factory=lambda: ["upAIS/#"])
    keepalive: int = 60
    reconnect_sec: float = 5.0

    @classmethod
    def from_dict(cls, d: dict) -> "MqttConfig":
        return cls(
            host=d.get("host", DEFAULT_MQTT["host"]),
            port=int(d.get("port", DEFAULT_MQTT["port"])),
            client_id=d.get("client_id", DEFAULT_MQTT["client_id"]),
            username=d.get("username", DEFAULT_MQTT["username"]),
            password=d.get("password", DEFAULT_MQTT["password"]),
            topics=list(d.get("topics", DEFAULT_MQTT["topics"])),
            keepalive=int(d.get("keepalive", DEFAULT_MQTT["keepalive"])),
            reconnect_sec=float(d.get("reconnect_sec", DEFAULT_MQTT["reconnect_sec"])),
        )


@dataclass
class GateConfig:
    half_width_m: float = 600.0
    range_along_axis_m: float = 1500.0
    min_crossing_interval_sec: float = 30.0
    min_displacement_m: float = 20.0

    @classmethod
    def from_dict(cls, d: dict) -> "GateConfig":
        merged = dict(DEFAULT_GATE)
        merged.update(d or {})
        return cls(**merged)


@dataclass
class StorageConfig:
    output_dir: str = "logs/bridge"
    filename_template: str = "crossings-{date}.jsonl"
    rotation_tz: str = "UTC"
    flush_every: int = 10

    @classmethod
    def from_dict(cls, d: dict) -> "StorageConfig":
        merged = dict(DEFAULT_STORAGE)
        merged.update(d or {})
        return cls(**merged)


@dataclass
class BridgeConfig:
    name: str
    down: List[float]  # [lon, lat]
    nav: List[float]
    up: List[float]

    @classmethod
    def from_dict(cls, name: str, d: dict) -> "BridgeConfig":
        return cls(
            name=name,
            down=list(d["down"]),
            nav=list(d["nav"]),
            up=list(d["up"]),
        )


@dataclass
class AlertsConfig:
    enabled: bool = True
    output_dir: str = "logs/bridge"
    filename_template: str = "alerts-{date}.jsonl"

    @classmethod
    def from_dict(cls, d: dict) -> "AlertsConfig":
        merged = dict(DEFAULT_ALERTS)
        merged.update(d or {})
        return cls(**merged)


@dataclass
class ControlConfig:
    socket_path: str = "/run/hangzhouwan/bridge.sock"
    socket_mode: int = 0o660
    enabled: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> "ControlConfig":
        merged = dict(DEFAULT_CONTROL)
        merged.update(d or {})
        v = merged.get("socket_mode", 0o660)
        # YAML 解析 "0o660" 之类八进制为字符串，int() 接受 "0o..." 形式
        if isinstance(v, str):
            v = int(v, 8) if v.startswith("0o") else int(v)
        merged["socket_mode"] = int(v)
        return cls(**merged)


@dataclass
class DaemonConfig:
    stats_log_interval_sec: int = 30
    event_log_every: int = 1000
    reload_on_sigusr1: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "DaemonConfig":
        merged = dict(DEFAULT_DAEMON)
        merged.update(d or {})
        merged["stats_log_interval_sec"] = int(merged.get("stats_log_interval_sec", 30))
        merged["event_log_every"] = int(merged.get("event_log_every", 1000))
        merged["reload_on_sigusr1"] = bool(merged.get("reload_on_sigusr1", False))
        return cls(**merged)


@dataclass
class ApproachBridgeConfig:
    arm_eta_sec: float = 90.0
    max_distance_m: float = 800.0
    min_samples: int = 3
    min_forward_displacement_m: float = 30.0
    max_cross_track_m: float = 500.0
    session_timeout_sec: float = 180.0
    cooldown_sec: float = 60.0

    @classmethod
    def from_dict(cls, d: dict) -> "ApproachBridgeConfig":
        merged = {}
        merged.update(d or {})
        return cls(
            arm_eta_sec=float(merged.get("arm_eta_sec", 90.0)),
            max_distance_m=float(merged.get("max_distance_m", 800.0)),
            min_samples=int(merged.get("min_samples", 3)),
            min_forward_displacement_m=float(merged.get("min_forward_displacement_m", 30.0)),
            max_cross_track_m=float(merged.get("max_cross_track_m", 500.0)),
            session_timeout_sec=float(merged.get("session_timeout_sec", 180.0)),
            cooldown_sec=float(merged.get("cooldown_sec", 60.0)),
        )


@dataclass
class ApproachConfig:
    enabled: bool = True
    north: ApproachBridgeConfig = field(default_factory=ApproachBridgeConfig)
    south: ApproachBridgeConfig = field(default_factory=ApproachBridgeConfig)

    @classmethod
    def from_dict(cls, d: dict) -> "ApproachConfig":
        merged = dict(DEFAULT_APPROACH)
        merged.update(d or {})
        return cls(
            enabled=bool(merged.get("enabled", True)),
            north=ApproachBridgeConfig.from_dict(merged.get("north", {})),
            south=ApproachBridgeConfig.from_dict(merged.get("south", {})),
        )

    def params_for(self, bridge: str):
        from .approach import ApproachParams
        b = getattr(self, bridge, None)
        if b is None:
            return ApproachParams()
        return ApproachParams(
            arm_eta_sec=b.arm_eta_sec,
            max_distance_m=b.max_distance_m,
            min_samples=b.min_samples,
            min_forward_displacement_m=b.min_forward_displacement_m,
            max_cross_track_m=b.max_cross_track_m,
            session_timeout_sec=b.session_timeout_sec,
            cooldown_sec=b.cooldown_sec,
        )

    def build_params(self):
        return {name: self.params_for(name) for name in ("north", "south")}


@dataclass
class CaptureConfig:
    enabled: bool = False
    socket_path: str = "/run/hangzhouwan/bridge-capture.sock"
    timeout_sec: float = 3.0

    @classmethod
    def from_dict(cls, d: dict) -> "CaptureConfig":
        merged = dict(DEFAULT_CAPTURE)
        merged.update(d or {})
        return cls(
            enabled=bool(merged.get("enabled", False)),
            socket_path=merged.get("socket_path", "/run/hangzhouwan/bridge-capture.sock"),
            timeout_sec=float(merged.get("timeout_sec", 3.0)),
        )


@dataclass
class RawCaptureConfig:
    """原始参考帧 (raw capture) 配置：与 YAML `raw_capture:` 段一一对应。

    Loop 1 新增。`enabled=False` 是默认值，operator 在 bridge.yaml
    显式打开 `raw_capture.enabled: true` 后，``RawCaptureClient`` 才会
    启动 ffmpeg worker。生产部署通常在 ``/etc/hangzhouwan/bridge.yaml`` 中
    与 ``capture.enabled`` 一起翻为 true。
    """

    enabled: bool = False
    output_format: str = "png"
    jpeg_quality: int = 95
    timeout_sec: float = 5.0
    queue_size: int = 8
    north_url_env: str = "CAPTURE_NORTH_URL"
    south_url_env: str = "CAPTURE_SOUTH_URL"
    capture_dir: str = "/data/hangzhouwan/bridge/captures"
    raw_subdir: str = "raw"

    @classmethod
    def from_dict(cls, d: dict) -> "RawCaptureConfig":
        merged = dict(DEFAULT_RAW_CAPTURE)
        merged.update(d or {})
        return cls(
            enabled=bool(merged.get("enabled", False)),
            output_format=str(merged.get("output_format", "png")),
            jpeg_quality=int(merged.get("jpeg_quality", 95)),
            timeout_sec=float(merged.get("timeout_sec", 5.0)),
            queue_size=int(merged.get("queue_size", 8)),
            north_url_env=str(merged.get("north_url_env", "CAPTURE_NORTH_URL")),
            south_url_env=str(merged.get("south_url_env", "CAPTURE_SOUTH_URL")),
            capture_dir=str(merged.get("capture_dir", "/data/hangzhouwan/bridge/captures")),
            raw_subdir=str(merged.get("raw_subdir", "raw")),
        )


@dataclass
class BridgeCrossingConfig:
    environment: str = "development"
    log_level: str = "INFO"
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    gate: GateConfig = field(default_factory=GateConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    bridges: Dict[str, BridgeConfig] = field(default_factory=dict)
    source_kind: str = "mqtt"  # "mqtt" | "replay" | "stub"
    replay_paths: List[str] = field(default_factory=list)
    alerts: AlertsConfig = field(default_factory=AlertsConfig)
    control: ControlConfig = field(default_factory=ControlConfig)
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    approach: ApproachConfig = field(default_factory=lambda: ApproachConfig.from_dict({}))
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    raw_capture: RawCaptureConfig = field(default_factory=RawCaptureConfig)
    config_path: Optional[str] = None
    config_source: str = "yaml"  # "yaml" | "env"

    @classmethod
    def from_dict(cls, d: dict, path: Optional[str] = None) -> "BridgeCrossingConfig":
        bridges_d = d.get("bridges") or DEFAULT_BRIDGES
        bridges = {
            name: BridgeConfig.from_dict(name, spec)
            for name, spec in bridges_d.items()
        }
        return cls(
            environment=d.get("environment", "development"),
            log_level=d.get("log_level", "INFO"),
            mqtt=MqttConfig.from_dict(d.get("mqtt", {})),
            gate=GateConfig.from_dict(d.get("gate", {})),
            storage=StorageConfig.from_dict(d.get("storage", {})),
            bridges=bridges,
            source_kind=d.get("source_kind", "mqtt"),
            replay_paths=list(d.get("replay_paths", []) or []),
            alerts=AlertsConfig.from_dict(d.get("alerts", {})),
            control=ControlConfig.from_dict(d.get("control", {})),
            daemon=DaemonConfig.from_dict(d.get("daemon", {})),
            approach=ApproachConfig.from_dict(d.get("approach", {})),
            capture=CaptureConfig.from_dict(d.get("capture", {})),
            raw_capture=RawCaptureConfig.from_dict(d.get("raw_capture", {})),
            config_path=path,
        )

    @classmethod
    def load(cls, path: Optional[str] = None) -> "BridgeCrossingConfig":
        if path is None:
            path = os.environ.get("BRIDGE_CROSSING_CONFIG", "config/bridge.example.yaml")
        if not os.path.isfile(path):
            cfg = cls(bridges={
                name: BridgeConfig.from_dict(name, spec)
                for name, spec in DEFAULT_BRIDGES.items()
            })
            cfg.config_source = "env"
            return cfg._apply_env_overrides()
        if yaml is None:
            raise RuntimeError("yaml not installed; cannot load config")
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return cls.from_dict(data, path=path)._apply_env_overrides()

    def _apply_env_overrides(self) -> "BridgeCrossingConfig":
        """允许通过环境变量覆盖 MQTT 凭证 (便于临时切换测试)。"""
        m = self.mqtt
        env = os.environ
        if env.get("BRIDGE_MQTT_HOST"): m.host = env["BRIDGE_MQTT_HOST"]
        if env.get("BRIDGE_MQTT_PORT"): m.port = int(env["BRIDGE_MQTT_PORT"])
        if env.get("BRIDGE_MQTT_USERNAME"): m.username = env["BRIDGE_MQTT_USERNAME"]
        if env.get("BRIDGE_MQTT_PASSWORD"): m.password = env["BRIDGE_MQTT_PASSWORD"]
        if env.get("BRIDGE_MQTT_CLIENT_ID"): m.client_id = env["BRIDGE_MQTT_CLIENT_ID"]
        if env.get("BRIDGE_MQTT_TOPICS"):
            m.topics = [t.strip() for t in env["BRIDGE_MQTT_TOPICS"].split(",") if t.strip()]
        if env.get("BRIDGE_SOURCE_KIND"): self.source_kind = env["BRIDGE_SOURCE_KIND"]
        if env.get("BRIDGE_OUTPUT_DIR"): self.storage.output_dir = env["BRIDGE_OUTPUT_DIR"]
        if env.get("BRIDGE_CONTROL_SOCKET"): self.control.socket_path = env["BRIDGE_CONTROL_SOCKET"]
        if env.get("BRIDGE_CAPTURE_SOCKET"): self.capture.socket_path = env["BRIDGE_CAPTURE_SOCKET"]
        if env.get("BRIDGE_CAPTURE_DISABLED", "").lower() in ("1", "true", "yes"): self.capture.enabled = False
        if env.get("BRIDGE_RAW_CAPTURE_ENABLED", "").lower() in ("1", "true", "yes"):
            self.raw_capture.enabled = True
        if env.get("BRIDGE_RAW_CAPTURE_DISABLED", "").lower() in ("1", "true", "yes"):
            self.raw_capture.enabled = False
        if env.get("BRIDGE_CONTROL_DISABLED", "").lower() in ("1", "true", "yes"):
            self.control.enabled = False
        if env.get("BRIDGE_ALERTS_DISABLED", "").lower() in ("1", "true", "yes"):
            self.alerts.enabled = False
        if env.get("BRIDGE_STATS_LOG_INTERVAL_SEC"):
            self.daemon.stats_log_interval_sec = int(env["BRIDGE_STATS_LOG_INTERVAL_SEC"])
        if env.get("BRIDGE_CONFIG_PATH"):
            self.config_path = env["BRIDGE_CONFIG_PATH"]
        if not env.get("BRIDGE_CONFIG") and not env.get("BRIDGE_CONFIG_PATH") and not os.path.isfile(self.config_path or ""):
            self.config_source = "env"
        return self

    def build_gates(self):
        from .gate import GateLine
        gates = []
        for name, b in self.bridges.items():
            gates.append(
                GateLine(
                    bridge=name,
                    down_lon=b.down[0], down_lat=b.down[1],
                    nav_lon=b.nav[0],   nav_lat=b.nav[1],
                    up_lon=b.up[0],     up_lat=b.up[1],
                    half_width_m=self.gate.half_width_m,
                    range_along_axis_m=self.gate.range_along_axis_m,
                )
            )
        return gates
