# 变更日志 (CHANGELOG)

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>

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
