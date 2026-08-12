# 杭州湾大桥南北通航孔过桥船舶分析 (`hangzhouwan-bridge`)

基于 MQTT AIS 实时位置流，检测穿越杭州湾跨海大桥**北/南通航孔**的船舶，
按天滚动写入 JSONL 事件 + 告警文件，提供 systemd 长驻 + 独立 `bridge-ctl` 运维 CLI。

## 设计原则：解耦

- **数据源** (`bridge_crossing.sources.AisSource`)：Mqtt / Replay / Stub 三种实现可替换
- **算法** (`bridge_crossing.detector.CrossingDetector`)：纯状态机，输入 `AisRecord`，输出 `CrossingEvent`
- **持久化** (`bridge_crossing.persistence.CrossingStore`)：默认 `JsonlRollingStore`
- **事件统计** (`bridge_crossing.stats.EventStats`)：纯内存聚合，零 I/O
- **告警** (`bridge_crossing.store_alerts.AlertStore`)：独立 JSONL，兼容 supervisor schema
- **控制面** (`bridge_crossing.control.ControlServer`)：Unix socket RPC，与 `business_enrichment` 同协议
- **服务编排** (`bridge_crossing.daemon.DaemonContext`)：三段式装配 + 信号处理 + 周期统计

后续对接 `business_enrichment` 时，新增 `AisStoreSource` 适配器即可，零侵入。

## 项目结构

```
bridge_crossing/
├── __init__.py
├── config.py          # YAML + env 加载
├── geo.py             # DMS↔decimal / haversine / 平面投影
├── gate.py            # GateLine
├── models.py          # AisRecord / CrossingEvent
├── trajectory.py      # MmsiState
├── detector.py        # CrossingDetector
├── persistence.py     # CrossingStore + JsonlRollingStore
├── decoder.py         # pyais 主路径 + JSON 格式 (hifleet) + 6-bit 后备
├── service.py         # BridgeCrossingService (含 on_event / on_source_status 回调)
├── stats.py           # EventStats (内存聚合)
├── control.py         # ControlServer / ControlClient (Unix socket RPC)
├── store_alerts.py    # AlertStore
├── daemon.py          # 长驻入口
└── sources/
    ├── __init__.py
    ├── mqtt_source.py
    ├── replay_source.py
    └── stub_source.py
bin/
├── bridge-ctl         # 运维 CLI (sh 包装)
└── bridge-ctl.py      # 运维 CLI (Python)
systemd/
└── hangzhouwan-bridge.service
config/
├── bridge.example.yaml
└── bridge.yaml
docs/
├── DEPLOY.md
├── RUNBOOK.md
├── STATS.md
└── TROUBLESHOOTING.md
```

## 坐标

| 名称 | 纬度 (DMS) | 经度 (DMS) | 十进制度 |
|---|---|---|---|
| 北下 | 30°34.085′N | 121°3.250′E | 30.56808, 121.05417 |
| 北通航孔 | 30°33.904′N | 121°2.835′E | 30.56507, 121.04725 |
| 北上 | 30°33.526′N | 121°2.141′E | 30.55877, 121.03568 |
| 南下 | 30°28.783′N | 121°7.280′E | 30.47972, 121.12133 |
| 南通航口 | 30°28.384′N | 121°6.727′E | 30.47307, 121.11212 |
| 南上 | 30°27.851′N | 121°5.890′E | 30.46418, 121.09817 |

## 检测算法

1. 桥轴：从「下」到「上」的米制方向向量。
2. 门线：在「通航孔」处沿桥轴投影=0，作为过桥判定点。
3. 侧判定：按沿桥轴投影与 `nav_along` 比较，得到 -1 / +1 / 0。
4. 状态机（每个 MMSI × 每座桥）：侧翻转即一次跨越，方向由 from→to 决定。
5. 防抖：`min_crossing_interval_sec` (默认 30s) + `min_displacement_m` (默认 20m)。

## 最小运行

```bash
# 直接跑 (无 systemd)
pip3 install -r requirements.lock
python3 scripts/run_live.py --config config/bridge.example.yaml

# 演示
python3 scripts/seed_demo.py

# 离线回放
python3 scripts/replay.py /path/to/events/*.jsonl.gz
```

## 部署到 systemd (生产)

```bash
# 1) 安装
sudo install -d -m 0755 -o hangzhouwan-business -g hangzhouwan /opt/hangzhouwan-bridge
sudo cp -r . /opt/hangzhouwan-bridge/releases/v0.2.0
sudo ln -sfn /opt/hangzhouwan-bridge/releases/v0.2.0 /opt/hangzhouwan-bridge/current
python3 -m venv /opt/hangzhouwan-bridge/current/venv
/opt/hangzhouwan-bridge/current/venv/bin/pip install -r requirements.lock

# 2) 配置
sudo install -d -m 0750 /etc/hangzhouwan
sudo install -m 0640 systemd/hangzhouwan-bridge.service /etc/systemd/system/
sudo tee /etc/hangzhouwan/bridge.env >/dev/null <<EOF
BRIDGE_MQTT_HOST=iot.hifleet.com
BRIDGE_MQTT_PORT=1883
BRIDGE_MQTT_CLIENT_ID=mqtt_hyw
BRIDGE_MQTT_USERNAME=mqtt_hyw
BRIDGE_MQTT_PASSWORD=mqtt_hyw
BRIDGE_MQTT_TOPICS=upAIS/#
BRIDGE_OUTPUT_DIR=/data/hangzhouwan/bridge/logs/bridge
EOF
sudo install -m 0640 config/bridge.example.yaml /etc/hangzhouwan/bridge.yaml
sudo install -d -m 0750 -o hangzhouwan-business -g hangzhouwan /data/hangzhouwan/bridge/logs/bridge

# 3) 启用
sudo systemctl daemon-reload
sudo systemctl enable --now hangzhouwan-bridge.service

# 4) 自检
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/bin/bridge-ctl preflight
```

详细步骤见 [docs/DEPLOY.md](docs/DEPLOY.md)。

## CLI 速查

| 命令 | 用途 |
|---|---|
| `bridge-ctl start` | 启动服务 |
| `bridge-ctl stop` | 停止服务 |
| `bridge-ctl restart` | 重启 |
| `bridge-ctl enable` / `disable` | 开机自启开关 |
| `bridge-ctl status` | 服务状态 + 关键计数 |
| `bridge-ctl health` | 健康状态 (HEALTHY/DEGRADED/FAILED) |
| `bridge-ctl stats` | 事件统计 (by_bridge / by_direction / hourly / top_ships) |
| `bridge-ctl events -n 50` | 最近 50 个事件 |
| `bridge-ctl events -b north -d upstream` | 按桥/方向过滤 |
| `bridge-ctl inspect 412345678` | 查询单船 |
| `bridge-ctl logs -f` | 跟踪 journald 日志 |
| `bridge-ctl reload` | 热重载配置 |
| `bridge-ctl preflight` | 启动前自检 |
| `bridge-ctl version` | 版本 |

详细运维见 [docs/RUNBOOK.md](docs/RUNBOOK.md)。

## 输出

### 事件 JSONL
`logs/bridge/crossings-YYYYMMDD.jsonl` (每行一个 JSON)，包含 `event_id / mmsi / ship_name / bridge / direction / entry_ts_ms / nav_hole_ts_ms / entry_point / nav_hole_point / lon_at_crossing / lat_at_crossing / course_at_crossing / speed_at_crossing / source_topic / schema_version`。

主键 `mmsi + nav_hole_ts_ms + bridge`，MQTT 重发不重复落库。

### 告警 JSONL
`logs/bridge/alerts-YYYYMMDD.jsonl`，每条 crossing 同步写入。Schema 与现有 `monitor/alerts.current.jsonl` 兼容（额外字段归入 `extra`）。

### 周期统计
daemon 每 30s 写一行 `INFO bridge_crossing.daemon | stats | events=N today=M by_bridge=... by_dir=... top=...` 到 journald。

## 测试

```bash
python3 -m pytest tests/ -v
```

43 个测试覆盖：geo / gate / detector / persistence / decoder / JSON decoder / mqtt source / stats / control / daemon 端到端 / 已有 30 个回归测试。

## 长期文档

- [docs/DEPLOY.md](docs/DEPLOY.md) — 完整部署指南
- [docs/RUNBOOK.md](docs/RUNBOOK.md) — 日常运维手册
- [docs/STATS.md](docs/STATS.md) — 统计参考
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) — 故障排查

## 已知非阻塞

- `paho-mqtt` v1 回调 API 已在 0.2.0 升级到 v2
- 当 broker 推送新 JSON schema 时扩展 `bridge_crossing/decoder.py::_decode_json` 即可
