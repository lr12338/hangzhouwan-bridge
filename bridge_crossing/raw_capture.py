# -*- coding: utf-8 -*-
"""原始参考帧 (raw capture) 客户端：在 ARM accepted 时用 ffmpeg 独立重拉 RTSP 一帧，
落到 ``captures/raw/{bridge}_{mmsi}_{ts}_{sid}_raw.png`` 审计轨。

设计约束（见 goal-objective）：
- **不阻塞 AIS 主循环**：``on_arm_accepted`` 只入队 + 计数即返回。
- **不修改 C++ 二进制**：本模块与现有 CaptureTriggerClient 完全独立，互不依赖。
- **失败吞掉**：任何错误仅 warning + 计数，绝不抛回 daemon / AIS 路径。
- **路径清洗**：mmsi / session_id 走 ``re.sub(r"[^A-Za-z0-9_]", "_", s)`` 防注入。
- **环境变量兜底**：start() 时若 ``os.environ.get(name)`` 为空，回退解析
  ``/etc/hangzhouwan/bridge-capture.env`` (与 C++ bridge_capture_app 共享来源，
  避免 systemd unit 加载两个 EnvironmentFile 的部署变更)。
- **目录兜底**：`captures/raw/` 不存在时自动创建 (umask 0o750)。

按错误矩阵（见 design §6）：
- ffmpeg 不在 PATH → start warning + ``enabled`` 内部降级为 False
- RTSP URL 未配 → on_arm_accepted 即跳过 + warning + failed++
- RTSP 不可达 → ffmpeg exit != 0 + stderr 截前 200 字符 warning + failed++
- 超时 → TimeoutExpired → 杀子进程 + warning + failed++
- 磁盘满 → 写文件失败 warning + failed++ (不触发磁盘保护)
- 队列满 → dropped++ + warning，绝不阻塞
- worker 异常 → try/except 吞掉 + warning + worker 继续
"""
from __future__ import annotations

import logging
import os
import queue
import re
import shutil
import subprocess  # nosec - ffmpeg invocation, args escaped, paths sanitized
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

_LOG = logging.getLogger("bridge_crossing.raw_capture")

# ---- 默认值 ----
_DEFAULT_CAPTURE_DIR = "/data/hangzhouwan/bridge/captures"
_DEFAULT_OUTPUT_FORMAT = "png"
_DEFAULT_JPEG_QUALITY = 95
_DEFAULT_TIMEOUT_SEC = 5.0
_DEFAULT_QUEUE_SIZE = 8
_DEFAULT_NORTH_ENV = "CAPTURE_NORTH_URL"
_DEFAULT_SOUTH_ENV = "CAPTURE_SOUTH_URL"
_BRIDGE_CAPTURE_ENV_PATH = "/etc/hangzhouwan/bridge-capture.env"
# 路径清洗：仅允许 [A-Za-z0-9_]，其余替换为 _，避免 "../" / NUL / shell metachar
_SAFE_RE = re.compile(r"[^A-Za-z0-9_]")
# 截短上限：避免 mmsi 异常超长撑爆路径
_MAX_TOKEN_LEN = 64
# stderr 截前 200 字符写 warning
_STDERR_TRUNC = 200
# 队列 get timeout：避免 stop 阻塞
_QUEUE_POLL_SEC = 0.25


def _sanitize(token: str) -> str:
    """将任意 token 规整为 [A-Za-z0-9_]+ ，空串返回 'unknown'。"""
    if not token:
        return "unknown"
    s = _SAFE_RE.sub("_", str(token))
    s = s[:_MAX_TOKEN_LEN]
    return s or "unknown"


@dataclass
class RawCaptureConfig:
    """RawCaptureClient 配置 (与 YAML `raw_capture:` 段一一对应)。"""

    enabled: bool = False
    output_format: str = _DEFAULT_OUTPUT_FORMAT  # png | jpg
    jpeg_quality: int = _DEFAULT_JPEG_QUALITY  # 仅 output_format=jpg
    timeout_sec: float = _DEFAULT_TIMEOUT_SEC
    queue_size: int = _DEFAULT_QUEUE_SIZE
    north_url_env: str = _DEFAULT_NORTH_ENV
    south_url_env: str = _DEFAULT_SOUTH_ENV
    capture_dir: str = _DEFAULT_CAPTURE_DIR
    raw_subdir: str = "raw"  # 相对 capture_dir

    def __post_init__(self) -> None:
        if self.output_format not in ("png", "jpg"):
            _LOG.warning(
                "raw_capture.output_format=%r 非受支持值；回退 png", self.output_format
            )
            self.output_format = "png"
        if not (1 <= int(self.jpeg_quality) <= 100):
            _LOG.warning(
                "raw_capture.jpeg_quality=%s 越界 [1,100]；回退 %d",
                self.jpeg_quality, _DEFAULT_JPEG_QUALITY,
            )
            self.jpeg_quality = _DEFAULT_JPEG_QUALITY
        self.timeout_sec = max(0.5, float(self.timeout_sec))
        self.queue_size = max(1, int(self.queue_size))


@dataclass
class _Stats:
    """内部统计：原子写由调用者持锁。"""

    enabled: bool = False
    ffmpeg_available: bool = False
    total: int = 0          # on_arm_accepted 调用次数（含跳过）
    enqueued: int = 0       # 实际进入 worker 队列的次数
    success: int = 0        # ffmpeg exit 0 + 文件 size > 0
    failed: int = 0         # ffmpeg 失败 / 超时 / 写文件失败 / URL 空
    dropped: int = 0        # 队列满丢弃
    last_path: str = ""
    last_error: str = ""
    last_success_ts: float = 0.0
    last_arm_accepted_ts: float = 0.0


@dataclass
class _Job:
    bridge: str
    mmsi: str
    ts_ms: int
    session_id: str

    def safe_filename(self, ext: str) -> str:
        mmsi = _sanitize(self.mmsi)
        sid = _sanitize(self.session_id)[:8]
        return f"{self.bridge}_{mmsi}_{int(self.ts_ms)}_{sid}_raw.{ext}"


def _load_env_fallback(env_path: str) -> Dict[str, str]:
    """解析 ``KEY=VALUE`` env 文件，注释 (#) 与空行忽略。失败返回空 dict。

    这是 bridge-capture.env 的兜底读取——systemd unit 只 EnvironmentFile
    bridge.env，所以 daemon 进程默认拿不到 CAPTURE_*_URL。RawCaptureClient
    在 start() 阶段做一次读取，仅填充仍为空的变量。
    """
    out: Dict[str, str] = {}
    try:
        with open(env_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                # 去掉首尾引号
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                if k:
                    out[k] = v
    except (OSError, PermissionError) as e:
        _LOG.debug("raw_capture: skip env fallback %s (%s)", env_path, e)
    return out


class RawCaptureClient:
    """ARM 接受时异步拉一帧原始 RTSP 帧到 captures/raw/，不阻塞 AIS 主循环。

    使用::

        cfg = RawCaptureConfig(enabled=True, output_format="png", timeout_sec=5.0)
        client = RawCaptureClient(cfg)
        client.start()
        # AIS worker / capture_trigger 回调中：
        client.on_arm_accepted(bridge="north", mmsi="413221550",
                                ts_ms=2051700411000, session_id=session_id)
        # daemon 退出前：
        client.stop()
    """

    def __init__(self, config: Optional[RawCaptureConfig] = None) -> None:
        cfg = config or RawCaptureConfig()
        self._config = cfg
        self._stats = _Stats(enabled=cfg.enabled)
        self._lock = threading.Lock()
        self._queue: "queue.Queue[Optional[_Job]]" = queue.Queue(maxsize=cfg.queue_size)
        self._stop_worker = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._ffmpeg_path: Optional[str] = None
        # env 兜底缓存（解析一次）
        self._env_fallback: Dict[str, str] = {}
        # 记录每条 bridge 的 url（start 时填充）
        self._urls: Dict[str, str] = {}

    # ---- 生命周期 ----
    def start(self) -> None:
        """启动 worker；若 enabled=False 或 ffmpeg 缺失，自动降级为不活跃。"""
        if not self._config.enabled:
            with self._lock:
                self._stats.enabled = False
            _LOG.info("raw_capture disabled (config.enabled=false)")
            return
        # 1) 找 ffmpeg
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            _LOG.warning(
                "raw_capture enabled but ffmpeg not in PATH; downgrading to disabled. "
                "captures/raw/ will not be written."
            )
            with self._lock:
                self._stats.enabled = False
                self._stats.ffmpeg_available = False
            return
        self._ffmpeg_path = ffmpeg
        # 2) 解析 URL：os.environ 优先 → bridge-capture.env 兜底
        self._env_fallback = _load_env_fallback(_BRIDGE_CAPTURE_ENV_PATH)
        for bridge, env_name in (
            ("north", self._config.north_url_env),
            ("south", self._config.south_url_env),
        ):
            url = os.environ.get(env_name) or self._env_fallback.get(env_name, "")
            self._urls[bridge] = url or ""
            if not url:
                _LOG.warning(
                    "raw_capture: %s URL not configured (env=%s empty in both "
                    "process env and %s); bridge=%s jobs will be skipped",
                    bridge, env_name, _BRIDGE_CAPTURE_ENV_PATH, bridge,
                )
        # 3) 准备目录
        try:
            raw_dir = os.path.join(self._config.capture_dir, self._config.raw_subdir)
            os.makedirs(raw_dir, mode=0o750, exist_ok=True)
        except OSError as e:
            _LOG.warning("raw_capture: cannot create %s (%s); downgrading", raw_dir, e)
            with self._lock:
                self._stats.enabled = False
                self._stats.ffmpeg_available = False
            return
        # 4) 启 worker
        with self._lock:
            self._stats.enabled = True
            self._stats.ffmpeg_available = True
        if self._worker is None:
            self._stop_worker.clear()
            self._worker = threading.Thread(
                target=self._worker_loop, name="raw-capture", daemon=True
            )
            self._worker.start()
        _LOG.info(
            "raw_capture started | ffmpeg=%s output_format=%s timeout=%.1fs "
            "queue_size=%d north_url=%s south_url=%s",
            ffmpeg, self._config.output_format, self._config.timeout_sec,
            self._config.queue_size,
            "set" if self._urls.get("north") else "EMPTY",
            "set" if self._urls.get("south") else "EMPTY",
        )

    def stop(self, timeout: float = 2.0) -> None:
        """通知 worker 退出并等待。daemon 进程退出时可省略。"""
        self._stop_worker.set()
        try:
            self._queue.put_nowait(None)  # sentinel 唤醒 worker
        except queue.Full:
            pass
        if self._worker is not None:
            self._worker.join(timeout=timeout)
            self._worker = None

    # ---- 公共接口 ----
    def on_arm_accepted(
        self,
        bridge: str,
        mmsi: str,
        ts_ms: int,
        session_id: str,
    ) -> None:
        """ARM accepted 回调点：仅入队 + 自增计数，**不调用 ffmpeg**。

        调用方（daemon._on_approach / capture_trigger worker）必须包 try/except
        以防本函数异常；本函数自身已经 try/except 吞掉 + warning，外部再包一层
        是 defense-in-depth。
        """
        try:
            with self._lock:
                self._stats.total += 1
                self._stats.last_arm_accepted_ts = time.monotonic()
                if not self._stats.enabled or not self._stats.ffmpeg_available:
                    # 不计入 failed：客户端整体被禁用，是预期分支
                    return
                # URL 空 → 跳过 + failed++
                if not self._urls.get(bridge):
                    self._stats.failed += 1
                    self._stats.last_error = f"no url for bridge={bridge}"
                    return
            job = _Job(
                bridge=str(bridge),
                mmsi=str(mmsi),
                ts_ms=int(ts_ms),
                session_id=str(session_id),
            )
            try:
                self._queue.put_nowait(job)
                with self._lock:
                    self._stats.enqueued += 1
            except queue.Full:
                with self._lock:
                    self._stats.dropped += 1
                _LOG.warning(
                    "raw_capture queue full; dropping bridge=%s mmsi=%s ts_ms=%d "
                    "(AIS detection continues)",
                    job.bridge, _sanitize(job.mmsi), job.ts_ms,
                )
        except Exception as e:  # 防御性：绝不让异常逃出
            _LOG.warning("raw_capture on_arm_accepted unexpected: %s", e)

    def stats(self) -> dict:
        """只读统计快照（health / capture RPC / bridge-ctl 共享）。"""
        with self._lock:
            now = time.monotonic()
            s = self._stats
            last_age = -1.0
            if s.last_success_ts > 0:
                last_age = round(max(0.0, now - s.last_success_ts), 2)
            last_arm_age = -1.0
            if s.last_arm_accepted_ts > 0:
                last_arm_age = round(max(0.0, now - s.last_arm_accepted_ts), 2)
            return {
                "enabled": s.enabled,
                "ffmpeg_available": s.ffmpeg_available,
                "output_format": self._config.output_format,
                "queue_size": self._config.queue_size,
                "raw_capture_total": s.total,
                "raw_capture_enqueued": s.enqueued,
                "raw_capture_success": s.success,
                "raw_capture_failed": s.failed,
                "raw_capture_dropped": s.dropped,
                "raw_capture_last_path": s.last_path,
                "raw_capture_last_error": s.last_error,
                "raw_capture_last_success_age_sec": last_age,
                "raw_capture_last_arm_accepted_age_sec": last_arm_age,
                "north_url_set": bool(self._urls.get("north")),
                "south_url_set": bool(self._urls.get("south")),
            }

    # ---- worker ----
    def _worker_loop(self) -> None:
        while not self._stop_worker.is_set():
            try:
                job = self._queue.get(timeout=_QUEUE_POLL_SEC)
            except queue.Empty:
                continue
            try:
                if job is None:
                    break
                self._run_job(job)
            except Exception as e:  # 防御性
                _LOG.warning("raw_capture worker unexpected: %s", e)
            finally:
                self._queue.task_done()

    def _run_job(self, job: _Job) -> None:
        """单次 ffmpeg 调用；任何异常吞掉 + 计数。"""
        url = self._urls.get(job.bridge, "")
        if not url:
            with self._lock:
                self._stats.failed += 1
                self._stats.last_error = f"no url for bridge={job.bridge}"
            return
        ext = self._config.output_format
        raw_dir = os.path.join(self._config.capture_dir, self._config.raw_subdir)
        filename = job.safe_filename(ext)
        out_path = os.path.join(raw_dir, filename)
        cmd = [
            self._ffmpeg_path or "ffmpeg",
            "-loglevel", "error",
        ]
        # 仅 rtsp:// 才需要 -rtsp_transport (sophon/老 ffmpeg 不识别该 flag，会 rc=1)
        # file:// / http:// / 本地路径等其它 scheme 走默认即可。
        if url.lower().startswith("rtsp://"):
            cmd += ["-rtsp_transport", "tcp"]
        cmd += [
            "-i", url,
            "-frames:v", "1",
            "-y", out_path,
        ]
        if ext == "jpg":
            # ffmpeg q:v 范围 1(最佳)-31(最差)；线性映射 jpeg_quality 100→qv=1, 1→qv=31
            # 95 → q:v 2 是 raw capture 推荐的"高质量参考帧"档位。
            qv = max(1, min(31, int(round((101 - self._config.jpeg_quality) * 30 / 99 + 1))))
            cmd += ["-q:v", str(qv)]
        try:
            proc = subprocess.run(  # nosec - ffmpeg, url from env, path sanitized
                cmd,
                timeout=self._config.timeout_sec,
                capture_output=True,
                check=False,
            )
        except subprocess.TimeoutExpired as e:
            _LOG.warning(
                "raw_capture ffmpeg timeout | bridge=%s mmsi=%s ts_ms=%d timeout=%.1fs",
                job.bridge, _sanitize(job.mmsi), job.ts_ms, self._config.timeout_sec,
            )
            with self._lock:
                self._stats.failed += 1
                self._stats.last_error = f"timeout after {self._config.timeout_sec:.1f}s"
            return
        except FileNotFoundError:
            # 极端情况：ffmpeg 启动后被删
            with self._lock:
                self._stats.failed += 1
                self._stats.ffmpeg_available = False
                self._stats.last_error = "ffmpeg not found at runtime"
            return
        except Exception as e:  # 防御性
            _LOG.warning("raw_capture ffmpeg spawn error: %s", e)
            with self._lock:
                self._stats.failed += 1
                self._stats.last_error = f"spawn: {e}"
            return
        if proc.returncode != 0:
            err = (proc.stderr or b"").decode("utf-8", errors="replace")[:_STDERR_TRUNC]
            _LOG.warning(
                "raw_capture ffmpeg rc=%d | bridge=%s mmsi=%s ts_ms=%d err=%s",
                proc.returncode, job.bridge, _sanitize(job.mmsi), job.ts_ms, err,
            )
            with self._lock:
                self._stats.failed += 1
                self._stats.last_error = f"ffmpeg rc={proc.returncode}: {err[:80]}"
            return
        # 校验文件存在 + size > 0
        try:
            st = os.stat(out_path)
        except OSError as e:
            _LOG.warning("raw_capture output missing: %s (%s)", out_path, e)
            with self._lock:
                self._stats.failed += 1
                self._stats.last_error = f"output stat: {e}"
            return
        if st.st_size <= 0:
            with self._lock:
                self._stats.failed += 1
                self._stats.last_error = "empty output"
            try:
                os.unlink(out_path)
            except OSError:
                pass
            return
        with self._lock:
            self._stats.success += 1
            self._stats.last_path = out_path
            self._stats.last_error = ""
            self._stats.last_success_ts = time.monotonic()
        _LOG.info(
            "raw_capture ok | bridge=%s mmsi=%s ts_ms=%d path=%s size=%d",
            job.bridge, _sanitize(job.mmsi), job.ts_ms, out_path, st.st_size,
        )


# ---- 模块级 quick smoke ----
if __name__ == "__main__":  # pragma: no cover
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
    bridge = sys.argv[1] if len(sys.argv) > 1 else "north"
    mmsi = sys.argv[2] if len(sys.argv) > 2 else "413221550"
    ts = int(sys.argv[3]) if len(sys.argv) > 3 else int(time.time() * 1000)
    sid = sys.argv[4] if len(sys.argv) > 4 else "smoketest01"
    cfg = RawCaptureConfig(enabled=True, output_format="png", timeout_sec=5.0, queue_size=4)
    cli = RawCaptureClient(cfg)
    cli.start()
    print("stats before:", cli.stats())
    cli.on_arm_accepted(bridge=bridge, mmsi=mmsi, ts_ms=ts, session_id=sid)
    # 等待 worker 处理
    for _ in range(40):
        st = cli.stats()
        if st["raw_capture_success"] + st["raw_capture_failed"] >= 1:
            break
        time.sleep(0.25)
    print("stats after :", cli.stats())
    cli.stop()
