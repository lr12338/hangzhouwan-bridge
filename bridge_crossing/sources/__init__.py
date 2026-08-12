# -*- coding: utf-8 -*-
"""AIS 数据源抽象与内置实现。"""
from __future__ import annotations

import abc
from typing import Iterator


class AisSource(abc.ABC):
    """AIS 数据源抽象接口。"""

    @abc.abstractmethod
    def stream(self) -> Iterator:
        """返回 AIS 记录的迭代器。"""

    def stop(self) -> None:  # 默认无操作
        return None

    def close(self) -> None:  # 默认无操作
        return None


# 实现子模块 (依赖 AisSource 基类)
from .mqtt_source import MqttAisSource  # noqa: E402
from .replay_source import JsonlReplaySource  # noqa: E402
from .stub_source import StubAisSource  # noqa: E402


def build_source(kind: str, **kwargs) -> "AisSource":
    """工厂：根据 kind 构造数据源。

    kind ∈ {"mqtt", "replay", "stub"}
    """
    kind = (kind or "").lower()
    if kind == "mqtt":
        return MqttAisSource(**kwargs)
    if kind == "replay":
        return JsonlReplaySource(**kwargs)
    if kind == "stub":
        return StubAisSource(**kwargs)
    raise ValueError(f"unknown source kind: {kind!r}")


__all__ = [
    "AisSource",
    "MqttAisSource",
    "JsonlReplaySource",
    "StubAisSource",
    "build_source",
]
