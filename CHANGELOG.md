# 变更日志 (CHANGELOG)

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>

## [0.3.0] - 2026-08-12 - 生产硬化 (P0/P4/P5/P11)

### P0 systemd 共享运行目录回归修复
- `systemd/hangzhouwan-bridge.service` 移除 `RuntimeDirectory=hangzhouwan` /
  `RuntimeDirectoryMode=0750`：`/run/hangzhouwan` 是 business+video 共享目录，
  由 `/etc/tmpfiles.d/hangzhouwan.conf` 统一管理 (root:hangzhouwan 0770)。
  重新声明 RuntimeDirectory 会将其改回 hangzhouwan-business:hangzhouwan 0750，
  导致 video 服务无法创建 video-health.sock，破坏 A/B 视频。修复以注释保留说明。
- 新增 `tests/test_systemd_unit.py` 防止 RuntimeDirectory 被加回。

### P4 配置与可观测性
- `config/bridge.example.yaml` 修正 south 趋近参数误缩进到 `capture:` 下的历史 bug
  (south 现正确落入 `approach:`；capture 段仅 enabled/socket_path/timeout_sec)。
- `config.py` `ApproachConfig` 默认工厂改用 `DEFAULT_APPROACH`，无配置文件时 south 仍保留独立参数。
- `bin/bridge-ctl.py` 新增 `bridge-ctl capture` 子命令 (封装 capture RPC)；
  `bridge-ctl approach` 增加 `-n` 短选项 (RUNBOOK 对齐)。
- daemon `health` 暴露 `capture_socket_available` / `capture_trigger_success` / `capture_trigger_failed`。

### P5 抓拍触发与 AIS 摄取隔离
- `capture_trigger.py` 重构为异步：`on_approach` 仅去重 + 有界队列入队即返回，
  UDS connect/send/recv 由独立 worker 线程完成。队列满丢弃并计数，绝不阻塞 AIS 主循环。
- 去重键增加陈旧过期 (默认 600s)，避免会话 EXPIRED 后去重键永久占用阻塞重新 ARM。
- daemon `cleanup` 停止 worker；新增 `drain()` 用于测试/优雅停机。
- 新增测试：非阻塞、队列满丢弃、陈旧去重过期 (capture 单测 6->9)。

### P11 不可变发布工作流
- `tools/release/{build,verify,install,activate}_release.sh`：构建含 VERSION/manifest.json/
  sha256sum.txt/venv 的不可变 release (chmod a-w)，SHA256 自洽校验，current 原子切换，
  保留 previous 可回滚。终止历史上"直接 cp 源码到 releases/"的部署方式。

### 测试
- pytest 68 -> 80 passed (新增 config 6 + systemd 3 + capture 3)。
- replay 门禁 (G6/G7) 维持 PASS。

## [Unreleased] - 趋近预警 (ApproachDetector)

为视频抓拍服务提供“船即将过孔”的提前预警，不改 CrossingDetector 行为。

### 新增
- `bridge_crossing/approach.py` - `ApproachDetector` 趋近预警状态机
  (`OUTSIDE→TRACKING→APPROACHING→ARMED→CROSSED/EXPIRED`)，每 `(mmsi,bridge)` 独立跟踪，
  复用 `GateLine` 几何，抗单点 AIS 抖动，一次过桥只 ARM 一次。
- `bridge_crossing/models.py::ApproachEvent` - 预警事件模型
  (event_id/mmsi/bridge/direction/trigger_ts/lon/lat/speed/course/distance_to_gate_m/eta_sec)。
- `bridge_crossing/config.py::ApproachConfig` - north/south 独立参数 (arm_eta_sec /
  max_distance_m / min_samples / min_forward_displacement_m / max_cross_track_m /
  session_timeout_sec / cooldown_sec)，YAML `approach:` 段。
- `scripts/seed_approach_fleet.py` - 逼真回放数据集生成 (含 decoy：掉头/停船/出范围)。
- `scripts/approach_replay.py` - Approach vs Crossing 提前量回放门禁报告。
- `tests/fixtures/approach_fleet.jsonl` - 回放数据集。
- 18 个新单测：approach 14 + replay_source 4 + daemon approach 端到端 1 (含原有 crossing)。

### 升级
- `bridge_crossing/service.py` 接入 `ApproachDetector` + `on_approach` 回调 (approach.enabled 开关)。
- `bridge_crossing/daemon.py` 收集 approach 事件 + control `approach` 命令 + health 暴露 approach_total。
- `bridge_crossing/sources/replay_source.py` 增加纯 `AisRecord` JSONL 解析分支
  (修复 `seed_demo.py` 产出数据无法回放的历史缺口；AIVDM/detections 路径不变)。
- `config/bridge.example.yaml` 增加 `approach:` 配置段。

### 抓拍触发 (P4: bridge -> bridge_capture_app UDS)
- `bridge_crossing/capture_trigger.py` - `CaptureTriggerClient`：将 ApproachEvent 转 arm 命令经 UDS 发给 bridge_capture_app。
  - **非阻塞**：arm 立即返回 accepted/QUEUED，不等抓拍完成。
  - **容错**：capture app 不可用时仅 warning，AIS 过桥检测继续运行。
  - 同 (mmsi,bridge) 一次过桥只 arm 一次；CrossingEvent 确认后清除去重。
- `bridge_crossing/config.py::CaptureConfig` + YAML `capture:` 段（默认关闭）。
- daemon `_on_approach` 转发 arm；`_on_event` 确认 crossing；control `capture` 命令 + health 暴露。
- 6 个新单测（mock UDS server：arm/去重/crossing清除/容错/disabled/health）。

### Replay 验证 (合成数据集 1090 records / 6 过桥)
- approach_total=6 crossing_total=6 missing_arm=0 false_arm=0
- lead_time: min=96s P50=120s P95=136s max=136s (north≈arm_eta_sec+带宽延迟, south≈120s+)
- 真实历史 AIS 数据接入后须复验参数。

### 验证
- 68 个测试通过 (原 43 + 新增 25: approach 14 + replay_source 4 + daemon 1 + capture_trigger 6)。

## [0.2.0] - 2026-08-12

首个生产部署版本。在 `bm1684` 上跑通，1h54m 内捕获 6 个真实过桥事件。

### 新增
- `bridge_crossing/stats.py` — `EventStats` 内存聚合 (per-bridge / per-direction / 24h hourly / top 100 ships / recent 200 events / per-MMSI 索引)
- `bridge_crossing/control.py` — `ControlServer` + `ControlClient` Unix socket RPC，length-prefixed JSONL framing
- `bridge_crossing/store_alerts.py` — `AlertStore` 独立告警 JSONL (兼容 supervisor schema)
- `bridge_crossing/daemon.py` — 长驻入口
- `bin/bridge-ctl` + `bin/bridge-ctl.py` — 13 子命令运维 CLI
- `systemd/hangzhouwan-bridge.service` — 全套 hardening (ProtectSystem / MemoryMax=256M / journald)
- 13 个新单测：stats 6 + control 5 + daemon 2
- 4 份文档：`docs/DEPLOY.md` / `RUNBOOK.md` / `STATS.md` / `TROUBLESHOOTING.md`
- `docs/MQTT_FORMATS.md` — AIS payload 格式说明

### 升级
- `bridge_crossing/service.py` 支持 `on_event` / `on_source_status` 回调和 `start_time`
- `bridge_crossing/config.py` 新增 `AlertsConfig` / `ControlConfig` / `DaemonConfig` + env 覆盖
- `bridge_crossing/decoder.py` 新增 JSON 格式 (hifleet 自定义) 解析路径
- `bridge_crossing/sources/mqtt_source.py` 升级到 paho-mqtt v2 callback API

### 修复
- `MqttAisSource._run` 在 `connected` 状态变化时不再 break 出循环 (paho 内部处理重连)
- paho-mqtt v2 `ReasonCode` 对象的 `.value` 提取 (替代 `int(reason_code)` 直接转换)
- `ControlConfig.from_dict` 接受 YAML 中的 `0o660` 字符串 (自动识别八进制前缀)
- paho-mqtt 2.x 回调签名差异

### 验证
- 43 个测试通过
- 真实生产数据：6 events / 288565 records (1h54m) → 0.002% 转换率
- systemd `active` + `enabled` + journald 集成
- bridge-ctl 全 13 子命令工作正常

### 凭证
- PDF 中 `hangzhouwan_lurui` 经测试返回 `Not authorized` (账号无效或 IP 受限)
- 生产用 `mqtt_hyw` (hifleet 平台有效账号) — 仅放 `/etc/hangzhouwan/bridge.env`，不**入**库
- `config/bridge.example.yaml` 仍含 `hangzhouwan_lurui` 占位示例

## [0.1.0] - 2026-08-11

初始开发版本。算法核心 + 离线回放。

### 包含
- AIS MQTT 订阅 / pyais + 6-bit 解码
- 虚拟门线过桥检测 (北/南通航孔)
- JSONL 日滚动存储 + schema
- 检测器状态机 (沿轴侧翻转 + 双防抖)
- 离线回放 (`scripts/replay.py`)
- 合成轨迹 demo (`scripts/seed_demo.py`)
- 30 个单测 + 集成测试

## [Unreleased] - 2026-08-12 board 事故 + bridge 抓拍集成

### 修复
- `bridge_crossing/stats.py::snapshot()` - 增加 `events_today` 字段；之前
  `_stats_loop` 读 `snap["events_today"]` 触发 `KeyError`，每 30s 一条
  `WARNING | stats loop error: 'events_today'`。68/68 bridge pytest 通过。

### 验证
- 现场：`hangzhouwan-bridge.service` HEALTHY，MQTT connected，
  `bridge-ctl health` 正确显示 `events_today = 0`。

## [Unreleased] - 2026-08-18 raw_capture 并行通路 (v0.6-raw-capture)

### 新增
- `bridge_crossing/raw_capture.py::RawCaptureClient`：ARM accepted 时
  ffmpeg 独立重拉同一 RTSP 一帧到 `captures/raw/{bridge}_{mmsi}_{ts}_{sid8}_raw.png`。
  异步 worker + 有界队列，**绝不阻塞** AIS 主循环；路径清洗 `[A-Za-z0-9_]`
  防注入；完整错误矩阵 (ffmpeg 缺失 / URL 空 / RTSP 不可达 / 超时 / 0 字节 /
  队列满) → 各自 `failed/dropped` 计数；`bridge-capture.env` 兜底读取
  (systemd unit 只 `EnvironmentFile=bridge.env`)。
- `bridge_crossing/raw_capture.py::RawCaptureConfig` dataclass。
- `bridge_crossing/config.py::RawCaptureConfig` + `DEFAULT_RAW_CAPTURE` +
  `BridgeCrossingConfig.raw_capture` 字段；env 覆盖 `BRIDGE_RAW_CAPTURE_ENABLED` / `_DISABLED`。
- `config/bridge.example.yaml` 新增 `raw_capture:` 段（默认 `enabled: false`）。
- `tests/test_raw_capture.py`：25 个单测 (sanitize / config / env fallback /
  client behavior 矩阵；含 14/14 错误模式覆盖：ffmpeg 缺失/URL 空/rc≠0/超时/空文件/磁盘满/队列满)。
- `tests/test_capture_trigger.py`：4 个新 case 验证
  `DaemonContext._on_approach` 转发 `on_arm_accepted`、session_id 取自
  `event.event_id`、异常隔离、capture RPC 暴露 raw_* 字段。

### 变更
- `bridge_crossing/daemon.py`：
  - `DaemonContext.__init__` 实例化 `RawCaptureClient`（始终；`enabled=False` 不启 worker）。
  - `run()` 在 capture_trigger 之后 `raw_capture.start()`（gated by enabled）。
  - `cleanup()` 加 `raw_capture.stop()`。
  - `_on_approach` 在 `capture_trigger.on_approach` 之后转发
    `raw_capture.on_arm_accepted(bridge, mmsi, ts_ms, session_id)`；
    `session_id` 优先取 `event.event_id`，回退 `mmsi:trigger_ts_ms`。
  - `health` RPC 新增 `raw_capture` 字段。
  - `capture` RPC 合并 `raw_capture_total / enqueued / success / failed / dropped`
    到顶层 + `raw_capture_config` 子字典（`bridge-ctl capture --json` 直接读）。

### 文档
- `docs/BASELINE_VERSIONS.md`：锁定 raw_capture 改造前两端基线
  (HEAD `19ca22c` / release `v0.5-capture-rejects-2f04520` /
  C++ `v5.3-capture-quality-f2-0.3-30dbdc0` commit `30dbdc0` /
  bmodel_sha256 `d1c295c504888541c27e20fda500976725b9d13b6ef5c91842f247f52c31cfcd`)。
- `docs/CAPTURE_QUALITY.md` (新)：抓拍管线图 + 8×8 JPEG 块成因（libjpeg
  二次压缩，DCT 8×8 量化伪影）+ 现有过滤参数语义 + raw_capture 命名约定
  + 与 ready/ 的关系 + 运维命令（启用 / 看计数 / 拉帧 / 关闭回滚）+ 设计取舍。
- `docs/ARCHITECTURE.md §3.5.1`：原始参考帧段落，指向 CAPTURE_QUALITY.md。

### 验证
- pytest 99 → 127 passed (新增 28：raw_capture 24 + daemon 接线 4)。
- pytest `tests/test_raw_capture.py tests/test_capture_trigger.py -q` 全绿。
- pytest `tests/ -q` 无回归。

### 部署 (Loop 5 待 user 授权)
- 不在生产强制启用 `raw_capture.enabled: true`（operator 手动翻）。
- 不动 `systemd/hangzhouwan-bridge.service`（daemon 内部模块已自洽）。
- 不修改 C++ `bridge_capture_app` 二进制。
