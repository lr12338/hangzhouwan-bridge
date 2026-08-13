# -*- coding: utf-8 -*-
"""杭州湾大桥南北通航孔过桥船舶分析。

独立可运行的解耦包：数据源 / 算法 / 持久化通过抽象接口组合。
"""
from .models import AisRecord, CrossingEvent, ApproachEvent, Bridge, Direction
from .gate import GateLine
from .detector import CrossingDetector
from .approach import ApproachDetector, ApproachParams, ApproachState
from .persistence import (
    CrossingStore,
    JsonlRollingStore,
    InMemoryCrossingStore,
    SCHEMA,
    SCHEMA_FILENAME,
)
from .sources import AisSource, MqttAisSource, JsonlReplaySource, StubAisSource, build_source
from .service import BridgeCrossingService
from .stats import EventStats
from .capture_trigger import CaptureTriggerClient
from .control import ControlServer, ControlClient
from .store_alerts import AlertStore

__version__ = "0.3.0"

__all__ = [
    # 数据模型
    "AisRecord",
    "CrossingEvent",
    "ApproachEvent",
    "Bridge",
    "Direction",
    # 几何
    "GateLine",
    # 算法
    "CrossingDetector",
    "ApproachDetector",
    "ApproachParams",
    "ApproachState",
    # 持久化
    "CrossingStore",
    "JsonlRollingStore",
    "InMemoryCrossingStore",
    "SCHEMA",
    "SCHEMA_FILENAME",
    # 数据源
    "AisSource",
    "MqttAisSource",
    "JsonlReplaySource",
    "StubAisSource",
    "build_source",
    # 编排
    "BridgeCrossingService",
    # 长期运行
    "EventStats",
    "ControlServer",
    "ControlClient",
    "CaptureTriggerClient",
    "AlertStore",
]
