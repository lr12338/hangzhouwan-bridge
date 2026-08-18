# -*- coding: utf-8 -*-
"""RawCaptureClient 测试矩阵：

- 禁用 / ffmpeg 缺失降级
- URL 空 → 跳过 + failed++
- 队列满 → dropped++ + 不阻塞调用方
- ffmpeg 超时 / 非 0 退出码 → failed++
- ffmpeg 退出 0 + 文件 size>0 → success
- 路径清洗：mmsi/session_id 注入字符全部替为 _
- on_arm_accepted 非阻塞（即便 worker 慢）
- stats() 字段齐全
- /etc/hangzhouwan/bridge-capture.env 兜底读取（process env 缺时回退）
"""
import os
import sys
import subprocess
import tempfile
import threading
import time
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.raw_capture import (
    RawCaptureClient,
    RawCaptureConfig,
    _sanitize,
    _load_env_fallback,
)


# -------------------- helpers --------------------

def _wait_for(predicate, timeout=2.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _make_png(path, size=8):
    """最小有效 PNG (1x1 transparent) + 补齐 size 字节。"""
    import zlib
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = b"IHDR" + (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
    ihdr = b"IHDR" + b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    idat_data = zlib.compress(b"\x00\x00\x00\x00\x00")
    idat = b"IDAT" + idat_data
    iend = b"IEND" + b"\xae\x42\x60\x82"
    payload = sig + ihdr + idat + iend
    if size > len(payload):
        payload += b"\x00" * (size - len(payload))
    with open(path, "wb") as f:
        f.write(payload)
    return path


# -------------------- 单元 1: sanitize --------------------

class TestSanitize:
    def test_basic_alpha(self):
        assert _sanitize("abcXYZ_09") == "abcXYZ_09"

    def test_path_injection_replaced(self):
        # 任何非 [A-Za-z0-9_] 字符替为 _
        assert _sanitize("../../etc/passwd") == "______etc_passwd"  # 6 leading non-safe chars -> 6 _
        assert _sanitize("a;b c$d") == "a_b_c_d"

    def test_empty_returns_unknown(self):
        assert _sanitize("") == "unknown"
        assert _sanitize(None) == "unknown"  # type: ignore[arg-type]

    def test_long_truncated(self):
        long = "a" * 200
        out = _sanitize(long)
        assert len(out) == 64
        assert out == "a" * 64

    def test_special_chars_collapsed(self):
        # 含 shell 元字符
        assert _sanitize("a|b&c;d") == "a_b_c_d"
        # NUL
        assert _sanitize("a\x00b") == "a_b"
        # 中英文：均被替换
        assert _sanitize("船A1") == "_A1"


# -------------------- 单元 2: config --------------------

class TestRawCaptureConfig:
    def test_defaults(self):
        c = RawCaptureConfig()
        assert c.enabled is False
        assert c.output_format == "png"
        assert c.jpeg_quality == 95
        assert c.timeout_sec == 5.0
        assert c.queue_size == 8
        assert c.north_url_env == "CAPTURE_NORTH_URL"

    def test_invalid_output_format_falls_back(self):
        c = RawCaptureConfig(output_format="bmp")  # type: ignore[arg-type]
        assert c.output_format == "png"

    def test_invalid_jpeg_quality_clamps(self):
        c = RawCaptureConfig(output_format="jpg", jpeg_quality=200)
        assert c.jpeg_quality == 95
        c2 = RawCaptureConfig(output_format="jpg", jpeg_quality=0)
        assert c2.jpeg_quality == 95

    def test_queue_size_min_one(self):
        c = RawCaptureConfig(queue_size=0)
        assert c.queue_size == 1
        c2 = RawCaptureConfig(queue_size=-3)
        assert c2.queue_size == 1

    def test_timeout_floor(self):
        c = RawCaptureConfig(timeout_sec=0.01)
        assert c.timeout_sec == 0.5


# -------------------- 单元 3: env fallback --------------------

class TestEnvFallback:
    def test_parse_simple_kv(self, tmp_path):
        env_file = tmp_path / "test.env"
        env_file.write_text(
            "# comment\n"
            "FOO=bar\n"
            "QUOTED='hello world'\n"
            "EMPTY=\n"
            "DQUOTED=\"x y\"\n"
            "NOEQUALS\n"
        )
        out = _load_env_fallback(str(env_file))
        assert out == {"FOO": "bar", "QUOTED": "hello world", "EMPTY": "", "DQUOTED": "x y"}

    def test_missing_file_silent(self, tmp_path):
        # 不存在的路径 → 空 dict，不抛
        out = _load_env_fallback(str(tmp_path / "missing.env"))
        assert out == {}


# -------------------- 集成: client behavior --------------------

class TestRawCaptureClient:
    def _new(self, **overrides):
        # defaults below; overrides 完全覆盖
        base = dict(enabled=True, queue_size=2, timeout_sec=0.5)
        base.update(overrides)
        cfg = RawCaptureConfig(**base)
        return RawCaptureClient(cfg)

    def test_disabled_does_not_start_worker(self):
        c = RawCaptureClient(RawCaptureConfig(enabled=False))
        c.start()
        try:
            s = c.stats()
            assert s["enabled"] is False
            assert s["ffmpeg_available"] is False
            # 即使注入，total 也会增
            c.on_arm_accepted("north", "123456789", int(time.time() * 1000), "sid_aaaabbbb")
            assert c.stats()["raw_capture_total"] == 1
            # 但不 enqueue
            assert c.stats()["raw_capture_enqueued"] == 0
        finally:
            c.stop()

    def test_ffmpeg_missing_downgrades(self, monkeypatch):
        monkeypatch.setattr("shutil.which", lambda _: None)
        c = self._new()
        c.start()
        try:
            s = c.stats()
            assert s["enabled"] is False
            assert s["ffmpeg_available"] is False
        finally:
            c.stop()

    def test_empty_url_for_bridge_increments_failed(self, monkeypatch):
        # 仅配 north URL；south 为空
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.delenv("CAPTURE_SOUTH_URL", raising=False)
        c = self._new()
        # 模拟 ffmpeg 存在
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        c.start()
        try:
            assert c.stats()["south_url_set"] is False
            c.on_arm_accepted("south", "123456789", int(time.time() * 1000), "sid_aaaabbbb")
            # URL 空 → on_arm_accepted 同步记 failed（不入队）
            assert c.stats()["raw_capture_failed"] == 1
            assert c.stats()["raw_capture_total"] == 1
            assert c.stats()["raw_capture_enqueued"] == 0
        finally:
            c.stop()

    def test_queue_full_increments_dropped(self, monkeypatch):
        # 模拟 ffmpeg 调用挂住（永远不返回），让队列无法被消费
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        monkeypatch.setattr(
            "subprocess.run",
            mock.Mock(side_effect=lambda *a, **kw: time.sleep(10)),
        )
        c = self._new(queue_size=2, timeout_sec=10.0)
        c.start()
        try:
            # 2 个入队，第 3 个起 dropped
            for i in range(5):
                c.on_arm_accepted("north", f"12345678{i}", int(time.time() * 1000) + i, f"sid_aaaabbb{i}")
            time.sleep(0.2)
            s = c.stats()
            assert s["raw_capture_total"] == 5
            assert s["raw_capture_dropped"] >= 1
        finally:
            c.stop()

    def test_ffmpeg_nonzero_exit_increments_failed(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        # capture_dir 用 tmp_path，避免污染 /data
        out_dir = tmp_path / "captures" / "raw"
        out_dir.mkdir(parents=True)
        monkeypatch.setattr(
            "subprocess.run",
            mock.Mock(return_value=subprocess.CompletedProcess(
                args=[], returncode=1, stdout=b"", stderr=b"connection refused",
            )),
        )
        c = self._new(capture_dir=str(tmp_path / "captures"), timeout_sec=2.0)
        c.start()
        try:
            c.on_arm_accepted("north", "123456789", int(time.time() * 1000), "sid_aaaabbbb")
            ok = _wait_for(lambda: c.stats()["raw_capture_failed"] >= 1, timeout=3.0)
            assert ok, f"expected failed++ within 3s, got {c.stats()}"
            assert c.stats()["raw_capture_last_error"].startswith("ffmpeg rc=1")
        finally:
            c.stop()

    def test_ffmpeg_timeout_increments_failed(self, monkeypatch):
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")

        def _hang(*a, **kw):
            raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=0.5)

        monkeypatch.setattr("subprocess.run", _hang)
        c = self._new(timeout_sec=0.5)
        c.start()
        try:
            c.on_arm_accepted("north", "123456789", int(time.time() * 1000), "sid_aaaabbbb")
            ok = _wait_for(lambda: c.stats()["raw_capture_failed"] >= 1, timeout=3.0)
            assert ok, f"expected failed++ within 3s, got {c.stats()}"
            assert "timeout" in c.stats()["raw_capture_last_error"]
        finally:
            c.stop()

    def test_ffmpeg_success_writes_file_and_increments(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        out_dir = tmp_path / "captures" / "raw"
        out_dir.mkdir(parents=True)

        def _fake_ffmpeg(cmd, timeout=None, capture_output=True, check=False):
            # 找到 -y 后面的输出路径，写入 PNG
            try:
                idx = cmd.index("-y")
                out = cmd[idx + 1]
            except (ValueError, IndexError):
                raise AssertionError(f"missing -y in cmd: {cmd}")
            _make_png(out, size=64)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

        monkeypatch.setattr("subprocess.run", _fake_ffmpeg)
        c = self._new(capture_dir=str(tmp_path / "captures"), timeout_sec=2.0)
        c.start()
        try:
            c.on_arm_accepted("north", "123456789", 1700000000000, "sid_aaaabbbb")
            ok = _wait_for(lambda: c.stats()["raw_capture_success"] >= 1, timeout=3.0)
            assert ok, f"expected success, got {c.stats()}"
            s = c.stats()
            assert s["raw_capture_last_path"].endswith("_raw.png")
            assert os.path.exists(s["raw_capture_last_path"])
            assert s["raw_capture_last_success_age_sec"] >= 0
        finally:
            c.stop()

    def test_ffmpeg_success_empty_file_increments_failed(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        out_dir = tmp_path / "captures" / "raw"
        out_dir.mkdir(parents=True)

        def _fake_empty(cmd, timeout=None, capture_output=True, check=False):
            try:
                idx = cmd.index("-y")
                out = cmd[idx + 1]
            except (ValueError, IndexError):
                raise AssertionError(f"missing -y in cmd: {cmd}")
            # 写 0 字节文件
            open(out, "wb").close()
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

        monkeypatch.setattr("subprocess.run", _fake_empty)
        c = self._new(capture_dir=str(tmp_path / "captures"), timeout_sec=2.0)
        c.start()
        try:
            c.on_arm_accepted("north", "123456789", 1700000000000, "sid_aaaabbbb")
            ok = _wait_for(lambda: c.stats()["raw_capture_failed"] >= 1, timeout=3.0)
            assert ok, f"expected failed (empty), got {c.stats()}"
        finally:
            c.stop()

    def test_on_arm_accepted_is_nonblocking(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        # ffmpeg 慢调用 0.5s，确认 on_arm_accepted 立刻返回
        def _slow(cmd, timeout=None, capture_output=True, check=False):
            time.sleep(0.5)
            try:
                idx = cmd.index("-y")
                out = cmd[idx + 1]
            except (ValueError, IndexError):
                pass
            return subprocess.CompletedProcess(args=cmd, returncode=1, stdout=b"", stderr=b"")

        monkeypatch.setattr("subprocess.run", _slow)
        c = self._new(capture_dir=str(tmp_path / "captures"), timeout_sec=5.0, queue_size=4)
        c.start()
        try:
            t0 = time.monotonic()
            c.on_arm_accepted("north", "123456789", 1700000000000, "sid_aaaabbbb")
            elapsed = time.monotonic() - t0
            assert elapsed < 0.1, f"on_arm_accepted took {elapsed:.3f}s, expected < 0.1s"
        finally:
            c.stop()

    def test_ffmpeg_success_but_disk_full_increments_failed(self, monkeypatch, tmp_path):
        # 覆盖 reviewer-1 14/14 错误矩阵的最后一项：os.stat(out_path) 抛 OSError
        # 现实场景：ffmpeg 退 0 但文件被删 / fs read-only / ENOSPC / EIO
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        out_dir = tmp_path / "captures" / "raw"
        out_dir.mkdir(parents=True)

        def _fake_ffmpeg_silent(cmd, timeout=None, capture_output=True, check=False):
            # ffmpeg "成功" 但没写文件 (模拟 silent failure)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

        monkeypatch.setattr("subprocess.run", _fake_ffmpeg_silent)
        # mock os.stat 对 _raw.* 文件抛 OSError(ENOSPC=28, "No space left on device")
        import os as _os
        _real_stat = _os.stat
        def _stat_full(path, *a, **kw):
            if "_raw." in str(path):
                raise OSError(28, "No space left on device")
            return _real_stat(path, *a, **kw)
        monkeypatch.setattr("os.stat", _stat_full)

        c = self._new(capture_dir=str(tmp_path / "captures"), timeout_sec=2.0)
        c.start()
        try:
            c.on_arm_accepted("north", "123456789", 1700000000000, "sid_aaaabbbb")
            ok = _wait_for(lambda: c.stats()["raw_capture_failed"] >= 1, timeout=3.0)
            assert ok, f"expected failed (disk full), got {c.stats()}"
            assert "output stat" in c.stats()["raw_capture_last_error"], \
                f"expected 'output stat' in last_error, got {c.stats()['raw_capture_last_error']!r}"
            # 不应记为 success
            assert c.stats()["raw_capture_success"] == 0
        finally:
            c.stop()

    def test_env_fallback_when_process_env_empty(self, monkeypatch, tmp_path):
        # 模拟：process env 没有 CAPTURE_NORTH_URL；bridge-capture.env 兜底
        monkeypatch.delenv("CAPTURE_NORTH_URL", raising=False)
        monkeypatch.delenv("CAPTURE_SOUTH_URL", raising=False)
        env_file = tmp_path / "bridge-capture.env"
        env_file.write_text("CAPTURE_NORTH_URL=rtsp://from-file/north\n")
        monkeypatch.setattr(
            "bridge_crossing.raw_capture._BRIDGE_CAPTURE_ENV_PATH", str(env_file)
        )
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        c = self._new(timeout_sec=2.0)
        c.start()
        try:
            s = c.stats()
            assert s["north_url_set"] is True
            assert s["south_url_set"] is False
        finally:
            c.stop()

    def test_stats_keys_complete(self):
        c = RawCaptureClient(RawCaptureConfig(enabled=False))
        s = c.stats()
        expected = {
            "enabled", "ffmpeg_available", "output_format", "queue_size",
            "raw_capture_total", "raw_capture_enqueued", "raw_capture_success",
            "raw_capture_failed", "raw_capture_dropped",
            "raw_capture_last_path", "raw_capture_last_error",
            "raw_capture_last_success_age_sec", "raw_capture_last_arm_accepted_age_sec",
            "north_url_set", "south_url_set",
        }
        assert expected.issubset(s.keys()), f"missing keys: {expected - s.keys()}"

    def test_session_id_in_filename_truncated_to_8(self, monkeypatch, tmp_path):
        monkeypatch.setenv("CAPTURE_NORTH_URL", "rtsp://example/north")
        monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/ffmpeg")
        out_dir = tmp_path / "captures" / "raw"
        out_dir.mkdir(parents=True)
        seen_out = []

        def _capture_out(cmd, timeout=None, capture_output=True, check=False):
            try:
                idx = cmd.index("-y")
                out = cmd[idx + 1]
            except (ValueError, IndexError):
                raise AssertionError(f"missing -y in cmd: {cmd}")
            seen_out.append(out)
            _make_png(out, size=64)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

        monkeypatch.setattr("subprocess.run", _capture_out)
        c = self._new(capture_dir=str(tmp_path / "captures"), timeout_sec=2.0)
        c.start()
        try:
            c.on_arm_accepted("north", "123456789", 1700000000000,
                              "sid_LONGLONG_session_abcdefgh_xxxxxxxx")
            ok = _wait_for(lambda: c.stats()["raw_capture_success"] >= 1, timeout=3.0)
            assert ok
            # 文件名只取 session_id 前 8 字符（sanitize 之后）
            fname = os.path.basename(seen_out[0])
            assert fname.startswith("north_123456789_1700000000000_sid_LONG"), fname
            assert fname.endswith("_raw.png")
        finally:
            c.stop()
