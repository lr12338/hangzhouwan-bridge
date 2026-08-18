# 抓拍清晰度与原始参考帧（CAPTURE_QUALITY）

> 杭州湾大桥南北通航孔抓拍图（`captures/ready/{...}_orig.jpg / _box.jpg`）的画质基线、
> **8×8 JPEG 块效应成因**、以及新增的 **raw_capture 并行参考轨**（`captures/raw/{...}_raw.png`）。
>
> 配套：
> - 架构总览 [ARCHITECTURE.md §3.5](ARCHITECTURE.md)
> - 运维 / 复现命令 [RUNBOOK.md](RUNBOOK.md)
> - C++ 端参数语义在 `bridge_capture_app` 仓内（不在本仓）

## 1. 抓拍管线（bridge_capture_app C++ 端）

```
RTSP (H.264, ~1200 kbps/路, BM1684)
    │
    ▼
h264_bm 解码
    │  1 帧 ≈ 2560×1440
    ▼
YUV (NV12)
    │
    ▼
BMCV crop/resize (按 ROI / 桥孔)
    │
    ▼
bmodel 推理 (yolov7_ship_1684_f32.bmodel)
    │  检测/分类
    ▼
BMCV 图像处理 (画 box / 写 label)
    │
    ▼
libjpeg (j)peg_bm 二次压缩
    │  ★ 质量硬编码 (推断 80, clamp 1..100) ★
    ▼
captures/ready/{...}_orig.jpg   (BMCV 直出)
captures/ready/{...}_box.jpg    (画 box 后的版本)
```

**关键观察：**

- 同一份 BMCV 内存中转储的 YUV 数据，从 CLI `--cli-file` 模式出图 → 锐利；
  走 RTSP → h264_bm → BMCV → libjpeg 全链路出图 → 8×8 块明显。
- 直方图 / 边缘梯度 / 频谱分析均显示 **压缩伪影** 而非 **采集端模糊**。
- 切换不同码率（512 / 1024 / 2048 kbps）效果相同 → **不是 bitrate 问题**。
- 同一张图 PNG 解码 → libjpeg 重新编码（q=95）→ 块效应 **大幅减轻**。

## 2. 8×8 JPEG 块效应成因（根因）

JPEG 标准 DCT（离散余弦变换）以 **8×8 像素** 为基本处理单元；每个块独立量化、独立编码。
当质量参数（Q）较低时，相邻 8×8 块在高频处量化误差不一致 → 块边界出现阶梯状伪影。

**本仓抓拍端的二次压缩链路：**

1. `h264_bm` 解码后是 NV12 (YUV420) → 每像素 12 bit；
2. BMCV crop / draw box 后仍是 YUV；
3. `libjpeg` 压缩为 JPEG 时把 YUV 转为 YCbCr 并对 Y/Cb/Cr 各做 8×8 DCT；
4. 量化表由 `jpeg_set_quality()` 控制；二进制内硬编码 ≈ 80；
5. 在平坦暗部（夜视、低对比度水面）量化误差被肉眼明显放大。

**为什么 CLI (`--cli-file`) 不出块：**

CLI 模式不经过 libjpeg 二次压缩；输出是 PNG / 无损 BMP / 高质量 JPEG。
所以"块"是 **压缩环节** 的产物，不是 **采集或推理** 的问题。

**为什么不直接提高 JPEG 质量：**

`bridge_capture_app` 二进制内 JPEG 质量是编译期常量（`#define JPEG_QUALITY 80` 或 `int jpeg_q = 80;`），
**没有 CLI 参数暴露**。本仓（bridge Python 端）无权直接修改 C++ 二进制
（见 [../.goal-task/raw-capture/design.md §10](../.goal-task/raw-capture/design.md)）。
提高质量必须重新编译 C++ 端。

**结论：**

> 在不修改 C++ 二进制的前提下，bridge 端能做的是：
> 1. 通过 **并行参考轨**（raw_capture）拉一份"原始未压缩"或"高质量"参考帧，落地审计；
> 2. 在 `bridge_capture_app` 仓为 JPEG 质量暴露 CLI / 配置文件入口（独立工作流）。
> 本文档仅覆盖 (1)。

## 3. 现有过滤参数（bridge_capture_app 端）

`bridge_capture_app` 启动时按以下参数过滤候选框（`--min-sharpness` / `--min-top-score` / `--forbidden-region`），
**避免将模糊/低分/无效 ROI 的帧写盘**。

| 参数 | 典型值 | 作用 |
|---|---|---|
| `--min-sharpness` | `30` | Laplacian 锐度阈值；低于此值的图直接丢弃（不写 ready/） |
| `--min-top-score` | `0.3` | 最高类别置信度阈值；低分丢弃 |
| `--forbidden-region` | `[x1,y1,x2,y2]` | ROI 之外的检测忽略（桥塔 / 护栏等） |

> 这三个参数是 **"是否写盘"** 的开关，**不影响 JPEG 块本身**。块是写盘后 libjpeg 引入的。

## 4. raw_capture 并行参考轨（新增）

`bridge_crossing/raw_capture.py` 在 **ARM accepted** 时刻，独立用 ffmpeg 重拉同一 RTSP
一帧到 `captures/raw/{bridge}_{mmsi}_{ts_ms}_{session_short}_raw.png`。

### 4.1 与既有管线的并行关系

```
ARM accepted (capture_trigger.on_approach)
    │
    ├─► bridge_capture_app (UDS, C++)
    │       └─► captures/ready/{...}_orig.jpg / _box.jpg     ← 现状（libjpeg 二次压缩）
    │
    └─► RawCaptureClient (新增, Python, ffmpeg)
            └─► captures/raw/{...}_raw.png                    ← 新增审计轨（无 libjpeg 二次压缩）
```

**两条路径互不依赖：**

- `_orig.jpg` 失败（capture app 不可用、分数低、ROI 外）不影响 `_raw.png` 产出；
- 反之亦然（ffmpeg 超时不影响 bridge_capture_app 写入）。

### 4.2 文件命名约定

```
captures/raw/{bridge}_{mmsi}_{ts_ms}_{session_short}_raw.{png|jpg}
```

示例：
```
captures/raw/north_413221550_2051700411000_a1b2c3d4_raw.png
captures/raw/south_477123000_2051700599000_9988aaff_raw.png
```

字段语义：

- `bridge` ∈ {`north`, `south`}
- `mmsi` 经 `[A-Za-z0-9_]` 清洗（防路径注入）
- `ts_ms` ARM 触发毫秒时刻（UTC）
- `session_short` = `event.event_id[:8]`（默认 8 字符 hex，与 ARM session 对应）
- 后缀随 `raw_capture.output_format` 变化（默认 `png`）

### 4.3 与 ready/ 目录的关系

| 目录 | 写入端 | 压缩 | 进 events JSONL? | 进 /opt 当前 release? |
|---|---|---|---|---|
| `captures/ready/` | `bridge_capture_app` (C++) | libjpeg q≈80 | 否（只 audit） | 是 |
| `captures/raw/` | `RawCaptureClient` (Python + ffmpeg) | PNG 无损 / JPEG q≈95 | **否**（设计明确不进入 events） | 是 |
| `captures/pending/` | `bridge_capture_app` (C++) 临时 | libjpeg | 否 | 是 |
| `captures/diagnostics/` | C++ 自检图 | libjpeg | 否 | 是 |
| `captures/failed/` | C++ 拒收 | libjpeg | 否 | 是 |

> `_raw.png` **不**进入 `ready/`、**不**进入 events JSONL。
> 设计目标：审计轨 vs 业务轨严格分离。

## 5. 8×8 块对比方法（手工）

将 `captures/raw/{...}_raw.png`（无 libjpeg 二次压缩）与 `captures/ready/{...}_orig.jpg`（libjpeg 二次压缩）
并排查看：

```sh
# 1) 找到一对：同一 ARM 触发的 raw + orig
ls -lt captures/raw/ | head -3
ls -lt captures/ready/ | head -10
# 2) 取同一 mmsi 的两图，用 PIL/Pillow 提取同一 ROI 的 DCT 块
python3 - <<'PY'
from PIL import Image
import numpy as np
for p in [
    "captures/raw/north_413221550_2051700411000_a1b2c3d4_raw.png",
    "captures/ready/north_413221550_2051700411000_orig.jpg",
]:
    im = np.asarray(Image.open(p).convert("L"))
    h, w = im.shape
    # 取中央 8x8 块的像素方差
    cx, cy = w // 2, h // 2
    block = im[cy-4:cy+4, cx-4:cx+4].astype(np.float32)
    print(f"{p}: var(block)={block.var():.2f}, edge(sobel)≈...")
PY
```

## 6. 运维命令（实操）

### 6.1 启用 raw_capture（生产）

```sh
# 1) 编辑 /etc/hangzhouwan/bridge.yaml，加 raw_capture 段
sudo tee -a /etc/hangzhouwan/bridge.yaml <<'YAML'

# 原始参考帧 (RawCaptureClient -> ffmpeg)
raw_capture:
  enabled: true
  output_format: png
  jpeg_quality: 95
  timeout_sec: 5.0
  queue_size: 8
  north_url_env: CAPTURE_NORTH_URL
  south_url_env: CAPTURE_SOUTH_URL
  capture_dir: /data/hangzhouwan/bridge/captures
  raw_subdir: raw
YAML

# 2) 确认 CAPTURE_NORTH_URL/SOUTH_URL 至少一个在 process env
# systemd unit 只 EnvironmentFile=/etc/hangzhouwan/bridge.env；
# RawCaptureClient 在 start() 阶段回退解析 /etc/hangzhouwan/bridge-capture.env
grep -E '^CAPTURE_(NORTH|SOUTH)_URL=' /etc/hangzhouwan/bridge.env \
  /etc/hangzhouwan/bridge-capture.env 2>/dev/null

# 3) 临时切换验证（不需要重启）
sudo systemctl reload-or-restart hangzhouwan-bridge

# 4) 拉一次健康确认
bridge-ctl health | python3 -m json.tool | grep -A 12 raw_capture
```

### 6.2 看 raw_capture 计数

```sh
# bridge-ctl capture --json 暴露 raw_capture_total / success / failed / dropped
bridge-ctl capture --json | python3 -m json.tool | grep -E "raw_capture_|enabled"
```

期望输出片段（成功路径）：

```json
{
  "enabled": true,
  "raw_capture_total": 12,
  "raw_capture_enqueued": 12,
  "raw_capture_success": 11,
  "raw_capture_failed": 1,
  "raw_capture_dropped": 0,
  "raw_capture_last_path": "/data/hangzhouwan/bridge/captures/raw/north_413221550_..._raw.png",
  "raw_capture_last_error": "",
  "raw_capture_last_success_age_sec": 5.2,
  "raw_capture_last_arm_accepted_age_sec": 5.2
}
```

### 6.3 列出最近参考帧

```sh
# 最新 20 张
ls -lt /data/hangzhouwan/bridge/captures/raw/ | head -21
# 计数
ls /data/hangzhouwan/bridge/captures/raw/ | wc -l
# 按 mmsi 过滤
ls /data/hangzhouwan/bridge/captures/raw/ | grep "north_413221550" | head
```

### 6.4 手工 ffmpeg 拉一帧（独立 sanity check）

```sh
# 与 RawCaptureClient 用的同一条命令（去掉 -frames:v 验证可达性）
ffmpeg -loglevel error -rtsp_transport tcp \
  -i "$CAPTURE_NORTH_URL" -frames:v 1 -y /tmp/manual_raw.png

# 用 feh / display / eog 查看
file /tmp/manual_raw.png
```

### 6.5 关闭 / 回滚

```sh
# 1) 在 bridge.yaml 把 enabled 翻 false
sudo sed -i 's/^  enabled: true$/  enabled: false/' /etc/hangzhouwan/bridge.yaml
# 2) 重启（或保留前 release 软链）
sudo systemctl reload-or-restart hangzhouwan-bridge
# 3) 健康确认
bridge-ctl capture --json | python3 -c "import json,sys; d=json.load(sys.stdin); print('raw.enabled=', d.get('enabled'))"
```

## 7. 设计取舍

| 决策 | 取舍 | 替代方案（未采用） |
|---|---|---|
| `_raw.png` 不进 `ready/` | 审计轨 vs 业务轨分离，避免污染下游消费 | 写入 `ready/`（会让下游 stats 误读） |
| 不改 C++ 二进制 | 隔离部署风险；C++ 端 JPEG 质量修改独立工作流 | 通过环境变量 / shared memory 注入 q（不现实） |
| 用 ffmpeg 而非 `h264_bm` 重拉 | 复用现有二进制，不引入 BM1684 SDK 依赖 | bridge 内集成 BM1684 SDK（部署复杂） |
| PNG 默认 / JPEG 可选 | PNG 无损、易对比；JPEG 节省空间但仍可能再出块 | 仅 PNG（已支持切换） |
| `bridge-capture.env` 兜底读取 | 避免 systemd unit 双 EnvironmentFile 部署变更 | 修改 systemd unit（Excludes 排除） |
| 队列满 dropped++ | 不阻塞 AIS 主循环 | 阻塞（违反 Loop 0 约束） |
| 路径清洗 `_sanitize` | 防止 mmsi / session_id 注入 `../` | 不洗（安全风险） |

## 8. 范围外（明确不做）

- 不修改 `bridge_capture_app` 二进制；
- 不改 `/data/hangzhouwan/releases/` 既有不可变 release；
- 不重写 `bridge_crossing/capture_trigger.py` 的 UDS 协议；
- 不引入 ffmpeg 之外的依赖；
- 不动 `systemd/hangzhouwan-bridge.service`（daemon 内部模块足够）；
- 不为 `_raw.png` 建立单独消费管线（不进 `ready/`、不进 events JSONL）；
- 不在 production 强制启用 `raw_capture.enabled: true`（operator 手动）。

## 9. 参考

- 抓拍质量基线与 8×8 块对比：[../.goal-task/raw-capture/state.md §现象](../.goal-task/raw-capture/state.md)
- 设计契约（RawCaptureClient 接口 / 错误矩阵 / 文件命名）：[../.goal-task/raw-capture/design.md](../.goal-task/raw-capture/design.md)
- 实施 TODO（Loops 0..5）：[../.goal-task/raw-capture/todo.md](../.goal-task/raw-capture/todo.md)
- 架构总览：[ARCHITECTURE.md §3.5](ARCHITECTURE.md)
- 部署：[DEPLOY.md](DEPLOY.md)
- 运维：[RUNBOOK.md](RUNBOOK.md)
- 排错：[TROUBLESHOOTING.md](TROUBLESHOOTING.md)
