# 杭州湾大桥南北通航孔过桥船舶分析 (`hangzhouwan-bridge`)

[![version](https://img.shields.io/badge/version-0.3.0-blue)](https://github.com/lr12338/hangzhouwan-bridge)
[![python](https://img.shields.io/badge/python-3.8%2B-green)]()

基于 MQTT AIS 实时位置流，检测穿越杭州湾跨海大桥**北/南通航孔**的船舶，
按天滚动写入 JSONL 事件 + 告警文件，提供 systemd 长驻 + 独立 `bridge-ctl` 运维 CLI。

📦 **GitHub**: <https://github.com/lr12338/hangzhouwan-bridge>
📚 **文档导航**: [架构](docs/ARCHITECTURE.md) | [开发指南](docs/DEVELOPMENT.md) | [部署](docs/DEPLOY.md) | [运维手册](docs/RUNBOOK.md) | [故障排查](docs/TROUBLESHOOTING.md) | [统计](docs/STATS.md) | [趋近预警](docs/APPROACH.md) | [MQTT格式](docs/MQTT_FORMATS.md)

## 实际生产数据

服务已在 `bm1684` (Hangzhouwan Business) 主机上跑通，1h54m 内的真实统计：

```
events_total = 6     by_bridge: {north: 6, south: 0}
uptime_s     = 6840  by_direction: {upstream: 5, downstream: 1}
records_seen = 288565
```

最近事件 (UTC)：

```
2026-08-12 04:15:53  north  upstream    413621270  (30.5642, 121.0469)  5.7 kn
2026-08-12 04:16:30  north  upstream    413438460  (30.5645, 121.0470)  5.4 kn
2026-08-12 04:16:49  north  upstream    414402160  (30.5643, 121.0469)  5.4 kn
2026-08-12 05:08:59  north  downstream  414402160  (30.5651, 121.0487) 13.9 kn
2026-08-12 05:24:52  north  upstream    413267250  (30.5646, 121.0469)  6.6 kn
```

> 6 事件 / 288,565 AIS 记录 = 0.002% 转换率。绝大多数 AIS 数据来自远海 / 长江口，过滤后只剩真正通过桥区的船。

## 设计原则：解耦

- **数据源** (`bridge_crossing.sources.AisSource`) — Mqtt / Replay / Stub 三种实现可替换
- **算法** (`bridge_crossing.detector.CrossingDetector`) — 纯状态机，输入 `AisRecord`，输出 `CrossingEvent`
- **持久化** (`bridge_crossing.persistence.CrossingStore`) — 默认 `JsonlRollingStore`
- **事件统计** (`bridge_crossing.stats.EventStats`) — 纯内存聚合
- **告警** (`bridge_crossing.store_alerts.AlertStore`) — 独立 JSONL，schema 兼容 supervisor
- **控制面** (`bridge_crossing.control.ControlServer`) — Unix socket RPC，与 `business_enrichment` 同协议
- **服务编排** (`bridge_crossing.daemon.DaemonContext`) — 三段式装配 + 信号处理

后续对接 `business_enrichment` 时新增 `AisStoreSource` 适配器即可，零侵入。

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
├── approach.py        # ApproachDetector (趋近预警 -> 抓拍ARM)
├── persistence.py     # CrossingStore + JsonlRollingStore
├── decoder.py         # pyais 主路径 + JSON 格式 (hifleet) + 6-bit 后备
├── service.py         # BridgeCrossingService (含回调)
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
├── bridge-ctl         # sh 包装 (定位到 /opt/.../bin/bridge-ctl.py)
└── bridge-ctl.py      # 运维 CLI
systemd/
└── hangzhouwan-bridge.service
tools/release/
├── build_release.sh
├── verify_release.sh
├── install_release.sh
└── activate_release.sh
config/
├── bridge.example.yaml
└── bridge.yaml
docs/
├── ARCHITECTURE.md       # 架构详解（数据流/模块/线程模型）
├── DEVELOPMENT.md        # 开发指南（关键文件/测试/修改流程）
├── DEPLOY.md
├── RUNBOOK.md
├── STATS.md
├── TROUBLESHOOTING.md
└── MQTT_FORMATS.md    # AIS payload 格式说明
tests/                 # 43 个测试
```

## 坐标

| 名称 | 纬度 (DMS) | 经度 (DMS) | 十进制度 |
|---|---|---|---|
| 北下 | 30°34.085′N | 121°3.250′E | 30.56808, 121.05417 |
| 北通航孔 | 30°33.904′N | 121°2.835′E | 30.56507, 121.04707 |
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

## 快速开始 (开发)

```bash
git clone https://github.com/lr12338/hangzhouwan-bridge.git
cd hangzhouwan-bridge
pip3 install -r requirements.lock
python3 scripts/seed_demo.py          # 合成 4 船 4 事件
python3 -m pytest tests/ -v           # 43 tests
```

## 部署到生产 (systemd)

```bash
# 1) 克隆到 /opt
sudo install -d -m 0755 /opt/hangzhouwan-bridge/releases
sudo git clone https://github.com/lr12338/hangzhouwan-bridge.git /opt/hangzhouwan-bridge/releases/v0.2.0
sudo ln -sfn /opt/hangzhouwan-bridge/releases/v0.2.0 /opt/hangzhouwan-bridge/current

# 2) venv
python3 -m venv /opt/hangzhouwan-bridge/current/venv
sudo chown -R hangzhouwan-business:hangzhouwan /opt/hangzhouwan-bridge/current/venv
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/venv/bin/pip install -r /opt/hangzhouwan-bridge/current/requirements.lock
# 注：Python 3.8 环境需手动装 pip (get-pip.py 3.8 版)，详见 DEPLOY.md

# 3) 单元 + env
sudo cp systemd/hangzhouwan-bridge.service /etc/systemd/system/
sudo tee /etc/hangzhouwan/bridge.env >/dev/null <<EOF
BRIDGE_MQTT_HOST=iot.hifleet.com
BRIDGE_MQTT_PORT=1883
BRIDGE_MQTT_CLIENT_ID=mqtt_hyw
BRIDGE_MQTT_USERNAME=mqtt_hyw
BRIDGE_MQTT_PASSWORD=mqtt_hyw
BRIDGE_MQTT_TOPICS=upAIS/#
BRIDGE_OUTPUT_DIR=/data/hangzhouwan/bridge/logs/bridge
EOF
sudo chmod 0640 /etc/hangzhouwan/bridge.env
sudo cp config/bridge.example.yaml /etc/hangzhouwan/bridge.yaml
sudo chown root:hangzhouwan /etc/hangzhouwan/bridge.yaml /etc/hangzhouwan/bridge.env
sudo chmod 0640 /etc/hangzhouwan/bridge.yaml
sudo install -d -m 0750 -o hangzhouwan-business -g hangzhouwan /data/hangzhouwan/bridge/logs/bridge

# 4) 启用
sudo systemctl daemon-reload
sudo systemctl enable --now hangzhouwan-bridge.service

# 5) CLI 软链
sudo ln -sf /opt/hangzhouwan-bridge/current/bin/bridge-ctl /usr/local/bin/bridge-ctl

# 6) 验证
bridge-ctl status
```

完整步骤见 [docs/DEPLOY.md](docs/DEPLOY.md)。

## CLI 速查

| 命令 | 用途 |
|---|---|
| `bridge-ctl start` / `stop` / `restart` | 服务启停 |
| `bridge-ctl enable` / `disable` | 开机自启开关 |
| `bridge-ctl status` | 服务状态 + 关键计数 |
| `bridge-ctl health` | 健康 (HEALTHY/DEGRADED/FAILED) |
| `bridge-ctl stats` | 聚合 (by_bridge / by_direction / hourly / top_ships) |
| `bridge-ctl events -n 20` | 最近 20 个事件 |
| `bridge-ctl events -b north -d upstream` | 按桥/方向过滤 |
| `bridge-ctl inspect 412345678` | 查询单船 |
| `bridge-ctl logs -f` | 跟踪 journald 日志 |
| `bridge-ctl reload` | 热重载 |
| `bridge-ctl preflight` | 启动前自检 |
| `bridge-ctl version` | 版本 |

## 输出

### 事件 JSONL (`crossings-YYYYMMDD.jsonl`)
每行一个 JSON：
```json
{
  "event_id": "87b985cd-153d-46fa-836d-a8c872f80570",
  "mmsi": "414402810",
  "ship_name": "",
  "bridge": "north",
  "direction": "upstream",
  "entry_ts_ms": 1786506380000,
  "nav_hole_ts_ms": 1786506601000,
  "entry_point": [121.058453, 30.570497],
  "nav_hole_point": [121.046587, 30.564537],
  "lon_at_crossing": 121.046587,
  "lat_at_crossing": 30.564537,
  "course_at_crossing": 242.0,
  "speed_at_crossing": 10.4,
  "source_topic": "upAIS/dtu_shui_yu",
  "schema_version": 1
}
```
主键 `mmsi + nav_hole_ts_ms + bridge`，MQTT 重发不重复落库。

### 告警 JSONL (`alerts-YYYYMMDD.jsonl`)
每条 crossing 同步写入：
```json
{
  "schema_version": 1,
  "ts_ms": 1786506601400,
  "level": "info",
  "kind": "crossing",
  "message": "bridge crossing: north upstream mmsi=414402810",
  "extra": { "mmsi": "414402810", "bridge": "north", "direction": "upstream", ... }
}
```
Schema 与现有 `monitor/alerts.current.jsonl` 兼容（额外字段归入 `extra`）。

### 周期统计日志
daemon 每 30s 写一行到 journald：
```
INFO bridge_crossing.daemon | stats | events=N today=M by_bridge=... by_dir=... top=...
```

## 测试

```bash
python3 -m pytest tests/ -v
```

**43 个测试通过**：geo / gate / detector / persistence / decoder / JSON decoder / mqtt source / stats / control / daemon 端到端。

## 长期文档

- [docs/DEPLOY.md](docs/DEPLOY.md) — 完整部署指南（含 venv / 权限 / systemd）
- [docs/RUNBOOK.md](docs/RUNBOOK.md) — 日常运维 (start/stop/status/logs/...)
- [docs/STATS.md](docs/STATS.md) — 统计字段定义 + 典型查询
- [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) — 11 类常见故障
- [docs/MQTT_FORMATS.md](docs/MQTT_FORMATS.md) — AIS payload 格式 (AIVDM + hifleet JSON)
- [CHANGELOG.md](CHANGELOG.md) — 版本变更

## 凭证说明

- **PDF 中给的 `hangzhouwan_lurui`** 已测试，broker 返回 `Not authorized`（账号无效或 IP 受限）
- **生产用的 `mqtt_hyw`** 是当前 hifleet 平台的有效账号，能正常连接并接收 AIS
- 真实凭证在 `/etc/hangzhouwan/bridge.env`，**不**入库；`config/bridge.example.yaml` 仅含占位
- 切换账号只需改 env 文件 + `systemctl restart`

## License

Internal project of Hangzhouwan Business platform.
