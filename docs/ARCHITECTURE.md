# 项目架构文档 (ARCHITECTURE)

> 本文档面向开发与运维，描述 `hangzhouwan-bridge` 的整体架构、数据流、关键模块、
> 线程模型与外部依赖关系。配合 [RUNBOOK.md](RUNBOOK.md)（日常运维）与
> [DEPLOY.md](DEPLOY.md)（部署）使用。

## 1. 一句话定位

基于 MQTT AIS 实时位置流，检测穿越杭州湾跨海大桥**北/南通航孔**的船舶，
产出穿桥事件 (`CrossingEvent`) + 趋近预警 (`ApproachEvent`)，
并在趋近时通过 UDS 触发外部 `bridge_capture_app` 执行视频推理抓拍。

## 2. 完整数据流

```
                        ┌──────────────────────────────────────────────────────┐
                        │                  bridge_capture_app (C++, 外部)        │
                        │  /opt/hangzhouwan/current/bin/bridge_capture_app      │
                        │  socket: /run/hangzhouwan/bridge-capture.sock         │
                        │  输出: /data/hangzhouwan/bridge/captures/ready/*.jpg  │
                        └                         ▲                              ┘
                                                   │ UDS arm (4B len + JSON)
                                                   │
┌──────────┐   MQTT    ┌───────────────┐  AisRecord  ┌──────────────────┐
│ hifleet  │──────────▶│ MqttAisSource │──────────▶ │                  │
│ broker   │  upAIS/#  │ (decoder.py)  │            │  DaemonContext   │
└──────────┘           └───────────────┘            │  (daemon.py)     │
                                                      │                  │
                           ┌──────────────────────────┤  单进程           │
                           │                          │  多线程           │
                           ▼                          │                  │
                   ┌───────────────┐                  │                  │
                   │CrossingDetector│────────────────▶│                  │
                   │ (detector.py)  │  CrossingEvent  │                  │
                   └───────────────┘                  │                  │
                                                      │  ┌────────────┐  │
                   ┌───────────────┐  ApproachEvent   │  │CaptureTrigger│ │
                   │ApproachDetector│────────────────▶│  │Client(async)│ │
                   │ (approach.py)  │                  │  └────────────┘  │
                   └───────────────┘                  │                  │
                                                      │  ┌────────────┐  │
                                                      │  │ControlServer│ │
                                                      │  │(Unix sock)  │ │
                                                      │  └────────────┘  │
                                                      └──────────────────┘
                           │                    │              │
                           ▼                    ▼              ▼
                   ┌──────────────┐  ┌──────────────┐  ┌──────────────┐
                   │JsonlRolling  │  │EventStats    │  │ControlClient │
                   │Store         │  │(内存聚合)     │  │← bridge-ctl  │
                   │crossings-    │  │              │  │  health/stats│
                   │{date}.jsonl  │  └──────────────┘  └──────────────┘
                   └──────────────┘
                   ┌──────────────┐
                   │AlertStore    │
                   │alerts-       │
                   │{date}.jsonl  │
                   └──────────────┘
```

**核心链路（一次完整穿桥周期）：**

```
AIS 实时数据
  ↓ MqttAisSource 解码 (JSON AIS / AIVDM)
AisRecord
  ↓ 同时喂给两个独立检测器
  ├─→ CrossingDetector → CrossingEvent → JSONL 持久化 + stats + alerts
  └─→ ApproachDetector → ApproachEvent → CaptureTriggerClient(异步)
                                          ↓ UDS arm
                                    bridge_capture_app
                                          ↓ 视频推理
                                    ready/*.jpg
                                          ↓
                                    CrossingEvent 确认 → 清除 ARM 去重
```

**时间线约束**：`Approach trigger_ts < Capture mtime < Crossing nav_hole_ts`

## 3. 模块详解

### 3.1 数据模型 (`models.py`)

| 类 | 用途 | 关键字段 |
|---|---|---|
| `AisRecord` | 解码后的一条 AIS 位置报告 | mmsi, lon, lat, speed, course, ais_timestamp, decode_status |
| `CrossingEvent` | 一次完整穿桥事件 | event_id, mmsi, bridge, direction, nav_hole_ts_ms, lon/lat_at_crossing |
| `ApproachEvent` | 船即将穿桥的预警 | event_id, mmsi, bridge, direction, trigger_ts_ms, distance_to_gate_m, eta_sec, state |
| `Bridge` / `Direction` | 枚举 | north/south, upstream/downstream |

### 3.2 几何层 (`geo.py` + `gate.py`)

- `geo.py`：`haversine_m`（球面距离）、`local_meters`（经纬度→米制偏移）、`project_onto_axis`（点到桥轴投影，返回 along/perp）。
- `gate.py::GateLine`：虚拟门线。桥轴 = down→up 方向；门线垂直于桥轴过通航孔。
  - `side(lon,lat)` 返回 -1（下游侧）/ +1（上游侧）/ 0（通航孔附近）。
  - `in_range(lon,lat)` 判断船是否在合理活动区（沿轴 nav±range，垂直 ±half_width*2）。
  - `projection(lon,lat)` 返回 (along, perp)：沿轴距离 + 垂直偏移。

**桥坐标（lon, lat）：**

| 桥 | down | nav（通航孔） | up |
|---|---|---|---|
| north | 121.05417, 30.56808 | 121.04725, 30.56507 | 121.03568, 30.55877 |
| south | 121.12133, 30.47972 | 121.11212, 30.47307 | 121.09817, 30.46418 |

### 3.3 穿桥检测 (`detector.py::CrossingDetector`)

纯状态机，每 `(mmsi, bridge)` 一个 `MmsiState`（`trajectory.py`）。

**判定逻辑：**
1. 船进入 `in_range` → 记录初始侧（entry）。
2. 后续 AIS 更新位置；当 `side` 从 -1 翻转到 +1（或反向）→ 候选穿桥。
3. **防抖 1**：距上次穿桥 < `min_crossing_interval_sec`（默认 30s）→ 不产出。
4. **防抖 2**：跨越前后位移 < `min_displacement_m`（默认 20m）→ AIS 抖动，丢弃。
5. 通过防抖 → 产出 `CrossingEvent`，记录 `nav_hole_ts_ms`，重置状态（保留 `last_crossing_ts_ms` 防抖）。

### 3.4 趋近预警 (`approach.py::ApproachDetector`)

独立于 CrossingDetector，复用 `GateLine` 几何。每 `(mmsi, bridge)` 一个 `_Track`。

**状态机：**
```
OUTSIDE → TRACKING → APPROACHING → ARMED → CROSSED / EXPIRED → cooldown → OUTSIDE
```

| 状态 | 进入条件 | 退出条件 |
|---|---|---|
| OUTSIDE | 初始 / 冷却结束 | 进入 in_range 且 distance ≤ max_distance_m |
| TRACKING | 在活动区内 | 确认趋近（≥min_samples + 净前向位移 ≥min_forward_displacement_m） |
| APPROACHING | 趋近确认 + 横向偏移 ≤max_cross_track_m | ETA ≤ arm_eta_sec → ARMED；或趋势中断 → 回 TRACKING |
| ARMED | ETA 达标 | 过孔 → CROSSED；或超时(session_timeout_sec) → EXPIRED；或离开活动区 → reset |
| CROSSED/EXPIRED | 终态 | cooldown_sec 后 → reset → OUTSIDE |

**关键不变式：** 同一 `(mmsi, bridge)` 一次过桥周期最多 ARM 一次（`_armed` 字典去重）。
CrossingEvent 确认后由 `CaptureTriggerClient.confirm_crossing()` 清除去重。

### 3.5 抓拍触发 (`capture_trigger.py::CaptureTriggerClient`)

**异步设计（v0.3.0 重构）：**
- `on_approach(event)` → 去重检查 + 有界队列 `put_nowait` → **立即返回**，不阻塞 AIS 主循环。
- 独立 worker 线程从队列取事件 → UDS connect/send/recv → 更新计数。
- 队列满 → 丢弃 + `dropped_total += 1`（绝不阻塞）。
- 去重键陈旧过期（默认 600s）→ 释放，避免 EXPIRED 后卡死无法重新 ARM。

**UDS 协议：** 与 ControlServer 同 framing（4 字节大端长度 + UTF-8 JSON），
独立 socket `/run/hangzhouwan/bridge-capture.sock`。

**arm 请求字段：** `cmd=arm, session_id, bridge, mmsi, direction, trigger_ts_ms, distance_to_gate_m, eta_sec, timeout_sec`

**容错：** capture app 不可达 → 仅 `failed_total += 1` + warning 日志，AIS/Crossing/MQTT 继续运行。

#### 3.5.1 原始参考帧（`raw_capture.py::RawCaptureClient`，v0.6 新增）

ARM accepted 时，独立用 ffmpeg 重拉同一 RTSP 一帧到 `captures/raw/{bridge}_{mmsi}_{ts_ms}_{sid8}_raw.png`。
与 `bridge_capture_app` **完全并行**：`_orig.jpg` 失败不影响 `_raw.png`，反之亦然。
`_raw.png` **不**进入 `ready/`、**不**进 events JSONL；定位是审计轨与质量对比 ground truth。

设计要点：

- 异步 worker + 有界队列，**绝不阻塞** AIS 主循环；
- 路径清洗 `[A-Za-z0-9_]` 防 `mmsi` / `session_id` 注入；
- 完整 14/14 错误矩阵（ffmpeg 缺失 / URL 空 / RTSP 不可达 / rc≠0 / 超时 / FileNotFoundError / spawn 异常 / output stat 失败 (磁盘满) / 0 字节文件 / 队列满 / makedirs 失败 / worker 异常 / on_arm 异常 / 空 session_id 等）→ 各自 `failed/dropped` 计数；
- `bridge-capture.env` 兜底读取：systemd unit 只 `EnvironmentFile=bridge.env`，
  `start()` 阶段回退解析 `/etc/hangzhouwan/bridge-capture.env` 填入 `CAPTURE_*_URL`，
  避免改动 systemd unit（设计 Excludes）；
- 计数经 `bridge-ctl capture --json` 暴露：`raw_capture_total / enqueued / success / failed / dropped / last_path / last_error`。

**8×8 JPEG 块效应成因 + 抓拍清晰度基线 + 8×4 命名约定 + 运维命令 + 设计取舍**：
详见 [CAPTURE_QUALITY.md](CAPTURE_QUALITY.md)（Loop 4 文档）。

### 3.6 数据源 (`sources/`)

| 实现 | source_kind | 用途 |
|---|---|---|
| `MqttAisSource` | mqtt | 生产：paho-mqtt v2，订阅 `upAIS/#`，解码后推入内部队列 |
| `JsonlReplaySource` | replay | 测试/验证：从 JSONL 文件回放 AisRecord |
| `StubAisSource` | stub | 单测：空数据源 |

**解码 (`decoder.py`)：** 优先尝试 JSON（hifleet 自定义格式）→ AIVDM/AIVDO（pyais 主路径）→ 6-bit 后备。
支持 AIS 类型 1/2/3（位置报告）和 18（标准位置报告）。

### 3.7 持久化 (`persistence.py`)

- `CrossingStore`（抽象）→ `JsonlRollingStore`（生产）/ `InMemoryCrossingStore`（测试）。
- 按天滚动：文件名 `crossings-{YYYYMMDD}.jsonl`，UTC 日切换。
- 每 `flush_every`（默认 10）条 flush 一次。
- 自动写 `crossings.schema.json`（JSON Schema draft 2020-12）。

### 3.8 统计与告警

- `stats.py::EventStats`：纯内存聚合。按桥/方向/小时/船 统计 + 最近事件环形缓冲（200 条）。
- `store_alerts.py::AlertStore`：独立 JSONL `alerts-{date}.jsonl`，schema 兼容 supervisor。

### 3.9 控制面 (`control.py`)

- `ControlServer`：Unix socket `/run/hangzhouwan/bridge.sock`，4B 长度前缀 JSON framing。
- 每连接独立线程处理；主线程 accept 循环。
- `ControlClient`：CLI 端客户端，`call(cmd, **kwargs)` 发请求收响应。

**RPC 命令（daemon.py `_bind_control_handlers` 注册）：**

| 命令 | 返回 | 说明 |
|---|---|---|
| `health` | status/uptime/version/mqtt/records/capture... | 健康快照 |
| `status` | health + store + alerts | 完整状态 |
| `stats` | by_bridge/by_direction/hourly/top_ships | 统计聚合 |
| `events` | recent[] (可按 bridge/direction 过滤) | 最近穿桥事件 |
| `approach` | total + recent[] | 最近趋近/ARM 事件 |
| `capture` | enabled/armed_total/failed_total/dropped... | 抓拍触发状态 |
| `inspect` | events_for_mmsi | 单船历史 |
| `reload` | reloaded=true | 请求热重载（SIGUSR1） |
| `ping` | pong | 连通性检查 |

## 4. 线程模型

```
主进程 (hangzhouwan-business 用户)
├── bridge-crossing (daemon 线程)     ← AIS 主循环：source.stream() → detector → approach → callbacks
├── bridge-stats-loop (daemon 线程)    ← 周期统计日志 (默认 30s)
├── control-server (daemon 线程)       ← accept 循环
│   └── control-client-{N} (每连接)    ← 处理 bridge-ctl RPC 请求
└── capture-trigger (daemon 线程)      ← UDS arm 发送 worker (仅 capture.enabled 时)
```

**关键约束：** AIS 主循环（`bridge-crossing` 线程）不得被任何回调阻塞。
`on_approach` 回调只做队列入队；实际 UDS 通信在 `capture-trigger` 线程。

## 5. 配置体系 (`config.py`)

YAML 文件 + 环境变量覆盖。加载顺序：
1. `BridgeCrossingConfig.load(path)` 读取 YAML（默认 `config/bridge.example.yaml`）。
2. `_apply_env_overrides()` 用 `BRIDGE_*` 环境变量覆盖（优先级最高）。

**配置段：**

| 段 | 说明 | 关键参数 |
|---|---|---|
| `mqtt` | broker 连接 | host/port/client_id/username/password/topics |
| `gate` | 门线防抖 | half_width_m/range_along_axis_m/min_crossing_interval_sec/min_displacement_m |
| `storage` | 事件 JSONL | output_dir/filename_template/rotation_tz/flush_every |
| `alerts` | 告警 JSONL | enabled/output_dir/filename_template |
| `control` | RPC socket | enabled/socket_path/socket_mode |
| `daemon` | 调优 | stats_log_interval_sec/event_log_every/reload_on_sigusr1 |
| `approach` | 趋近预警 | enabled/north{arm_eta_sec,max_distance_m,...}/south{...} |
| `capture` | 抓拍触发 | enabled/socket_path/timeout_sec |
| `bridges` | 桥坐标 | north{down,nav,up}/south{down,nav,up} |
| `source_kind` | 数据源选择 | mqtt / replay / stub |

**生产配置位置：** `/etc/hangzhouwan/bridge.yaml` + `/etc/hangzhouwan/bridge.env`（凭证）。

## 6. 部署架构

```
/opt/hangzhouwan-bridge/
├── current -> releases/0.3.0-cf32e3d     ← 原子符号链接
├── previous -> releases/v0.2.0           ← 回滚目标
└── releases/
    └── 0.3.0-cf32e3d/                    ← 不可变 release (chmod a-w)
        ├── VERSION / manifest.json / sha256sum.txt
        ├── bridge_crossing/  bin/  config/  systemd/  scripts/  docs/
        ├── requirements.lock
        └── venv/                          ← 独立虚拟环境

/etc/hangzhouwan/
├── bridge.yaml     ← 生产配置 (root:hangzhouwan 0640)
└── bridge.env      ← MQTT 凭证 (root:hangzhouwan 0640)

/etc/systemd/system/
└── hangzhouwan-bridge.service

/etc/tmpfiles.d/
└── hangzhouwan.conf  ← /run/hangzhouwan root:hangzhouwan 0770 (共享目录)

/run/hangzhouwan/      ← 共享运行时目录 (business + video + capture)
├── bridge.sock            (hangzhouwan-business:hangzhouwan 0660)
├── bridge-capture.sock    (hangzhouwan-video:hangzhouwan 0660)
├── business.sock          (hangzhouwan-business)
└── video-health.sock      (hangzhouwan-video)

/data/hangzhouwan/bridge/
├── logs/bridge/
│   ├── crossings-{date}.jsonl
│   ├── alerts-{date}.jsonl
│   └── crossings.schema.json
└── captures/
    ├── ready/      ← 成功抓拍 JPEG
    ├── pending/    ← 处理中
    ├── failed/     ← 失败
    ├── diagnostics/
    └── raw/
```

## 7. 外部依赖关系

```
hangzhouwan-bridge (本服务)
    │
    ├── 读取 ← MQTT broker (iot.hifleet.com:1883, upAIS/#)
    │
    ├── 写入 → /run/hangzhouwan/bridge.sock (自身控制面)
    │
    ├── 调用 → /run/hangzhouwan/bridge-capture.sock (bridge_capture_app, 外部 C++)
    │           ↑ 仅发送 arm 命令；capture 故障不影响 bridge
    │
    ├── 共享 ← /run/hangzhouwan/ (与 hangzhouwan-business / hangzhouwan-video 共享)
    │           ↑ 由 tmpfiles.d 管理，bridge 不得声明 RuntimeDirectory
    │
    └── 不触碰 → hangzhouwan-video.service / hangzhouwan-business.service
                / dual_stream_app / bridge_capture_app 源码
```

## 8. 健康分级 (`_health_status`)

| 状态 | 条件 | 含义 |
|---|---|---|
| STARTING | MQTT 未连接 且 0 事件 | 刚启动 <30s，等待 MQTT |
| HEALTHY | MQTT 已连接 且 磁盘正常 | 正常运行 |
| DEGRADED | MQTT 断开 或 磁盘满 | 服务不退出，会自愈 |
| FAILED | daemon 退出 / 长期无数据 | 需介入 |

**重要：capture 服务故障不使整个 bridge 变 FAILED**，只体现为 capture 子系统 `failed_total` 增长。
