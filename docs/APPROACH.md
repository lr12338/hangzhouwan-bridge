# 趋近预警 (ApproachDetector)

`ApproachDetector` 在船舶真正穿越通航孔**之前**产出 `ApproachEvent`，用于驱动
`bridge_capture_app` 提前打开对应通航孔视频。它**不修改** `CrossingDetector`，
二者并行运行于同一 AIS 流。

## 状态机

每个 `(mmsi, bridge)` 独立跟踪：

```
OUTSIDE -> TRACKING -> APPROACHING -> ARMED -> (CROSSED | EXPIRED)
```

- `OUTSIDE`：不在活动区或无数据。
- `TRACKING`：进入 `max_distance_m` 内，收集 AIS 样本。
- `APPROACHING`：连续 `min_samples` 个点 + 净前向位移 `>= min_forward_displacement_m`
  确认正在接近，且横向偏离 `<= max_cross_track_m`。
- `ARMED`：`ETA <= arm_eta_sec` 时产出 `ApproachEvent`（一次过桥只 ARM 一次）。
- `CROSSED`：沿轴越过通航孔（`ApproachDetector` 自检，用于状态收尾）。
- `EXPIRED`：ARM 后 `session_timeout_sec` 内未过孔。
- `CROSSED/EXPIRED` 后 `cooldown_sec` 内不再 ARM，期满复位。

## 方向与 ETA

- 方向由窗口平均沿轴相对通航孔的位置决定：`along < nav_along` → `upstream`，否则 `downstream`（与 `CrossingDetector` 语义一致）。
- `distance_to_gate_m = |along - nav_along|`（沿航向距离）。
- `eta_sec = distance_to_gate_m / (speed_knots * 0.514444)`；`speed<=0` 时 ETA=∞，不 ARM。

## 配置 (`config/bridge.example.yaml`)

```yaml
approach:
  enabled: true
  north:
    arm_eta_sec: 90
    max_distance_m: 800
    min_samples: 3
    min_forward_displacement_m: 30
    max_cross_track_m: 500
    session_timeout_sec: 180
    cooldown_sec: 60
  south:
    arm_eta_sec: 120
    max_distance_m: 1200
    ...
```

north/south 独立参数。初值为经验值，**最终须以真实历史 AIS replay 数据验证后调整**。

## 抗抖动设计

- 窗口净前向位移（非单点 delta）判断趋势，单点 GPS/AIS 抖动不触发。
- 重复 AIS（同时戳同坐标）不计入窗口。
- 正在离开 / 停船 / 横向偏离过大均不 ARM。

## Replay 提前量门禁

```bash
python3 scripts/seed_approach_fleet.py            # 生成 tests/fixtures/approach_fleet.jsonl
python3 scripts/approach_replay.py tests/fixtures/approach_fleet.jsonl
```

合成数据集（1090 records / 6 过桥）结果：

```
approach_total=6  crossing_total=6  missing_arm=0  false_arm=0
lead_time: min=96s  P50=120s  P95=136s  max=136s
```

`lead ≈ arm_eta_sec + CrossingDetector 沿轴 50m 带宽过孔延迟`。真实数据接入后复验。

## 观测

- daemon 日志：`approach | bridge=... direction=... mmsi=... dist=...m eta=...s`
- control 命令：`bridge-ctl approach [--n 20] [--json]`
- health：`approach_total` / `approach_enabled`

## 边界

本模块只回答“哪条船、哪个通航孔、什么方向、什么时候即将到达”。
视频解码 / YOLO / JPEG 等在 `hangzhouwan` 的 `bridge_capture_app` 实现（P2+）。
