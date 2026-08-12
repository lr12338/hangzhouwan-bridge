# -*- coding: utf-8 -*-
"""配置加载测试：example YAML 必须可被 BridgeCrossingConfig.load() 解析，
且 north/south 趋近参数必须落入 approach（历史曾误缩进到 capture 下）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.config import BridgeCrossingConfig

EXAMPLE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "config", "bridge.example.yaml",
)


def test_example_yaml_loads():
    cfg = BridgeCrossingConfig.load(EXAMPLE)
    assert cfg.environment == "production"
    assert "north" in cfg.bridges and "south" in cfg.bridges
    assert cfg.source_kind == "mqtt"


def test_approach_north_and_south_parsed():
    """south 必须在 approach 下，且使用 south 专属参数（非 north 默认）。"""
    cfg = BridgeCrossingConfig.load(EXAMPLE)
    assert cfg.approach.enabled is True
    # north
    assert cfg.approach.north.arm_eta_sec == 90
    assert cfg.approach.north.max_distance_m == 800
    assert cfg.approach.north.session_timeout_sec == 180
    # south（历史 bug：曾被误缩进到 capture 下，导致回落到默认）
    assert cfg.approach.south.arm_eta_sec == 120
    assert cfg.approach.south.max_distance_m == 1200
    assert cfg.approach.south.session_timeout_sec == 240
    assert cfg.approach.south.cooldown_sec == 60


def test_capture_has_no_south_key():
    """capture 段不得包含 south（south 属于 approach）。"""
    import yaml
    raw = yaml.safe_load(open(EXAMPLE))
    assert "south" not in (raw.get("capture") or {}), "south 误出现在 capture 段下"
    assert set((raw.get("capture") or {}).keys()) <= {"enabled", "socket_path", "timeout_sec"}


def test_capture_section_values():
    cfg = BridgeCrossingConfig.load(EXAMPLE)
    assert cfg.capture.enabled is False
    assert cfg.capture.socket_path == "/run/hangzhouwan/bridge-capture.sock"
    assert cfg.capture.timeout_sec == 3.0


def test_approach_params_for_builds_both_bridges():
    cfg = BridgeCrossingConfig.load(EXAMPLE)
    params = cfg.approach.build_params()
    assert set(params.keys()) == {"north", "south"}
    assert params["south"].arm_eta_sec == 120
    assert params["north"].arm_eta_sec == 90


def test_default_approach_south_distinct_from_north():
    cfg = BridgeCrossingConfig()
    assert cfg.approach.south.arm_eta_sec != cfg.approach.north.arm_eta_sec
    assert cfg.approach.south.max_distance_m > cfg.approach.north.max_distance_m
