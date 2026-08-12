#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""直连 MQTT 的运行入口。

用法::

    python3 scripts/run_live.py [--config path/to/bridge.yaml]
"""
import argparse
import sys
import os

# 让脚本可直接运行：把项目根目录加入 sys.path
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from bridge_crossing.config import BridgeCrossingConfig
from bridge_crossing.persistence import JsonlRollingStore
from bridge_crossing.service import BridgeCrossingService


def main() -> int:
    parser = argparse.ArgumentParser(description="Run bridge crossing service (live MQTT)")
    parser.add_argument("--config", default="config/bridge.example.yaml")
    args = parser.parse_args()

    cfg = BridgeCrossingConfig.load(args.config)
    if cfg.source_kind == "replay":
        print("WARN: config source_kind=replay; 切换为 mqtt 启动", file=sys.stderr)
        cfg.source_kind = "mqtt"

    store = JsonlRollingStore(
        output_dir=cfg.storage.output_dir,
        filename_template=cfg.storage.filename_template,
        rotation_tz=cfg.storage.rotation_tz,
        flush_every=cfg.storage.flush_every,
    )
    svc = BridgeCrossingService(cfg, store)
    try:
        svc.run()
    except KeyboardInterrupt:
        svc.stop()
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
