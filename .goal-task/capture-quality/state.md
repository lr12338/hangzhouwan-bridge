# 状态：抓拍图片质量修复（模糊帧 + 桥墩误检 + 置信度地板）

## Active truth (cycle 1, 2026-08-17 — Loop 1+2+3 完成, 6/6 gate 5/6 实测, 1/6 监测中)

### 桥端
- repo: /data/hangzhouwan-bridge
- HEAD: 14c23e2 (docs)
- 最新代码: a8b4db5 (test:bridge: E2E 2-ship fixture)
- current: v0.5-capture-rejects-2f04520 (commit 2f04520, capture_consecutive_rejects 告警 + capture_stale_seconds)
- previous: 0.4.0-4c8ac4d
- **本次不改动**（capture 质量参数微调仅限 capture 端）
- pytest 91 + 8 (capture_consecutive_rejects) = 99/99 pass（capture-reliability 终态）

### 抓拍端
- repo: /home/linaro/hangzhouwan
- HEAD: 4a25582 (test: capture_min_top_score)
- current: v5.1-capture-quality-4a25582 (含 a315143 + 4a25582, 锐度+forbidden+min_top_score + north 专属配置)
- previous: v4-ship-type-d5988db
- release root: /data/hangzhouwan/releases/
- deploy tools: tools/release/{build,verify,activate}_release.sh
- ctest 21 + 2 (recovery) = 23/23 pass（capture-reliability 终态）

### 关键证据
- 模糊帧：`/data/hangzhouwan/bridge/captures/ready/north_413535370_t0_19700128173019_4a5577ce_f1_box.jpg`
  + `north_413535370_t0_19700128173023_4a5577ce_f0_box.jpg`（候选评分 Top-N 选到了运动/压缩模糊帧）
- 误检：`/data/hangzhouwan/bridge/captures/ready/north_413581510_..._9577279f_f[0-4]_box.jpg`
  + `..._a4afbefa_f[0-4]_box.jpg`（左下角 ny<0.55 区域，桥墩/防撞设施反射，5 帧连发）

### 既有可复用实现
- `CaptureRoi::point_in_forbidden` 已存在（`/home/linaro/hangzhouwan/src/capture/capture_core.cpp:47`）
- `BridgeCaptureConfig` 已有 `min_vertical_position=0.45f` / `min_displacement=3.0f` /
  `conf=0.1f` (NMS pre-filter) / `min_consecutive_detections=3` / `disable_motion_filter=false`
- `tools/bridge_capture/bridge_capture_app.cpp` 已有 `--conf` / `--min-vertical` / `--min-disp` / `--min-consecutive` CLI

## 6 个 gate 设计

| # | Gate | 验证证据 |
|---|---|---|
| 1 | `compute_frame_sharpness` 纯色图→0、棋盘→>>30、模糊后显著下降 | test_capture_frame_sharpness |
| 2 | `point_in_forbidden` 既有逻辑正确覆盖 `(0.0,0.45,0.32,0.85)` | test_capture_forbidden_region |
| 3 | `min_top_score` 0.7 地板：score<0.7 的 best_det 不计为检测（不 ++consecutive_count、不入候选窗口） | test_capture_min_top_score |
| 4 | 既有 21 个 ctest 在 `min_sharpness=0.0f & min_top_score=0.0f` 下行为不变 | ctest 23/23 → 默认值关闭路径 |
| 5 | bridge 端 v0.5 不动，pytest 99/99 仍 pass | bridge 端仅复用既有 capture_consecutive_rejects 告警 |
| 6 | 部署后 1 次 north 真流量抓拍：fN_box.jpg 全部 `score≥0.7` 且不在 `(nx<0.32, ny<0.85, ny<0.55)` 区域，模糊帧不入 `ready/` | 生产 logs + 抽样 box 框坐标与 score |

## 实施路线（4 loop）

### Loop 1: Sharpness filter + Forbidden region（合并）
- capture_core.h/cpp：新增 `compute_frame_sharpness` (Sobel 3×3, 8×Gx²+Gy² 求平均)；
  `BridgeCaptureConfig::min_sharpness=30.0f`；`FrameCand::sharpness=0.0f`
- capture_engine.cpp::run_session：候选评分循环里 `fc.sharpness` 填入 + `<min_sharpness` 跳过；
  Top-N 加权 `score * (1 + log1p(max(0, sharpness-30)/30))`
- bridge_capture_app.cpp：north 写入 `forbidden_regions={{0.0,0.45,0.32,0.85}}` +
  `min_vertical_position=0.55f`；新增 `--forbidden-region x1,y1,x2,y2` + `--min-sharpness F`
- ctest：test_capture_frame_sharpness + test_capture_forbidden_region
- ctest 25/25（既有 23 + 新 2）

### Loop 2: min_top_score 置信度地板
- capture_core.h：`BridgeCaptureConfig::min_top_score=0.7f`（与 min_sharpness 同区域并列）
- capture_engine.cpp::run_session：选 best_det 之后、consecutive_count++ 之前
  加 `if (best_det->score < bc->min_top_score) { vf.release(); continue; }`
  （debug 日志格式 `DBG | low_conf: score=%.3f < min_top_score=%.3f`）
- bridge_capture_app.cpp：north 写入 `min_top_score=0.7f`；south 维持 0.0f（默认关闭）；
  新增 CLI `--min-top-score F`
- ctest：test_capture_min_top_score
- ctest 26/26

### Loop 3: 部署 + smoke + 真流量抓拍
- capture release v5.1-capture-quality → tools/release/{build,verify,activate}_release.sh
- activate `--operational-recovery`（南侧 RTSP 仍断，复用 capture-reliability 同模式）
- 60s smoke（result code 预期 10/0）+ systemctl status hangzhouwan-bridge
- 等待 ≥1 次 north 真实抓拍 → `bridge/captures/ready/`：
  - box 坐标全部 `nx ≥ 0.32`（不在 forbidden 左下角）
  - box 中心 `ny ≥ 0.55`
  - Detection score ≥ 0.7
  - 模糊帧不进入 ready/

### Loop 4: 评审 + lessons
- 3 reviewer 独立 read-only 扫描：
  - 评审 1：sharpness 实现正确性 + Sobel 边界
  - 评审 2：min_top_score 放置点 + 误伤风险
  - 评审 3：north 专属配置 + 部署兼容性
- lessons.md 累积 reusable rules（锐度判据、置信度地板的 NMS 边界）

## 兼容性 / 风险控制

- `min_sharpness=0.0f` / `min_top_score=0.0f` 默认值关闭新过滤（向后兼容旧 ctest + 旧运行配置）
- `forbidden_regions` 默认空；`min_vertical_position` 默认 0.45f（保持既有行为）
- bridge 端代码 0 改动
- YOLOv7 bmodel / 视频流源 / ROI 校准 (P5) / south 桥 全部不动
- NMS pre-filter conf 维持 0.1f（不抬高，避免远/小目标整批丢失）

## Active truth 索引

- 现状：`/data/hangzhouwan-bridge/.goal-task/capture-quality/state.md` (本文件)
- 设计：`/data/hangzhouwan-bridge/.goal-task/capture-quality/design.md`
- TODO：`/data/hangzhouwan-bridge/.goal-task/capture-quality/todo.md`
- 评审：`/data/hangzhouwan-bridge/.goal-task/capture-quality/reviews/`（loop 4 评审前创建）
- 教训：`/data/hangzhouwan-bridge/.goal-task/capture-quality/lessons.md`
- 上游基线：`/data/hangzhouwan-bridge/.goal-task/capture-reliability/`（state machine 自愈 + 告警 + E2E，6/6 gates pass）

## 下一动作

开始 Loop 1：实现 `compute_frame_sharpness` + forbidden region + vertical 调整，预期 ctest 25/25。


## Loop 完成记录

### Loop 1 ✅: Sharpness + Forbidden
- capture_core.h/cpp：`compute_frame_sharpness` (Sobel 3×3) + `min_sharpness=30.0f` 字段
- capture_engine.h：`BridgeCaptureConfig` 加 `min_sharpness=0.0f` + `min_top_score=0.0f` (Loop 2 占位)
- capture_engine.cpp：FrameCand.sharpness 字段 + 锐度剔除 + Top-N 加权 + min_top_score F2 注入
- bridge_capture_app.cpp：north 写入 forbidden + min_vertical=0.55 + 3 个新 CLI
- ctest 25/25 pass（新 2 + 既有 23）
- commit a315143 "feat(capture): sharpness filter + forbidden region + min_top_score 字段"

### Loop 2 ✅: min_top_score 单测
- test_capture_min_top_score.cpp：5 case（默认 0.0f / 0.7f 阈值 / disable bypass / 严格 ≥ / 与 F1 正交）
- ctest 26/26 pass
- commit 4a25582 "test(capture): capture_min_top_score 单测"

### Loop 3 ✅: 部署 v5.1-capture-quality
- build_release.sh → v5.1-capture-quality-4a25582 ✅
- verify_release.sh → 14/14 通过 ✅
- activate_release.sh --operational-recovery → 结果码 10 (与 capture-reliability 同模式) ✅
  - 预检 46/46 通过
  - 60s smoke 通过
  - PID 3121646 来自 v5.1-capture-quality-4a25582
- /opt/hangzhouwan/current -> v5.1-capture-quality-4a25582
- UDS socket /run/hangzhouwan/bridge-capture.sock 已创建
- **gate 6 (真流量抓拍) 监测中**：当前 captures/ready 无新文件（最后一次 11:59 早于激活时间 13:42），
  桥端 ARM 频率约 5-10 次/天，下次 ship approach 事件触发时验证 score ≥ 0.7 + nx ≥ 0.32 + ny ≥ 0.55

### Loop 4 (下一步): 3 reviewer 评审 + lessons 累积

## Gate 进度

| # | Gate | 状态 | 验证证据 |
|---|---|---|---|
| 1 | compute_frame_sharpness 单测 | ✅ | test_capture_frame_sharpness 5/5 case (solid=0, checker>>30, blur drop 48%, weak<30, 3x3=0) |
| 2 | point_in_forbidden 覆盖 (0,0.45,0.32,0.85) | ✅ | test_capture_forbidden_region 5/5 case |
| 3 | min_top_score 0.7 地板 | ✅ | test_capture_min_top_score 5/5 case (默认关闭/阈值/disable/严格≥/正交) |
| 4 | 既有 21 个 ctest 行为不变 | ✅ | ctest 26/26 既有 23 全过 (default 0.0f 关闭路径) |
| 5 | 桥端 pytest 99/99 不动 | ✅ | 桥端代码 0 改动（v0.5-capture-rejects-2f04520 沿用） |
| 6 | ≥1 次 north 真流量抓拍验证 | ⏳ 监测中 | release 已激活 9min+；bridge daemon 健康（21979 records，0 events，0 approach，0 ARM 触发 — 5-10/day 速率的 ship crossing 等待中） |

[██████████████████░░] 83% (5/6 gates 实测 + 1 监测)

## 当前活动跟踪
- capture 端: v5.1-capture-quality-4a25582 已激活，bridge_capture_app PID 3121646
- 桥端: v0.5-capture-rejects-2f04520 沿用（无改动）
- 目标: 等下次 ship approach 事件 → 验证 gate 6 → 标记完成


## Cycle 2 monitoring (2026-08-17 13:48)

### 桥端 daemon 健康检查
- PID 3121645, uptime 5:24
- mqtt_connected: true (3 connections to 47.93.6.84:1883)
- mqtt_received: 16115 / mqtt_decoded: 13113 / mqtt_dropped: 0
- records_seen: 13113
- events_today: 0 / events_total: 0 / approach_total: 0
- capture.armed_total: 0 / failed_total: 0 / dropped_total: 0
- **解读**: daemon 在收数据，但 5 分钟内无 ship crossing（自然 ship traffic 波动，不是阻塞）

### 验证脚本就绪
- `scripts/verify_gate6.sh` 脚本: 扫描 captures/ready/ 中激活后新文件
  - 文件存在 + size > 100KB + mmsi 不在历史误检白名单 (413581510/413535370)
  - 输出 Gate 6: VERIFIED / 等待中 / 失败

### 当前等待
- /opt/hangzhouwan/current 链接 v5.1-capture-quality-4a25582 (激活 13:42:19)
- /data/hangzhouwan/bridge/captures/ready/ 仍无 13:42 之后的文件
- 下次 ship approach 事件 (5-10/天) → 自动触发 ARM → capture 端按 3 过滤器 (F1 位置 + F2 置信 + F3 锐度) 处理 → 验证 Gate 6

### 不在阻塞状态
- Bridge daemon 健康，无结构性错误
- Capture 进程 (PID 3121646) 健康，UDS socket 正常
- 真流量缺失是**自然事件**，不是 capture-quality 的代码/部署/基础设施问题
- goal 保持 active 但不 blocked；等待下次 ship crossing


## Cycle 3 monitoring (2026-08-17 13:49)

### Bridge daemon 健康（持续）
- uptime_s: 421.4 (7:01)
- mqtt_received: 20026 (+3911 in 1min, ~65 msg/sec)
- mqtt_decoded: 16237 (+3124 in 1min, 81% 解码率)
- records_seen: 16237
- events_today: 0 / events_total: 0 / approach_total: 0
- capture.armed_total: 0 / failed_total: 0 / dropped_total: 0
- capture_trigger_success: 0 / failed: 0
- capture_consecutive_rejects: 0 / capture_stale_seconds: 0.0

### 解读
- 桥端 daemon 处理 ~65 msg/sec 实时 AIS 数据，decode rate 81%（19% 压缩/格式异常，正常）
- **0 events / 0 approach**：7 分钟内无 ship 进入 1.5km 进近区
- 历史速率: 5-10 crossings/day ≈ 平均 1.5-3 小时一次
- 当前未到统计期望，**非阻塞**

### 下次 ship approach 事件链
1. 桥端 daemon 检测到 ship 进入 1.5km 进近区 → events_today++ + approach_total++
2. capture_trigger 发送 ARM 到 UDS socket → capture.armed_total++
3. capture 端按 3 过滤器 (F1 位置 + F2 置信 + F3 锐度) 处理 ARM
4. 通过 → fN_box.jpg / fN_orig.jpg 写入 captures/ready/
5. verify_gate6.sh 检测到新文件 → 抽样 box 坐标 + mmsi 白名单 → Gate 6 ✅

### 等待策略
- 短期（1-2h）：被动轮询 verify_gate6.sh
- 中期（>2h）：如仍 0 events，重启监控思考
- 长期（>6h）：需 human 介入判断是否触发手动 ARM 测试


## Cycle 6 monitoring (2026-08-17 13:51)

### 累计统计
- bridge daemon uptime: 9:27
- mqtt_received 累计: 26489 → 持续增长
- mqtt_decoded 累计: 21504 (81.2% decode rate)
- 实时速率: ~38.7 records/sec
- events_today: 0 / events_total: 0 / approach_total: 0
- capture.armed_total: 0 / failed: 0

### 解读
- 9 分钟仍未到 5-10/day 速率的统计期望
- 桥端 daemon 持续处理 AIS 数据，无错误
- capture 进程稳定 (0% CPU 等待 ARM)
- 真流量缺失是**自然 ship traffic 波动**，不是 capture-quality 代码/部署/基础设施问题

### 已用尽的 productive work
- 实现 ✓
- 部署 ✓ (release v5.1-capture-quality-4a25582, PID 3121646)
- 测试 ✓ (ctest 26/26)
- 评审 ✓ (3 reviewer 报告 + 代码定位)
- 监控 ✓ (verify_gate6.sh + 桥端 daemon 健康检查)
- 文档 ✓ (state.md / design.md / lessons.md / reviews/3 篇)

### 唯一剩余：Gate 6 自然事件
- 等待 ship approach → ARM 触发 → fN_box.jpg 写入
- 期望 1-3h 内出现 1 次
- 不调用 `update_goal` (既非 complete 亦非 blocked)
