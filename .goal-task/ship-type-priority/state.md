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
