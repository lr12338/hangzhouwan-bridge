# 状态：按 AIS 船型优先级 ARM

## Active truth (cycle 0, 2026-08-13)

### 桥端
- repo: /data/hangzhouwan-bridge
- current: 0.3.1-f504291 (PID 2756465)
- next: 0.4.0 (本目标)
- release root: /opt/hangzhouwan-bridge
- releases: 0.3.0-cf32e3d, 0.3.1-f504291, v0.2.0, v0.2.0.pre-events-today
- deploy tools: tools/release/{build,verify,activate}_release.sh
- activate: 原子切换 current/，保留 previous 可回滚
- AIS: pyais 2.4.0（系统级）已就绪

### 抓拍端
- repo: /home/linaro/hangzhouwan
- current: v3-9ff8f8b (PID 2766142)
- next: v4-XXX (本目标)
- release root: /data/hangzhouwan/releases
- releases: 含 baseline-662dac5, vpu-reconnect-* 多个
- deploy tools: tools/release/{build,verify,activate}_release.sh
- activate 含 --operational-recovery（南侧 RTSP 仍断）
- 北侧 RTSP：CAPTURE_NORTH_URL → /Channels/201 (H.264 25fps, 稳定)
- 输出目录：/data/hangzhouwan/bridge/captures/{pending,ready,failed,diagnostics}

### 关键约束
- 拖轮白名单 ship_type ∈ [50,54]（pilot=50/SAR=51/tug=52/port tender=53/law enforcement=54）
- 缺 AIS Type 5 → ship_type=0 → 按非拖轮放行（不阻塞 ARM）
- 当前 session 跑非拖轮 → 拖轮 ARM 进 pending 等
- 非拖轮不抢占进行中的拖轮 session
- session timeout 180s → 强制释放 bridge busy
- JPEG 文件名：*t<ship_type>*<mmsi|unknown> 段；tug/cargo 实船 → t70 / t52；缺 type5 → t0

## Cycle 0 (loop 1) — 入口评估

- 桥端源码 5 文件共 1192 行（models/decoder/capture_trigger/service/approach）
- 抓拍端 capture 模块 4 文件 (core/protocol/engine/uploader)；ctest 共 21 个二进制
- 桥端 pytest: 11 个文件 (test_approach/capture_trigger/control/daemon/decoder/decoder_json/detector/gate/geo/mqtt_source/persistence/replay_source/stats/systemd_unit)
- 抓拍端 python 测试通过 tests/run_tests.py；cpp 测试通过 ctest

## 风险点
- 桥端 pending queue 引入需保持 AIS 主循环不阻塞 → 必须异步驱动
- 抓拍端文件命名改动是 ABI break → 必须同步更新测试
- 部署顺序：先桥端，验证通过后再抓拍端

## TODO 状态
- [ ] 桥端：decoder Type 5
- [ ] 桥端：ApproachEvent/CaptureTriggerClient ship_type
- [ ] 桥端：pending queue + 排序
- [ ] 桥端：test_decoder + test_approach priority
- [ ] 桥端：build + activate + smoke
- [ ] 抓拍端：CaptureArmRequest/CaptureResult ship_type
- [ ] 抓拍端：protocol 解析 + filename 后缀
- [ ] 抓拍端：ctest + 新测试
- [ ] 抓拍端：build + activate --operational-recovery
- [ ] 端到端：双船同向模拟

## Cycle 1 (loop 2) - 桥端 0.4.0 部署

- 桥端 commit: feat(bridge) 4c8ac4d (12 files, +890/-57)
- build_release 0.4.0-4c8ac4d 成功
- activate 原子切换 current -> 0.4.0-4c8ac4d
- previous -> 0.3.1-f504291（可回滚）
- PID 2780091 运行 0.4.0-4c8ac4d
- 60s smoke: 服务 active / MQTT 收到 1253+ records / capture_trigger worker alive
- pytest 91/91 pass（38 个 priority/ship_type 相关 + 53 个其他）

## Cycle 2 (loop 3) - 抓拍端 v4-XXX 部署

- capture commit: feat(capture) d5988db (8 files, +123/-18)
- build_release v4-ship-type-d5988db 成功
- activate --operational-recovery -> **结果码 10**（接受南侧降级）
- PID 2782436 (bridge_capture_app) + 2782484 (dual_stream_app) 来自候选 release
- ctest 21/21 pass（capture_core 5 case / capture_protocol 7 case 含 1 个新 roundtrip）
- python tests 200/200 pass

## Cycle 3 (loop 4) - E2E priority + capture ARM 验证

- e2e_priority.py: 用 0.4.0-4c8ac4d release 真实代码，验证 4 船 cargo70→cargo80→tug52→pilot50
  按"非拖轮先"序 ARM 全部通过。
- test_e2e_arm.py: 真实 UDS 发 ARM 到生产 bridge_capture_app
  - cargo(70) accepted, status ship_type=70 ✓
  - tug(52) 在 busy 时被拒（bridge busy，符合 capture 单 session 语义）✓
  - 旧格式（缺 ship_type）默认 0 ✓
  - capture 日志打印 "ship_type=XX mmsi=413..." ✓
- test_capture_core.cpp::test_filename 单元测试覆盖 5 种格式：
  - 旧格式 t0 / cargo t70 / tug t52 / unknown mmsi t0 / 短 sid

## 已知局限

- Gate 5 真船 JPEG 文件名：未在生产视频中产生（test_video 无可检测目标），
  但 build_capture_filename(req.bridge, req.mmsi, fc.ts_ms, req.session_id, req.ship_type)
  已被单测覆盖，且 capture_engine.cpp 443 行的实际调用点已就位。
  真船来时按代码路径会产出 *t70* / *t52* / *t0* 文件名。
