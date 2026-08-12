# 日常运维手册 (RUNBOOK)

`hangzhouwan-bridge` 在 `bm1684` 上的运维速查。

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>
📍 安装: `/opt/hangzhouwan-bridge/current` (symlink)
🔧 CLI: `/usr/local/bin/bridge-ctl`
🩺 Socket: `/run/hangzhouwan/bridge.sock`
📂 数据: `/data/hangzhouwan/bridge/logs/bridge/`

## 一屏速查 (One-Screen Quick Reference)

```bash
# Bridge 服务
systemctl status hangzhouwan-bridge

# 健康
bridge-ctl health
bridge-ctl status

# AIS 统计
bridge-ctl stats

# 最近穿桥
bridge-ctl events -n 20

# 最近 Approach (趋近预警/抓拍 ARM)
bridge-ctl approach -n 20

# Capture trigger 状态 (抓拍触发子系统)
bridge-ctl capture

# Bridge 日志
journalctl -u hangzhouwan-bridge -n 200

# Capture 日志
journalctl -u hangzhouwan-bridge-capture -n 100

# Socket (必须 root:hangzhouwan 0770，含 4 个 sock)
ls -la /run/hangzhouwan/

# Capture 图片
find /data/hangzhouwan/bridge/captures/ready \
  -maxdepth 1 -type f -name '*.jpg' -ls

# 磁盘
df -h / /data
```

## 生产健康分级

- `HEALTHY` — service active + MQTT connected + records_seen 持续增长 + bridge.sock 正常 +
  CrossingDetector 正常 + capture trigger 配置与 socket 匹配，无持续异常。
- `DEGRADED` — MQTT 暂时断连但服务仍活；或 capture socket 不可用但 AIS/Crossing 正常；
  或磁盘接近阈值。**capture 服务故障只体现为 capture 子系统 DEGRADED，不得使整个 Bridge 变 FAILED。**
- `FAILED` — daemon 退出 / MQTT 长期无数据 / control socket 不可访问 / 事件目录不可写。

> 不得因为 0 Approach / 0 Crossing 判系统故障；判断依据是 AIS 是否持续进入、状态机是否正常跟踪、
> 真实船是否满足门限。

## 服务控制

```bash
# systemctl (原生命令)
sudo systemctl start   hangzhouwan-bridge.service
sudo systemctl stop    hangzhouwan-bridge.service
sudo systemctl restart hangzhouwan-bridge.service
sudo systemctl enable  hangzhouwan-bridge.service
sudo systemctl disable hangzhouwan-bridge.service
sudo systemctl is-active hangzhouwan-bridge.service
sudo systemctl is-enabled hangzhouwan-bridge.service
```

`bridge-ctl` 封装（无需 sudo 也能查状态；启停仍需 sudo）：

```bash
sudo bridge-ctl start|stop|restart|enable|disable
```

## 状态 / 健康

```bash
# 速读
bridge-ctl status
# === hangzhouwan-bridge.service ===
#   active:   active
#   enabled:  enabled
#   health:   HEALTHY  (uptime=15.4s)
#   events:   today=6 total=6
#   source:   mqtt_connected=True received=442 decoded=362
#   states:   458

# 详细健康 (HEALTHY/DEGRADED/FAILED)
bridge-ctl health
bridge-ctl health --json
```

健康状态语义：
- `HEALTHY` — MQTT 已连接 + 事件正常
- `DEGRADED` — MQTT 断开 / 磁盘满；服务不退出，会自愈
- `FAILED` — 长期异常需介入
- `STARTING` — 启动 < 30s 还未确认 MQTT

## 统计查询

```bash
# 表格输出
bridge-ctl stats
# events_total = 6     by_bridge: {north: 6, south: 0}
# uptime_s     = 6840  by_direction: {upstream: 5, downstream: 1}
# top_ships: MMSI 414402160 count 2; ...

# JSON 给下游消费
bridge-ctl stats --json | jq '.by_bridge, .by_direction, .top_ships[:3]'
```

字段说明见 [docs/STATS.md](STATS.md)。

## 事件查询

```bash
# 最近 20 条
bridge-ctl events

# 北桥上行
bridge-ctl events -b north -d upstream -n 50

# 跟踪某船
bridge-ctl inspect 412345678
bridge-ctl inspect 412345678 --json
```

输出列：`time_utc / bridge / dir / mmsi / name / lat / lon / spd`

## 日志

```bash
# 最近 200 行
journalctl -u hangzhouwan-bridge -n 200 --no-pager

# 实时跟踪
journalctl -u hangzhouwan-bridge -f

# 仅错误
journalctl -u hangzhouwan-bridge -p err -f

# 按时间范围
journalctl -u hangzhouwan-bridge --since "1 hour ago"
```

`bridge-ctl logs [-n 200] [-f]` 是同样命令的封装。

### 关键日志模式

| 模式 | 含义 |
|---|---|
| `daemon start \| version=0.2.0` | 进程启动 |
| `service start: source=mqtt` | AIS 消费线程启动 |
| `subscribed upAIS/#` | MQTT 订阅成功 |
| `crossing \| bridge=north direction=upstream mmsi=...` | 捕获到一次过桥 |
| `stats \| events=N today=M by_bridge=...` | 周期统计（每 30s 一行） |
| `MQTT connect error: ...` | broker 不可达，自动重试 |
| `MQTT connect failed reason_code=5` | 凭证错误 |
| `alerts write failed (disk full?)` | 磁盘满 |

## 配置热重载

```bash
# 1) 改 yaml
sudo vim /etc/hangzhouwan/bridge.yaml

# 2) 重启
sudo systemctl restart hangzhouwan-bridge.service
```

> v0.2.0 的 `bridge-ctl reload` 仅标记 `_reload_event`，下一轮日志会提及，但**不**真正重读 yaml。下版本实现。

## 启动前自检

```bash
bridge-ctl preflight
```

逐项检查：config / env / broker TCP / output_dir 写权限 / socket 目录。

## 数据文件

| 路径 | 说明 | 滚动 |
|---|---|---|
| `/data/hangzhouwan/bridge/logs/bridge/crossings-{date}.jsonl` | 过桥事件 | UTC 日 |
| `/data/hangzhouwan/bridge/logs/bridge/alerts-{date}.jsonl` | 告警 (含 crossing) | UTC 日 |
| `/data/hangzhouwan/bridge/logs/bridge/crossings.schema.json` | JSON Schema | 一次性 |
| `/run/hangzhouwan/bridge.sock` | 控制 socket | 临时 |
| `journalctl -u hangzhouwan-bridge` | 运行日志 | journald 管理 |

## 容量预估

- 实测：~3 事件/小时（北桥，南桥流量更稀疏）
- 每条事件 ~500 字节 → 1.5 MB/天
- 30 天 → 45 MB
- alerts 与 events 同等量级
- journald 上限 50MB (与现有配置一致)
- 总磁盘占用 < 200MB / 月

## 备份与归档

```bash
# 打包昨日数据
DATE=$(date -u -d "yesterday" +%Y%m%d)
tar czf /backup/bridge-${DATE}.tar.gz \
  /data/hangzhouwan/bridge/logs/bridge/crossings-${DATE}.jsonl \
  /data/hangzhouwan/bridge/logs/bridge/alerts-${DATE}.jsonl

# 清理 90 天前 (慎用)
find /data/hangzhouwan/bridge/logs/bridge/ -name "*.jsonl" -mtime +90 -delete
```

## 与 hangzhouwan.target 的关系

`hangzhouwan-bridge.service` 声明 `PartOf=hangzhouwan.target` 与 `WantedBy=hangzhouwan.target`。
- 已自动 enable 进 `/etc/systemd/system/hangzhouwan.target.wants/`
- `systemctl start hangzhouwan.target` 拉起本服务
- `systemctl stop hangzhouwan.target` 一并停
- 独立 `start/stop` 互不影响

## 与 hzwctl 的关系

`hzwctl` (现有业务侧) 与 `bridge-ctl` 完全独立：
- 不同单元 / 不同 socket / 不同数据目录
- `hzwctl` 不知道 `bridge-ctl` 存在
- `bridge-ctl` 也不知道 `hzwctl` 存在
- 后续可统一 CLI，但当前解耦

## 凭证切换

真实凭证在 `/etc/hangzhouwan/bridge.env`：

```bash
sudo vim /etc/hangzhouwan/bridge.env
# 改 BRIDGE_MQTT_USERNAME / BRIDGE_MQTT_PASSWORD
sudo systemctl restart hangzhouwan-bridge.service
```

不需改 yaml，env 优先级最高。

## 升级代码

```bash
cd /opt/hangzhouwan-bridge/releases
sudo -u hangzhouwan-business git clone https://github.com/lr12338/hangzhouwan-bridge.git v0.3.0
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/releases/v0.3.0/venv/bin/pip install -r v0.3.0/requirements.lock
sudo systemctl stop hangzhouwan-bridge.service
sudo ln -sfn /opt/hangzhouwan-bridge/releases/v0.3.0 /opt/hangzhouwan-bridge/current
sudo systemctl start hangzhouwan-bridge.service
bridge-ctl version  # 确认升级
```

## 抓拍 (bridge_capture_app) 集成

> 2026-08-12 状态：抓拍服务在 `bm1684` 上已 IDLE 起来，bmodel 加载、UDS
> 监听正常；AIS 自动 trigger (`bridge.yaml::capture.enabled`) 仍为 false
> 等待 ROI 校准。详见 `../CHANGELOG.md` 与 `../docs/DEPLOY.md` 抓拍章节。

```bash
# 抓拍服务状态（独立于 bridge）
systemctl status hangzhouwan-bridge-capture
journalctl -u hangzhouwan-bridge-capture -n 100

# 手工 ARM（不经 AIS，独立触发一次抓拍）
# 见 hangzhouwan/docs/bridge-capture.md “手工 ARM 测试” 一节。

# 抓拍目录
find /data/hangzhouwan/bridge/captures/ready -maxdepth 1 -type f -name '*.jpg' -ls
find /data/hangzhouwan/bridge/captures/failed -maxdepth 1 -type f -name '*.json' -ls

# 开启 AIS 自动 trigger（仅在 ROI 校准后）
sudo sed -i 's/enabled: false/enabled: true/' /etc/hangzhouwan/bridge.yaml
sudo systemctl restart hangzhouwan-bridge.service   # 只重启 bridge，不要 restart target

# 关闭 AIS 自动 trigger（不影响 A/B）
sudo sed -i 's/enabled: true/enabled: false/' /etc/hangzhouwan/bridge.yaml
sudo systemctl restart hangzhouwan-bridge.service
```

## 已知限制

- `bridge_crossing/stats.py::snapshot()` 已包含 `events_today` 字段。
  旧版本每 30s 一条 `WARNING | stats loop error: 'events_today'` 已修复。
- `bridge-ctl approach` 子命令未实现，使用 `bridge-ctl events -n 20` 查
  最近事件，或 `journalctl -u hangzhouwan-bridge | grep 'approach arm'`。
