# -*- coding: utf-8 -*-
"""持久化单元测试。"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.models import CrossingEvent
from bridge_crossing.persistence import (
    InMemoryCrossingStore,
    JsonlRollingStore,
    SCHEMA,
)


def test_in_memory_write_and_dedupe():
    s = InMemoryCrossingStore()
    e1 = CrossingEvent.new(
        mmsi="1", ship_name="", bridge="north", direction="upstream",
        entry_ts_ms=100, nav_hole_ts_ms=200,
        entry_point=(0, 0), nav_hole_point=(0, 0),
        lon=0, lat=0, course=0, speed=0,
    )
    assert s.write(e1) is True
    assert s.write(e1) is False
    assert s.stats()["written"] == 1


def test_jsonl_writes_file_and_schema():
    with tempfile.TemporaryDirectory() as tmp:
        store = JsonlRollingStore(
            output_dir=tmp,
            filename_template="crossings-{date}.jsonl",
            rotation_tz="UTC",
            flush_every=1,
        )
        for i in range(3):
            e = CrossingEvent.new(
                mmsi=str(i), ship_name="", bridge="north", direction="upstream",
                entry_ts_ms=100, nav_hole_ts_ms=200 + i,
                entry_point=(0, 0), nav_hole_point=(0, 0),
                lon=0, lat=0, course=0, speed=0,
            )
            assert store.write(e)
        store.flush()
        files = [f for f in os.listdir(tmp) if f.endswith(".jsonl")]
        assert files
        path = os.path.join(tmp, files[0])
        with open(path) as f:
            lines = [json.loads(ln) for ln in f if ln.strip()]
        assert len(lines) == 3
        assert os.path.isfile(os.path.join(tmp, "crossings.schema.json"))
        with open(os.path.join(tmp, "crossings.schema.json")) as f:
            schema = json.load(f)
        assert schema == SCHEMA
        store.close()


def test_jsonl_rotation_changes_file():
    """验证 _rotate_if_needed 会切换到新文件 (旧文件保留)。"""
    with tempfile.TemporaryDirectory() as tmp:
        store = JsonlRollingStore(output_dir=tmp, flush_every=1)
        e1 = CrossingEvent.new(
            mmsi="1", ship_name="", bridge="north", direction="upstream",
            entry_ts_ms=100, nav_hole_ts_ms=200,
            entry_point=(0, 0), nav_hole_point=(0, 0),
            lon=0, lat=0, course=0, speed=0,
        )
        assert store.write(e1)
        store.flush()
        first_path = store._current_path
        assert first_path and os.path.isfile(first_path)
        # 触发轮转到一个新日期
        store._rotate_if_needed("19990101")
        second_path = store._current_path
        assert second_path != first_path
        assert os.path.isfile(second_path)
        # 旧文件仍存在
        assert os.path.isfile(first_path)
        store.close()
