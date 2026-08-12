# 事件统计参考 (STATS)

`bridge-ctl stats` 与 control socket `stats` 命令返回的字段含义。

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>

## stats snapshot 字段

```json
{
  "schema_version": 1,
  "uptime_s": 6840,
  "events_total": 6,
  "events_recent_kept": 6,
  "by_bridge": {"north": 6, "south": 0},
  "by_direction": {"upstream": 5, "downstream": 1},
  "by_bridge_direction": {
    "north/upstream": 5,
    "north/downstream": 1
  },
  "hourly": [
    {"bucket": "2026081203", "count": 1},
    {"bucket": "2026081204", "count": 3},
    {"bucket": "2026081205", "count": 2}
  ],
  "top_ships": [
    {"mmsi": "414402160", "name": "", "count": 2},
    {"mmsi": "413267250", "name": "", "count": 1},
    {"mmsi": "413438460", "name": "", "count": 1},
    {"mmsi": "413621270", "name": "", "count": 1},
    {"mmsi": "414402810", "name": "", "count": 1}
  ],
  "tracked_mmsi": 5
}
```

| 字段 | 含义 |
|---|---|
| `schema_version` | dict schema 版本，便于向后兼容 |
| `uptime_s` | 进程启动到现在的秒数 |
| `events_total` | 启动以来累计过桥事件数（不去重，dedupe 在 store 侧） |
| `events_recent_kept` | 当前缓存的最新事件条数（最多 200） |
| `by_bridge` | 按 `north`/`south` 分桶 |
| `by_direction` | 按 `upstream`/`downstream` 分桶 |
| `by_bridge_direction` | 桥×方向交叉桶 |
| `hourly` | 最近 24 小时每小时桶 (UTC `YYYYMMDDHH`)，按时间升序 |
| `top_ships` | MMSI 出现次数 Top 10，最多返回 top 100 中的前 10 |
| `tracked_mmsi` | 内部状态表中 MMSI 数量（同一 MMSI 跨南北桥算 2 个） |

> **name 字段为空的说明**：当前 broker 大部分 topic (`upAIS/base_*` / `upAIS/yi_feng`) 用 AIVDM 格式，AIVDM 类型 1/2/3 不携带船名。带船名的 JSON 格式 (`upAIS/dtu_shui_yu`) 才会填充 name。

## events today (health)

`bridge-ctl health` 与 socket `health` 返回 `events_today`：按 UTC 当天日期前缀聚合的 `hourly` 桶总和。

## 典型查询

### 最近 1 小时过桥数
```bash
bridge-ctl stats --json | jq '[.hourly[] | select(.bucket >= "2026081211")] | map(.count) | add'
```

### 北桥 / 南桥流量对比
```bash
bridge-ctl stats --json | jq '.by_bridge'
# {"north": 6, "south": 0}
```

### Top 10 高频过桥船
```bash
bridge-ctl stats --json | jq '.top_ships[:10]'
```

### 24 小时按时段分布
```bash
bridge-ctl stats --json | jq '.hourly'
```

### 单船历史
```bash
bridge-ctl inspect 414402160
# === MMSI 414402160 ===  events=2
#   2026-08-12 04:16:49  north upstream    (30.5643, 121.0469)
#   2026-08-12 05:08:59  north downstream  (30.5651, 121.0487)
```

## 与 events JSONL 对账

events JSONL 是真实落盘的 source of truth，stats 是内存聚合的派生视图。
对账脚本示例：

```bash
# 1) 今日 events JSONL 总数
TODAY=$(date -u +%Y%m%d)
wc -l /data/hangzhouwan/bridge/logs/bridge/crossings-${TODAY}.jsonl

# 2) stats 中 events_today
bridge-ctl health --json | jq .events_today

# 两者应近似相等（差 ≤ event_log_every 的最近几条未落盘）
```

如果差异持续 > 1 分钟的累计，说明：
- store 写入阻塞（检查磁盘 / journald）
- 或控制面 stats 与 service 跨进程（本设计是单进程，不会发生）

## 内存边界

- `hourly` 桶：最多 24
- `top_ships`：最多 100 (满后 LRU 淘汰最低计数)
- `recent events`：最多 200 (用于 `events` / `inspect` 命令)
- 每 MMSI 事件索引：最多 50

正常情况下，stats 内存 < 1 MB。超过则说明某个 MMSI 异常刷数据 — 用 `inspect` 排查。

## 持久化建议 (当前不实现)

如果需要历史 > 24h 的统计或更深的 top_ships，建议二选一：

### 1) 每日 cron 抓 stats 落盘
```cron
# /etc/cron.d/bridge-stats
0 0 * * * hangzhouwan-business /usr/local/bin/bridge-ctl stats --json \
  > /data/hangzhouwan/bridge/stats/stats-$(date -u +\%Y\%m\%d).jsonl
```

### 2) 对 events JSONL 做离线聚合
```bash
# 今日过桥总数
wc -l /data/hangzhouwan/bridge/logs/bridge/crossings-$(date -u +%Y%m%d).jsonl

# 按方向分桶
jq -r '.direction' /data/hangzhouwan/bridge/logs/bridge/crossings-*.jsonl | sort | uniq -c

# 按 MMSI 排序
jq -r '.mmsi' /data/hangzhouwan/bridge/logs/bridge/crossings-*.jsonl | sort | uniq -c | sort -rn | head -10
```

## 实际样本 (v0.2.0 部署 1h54m)

```
events_total = 6     by_bridge: {north: 6, south: 0}
uptime_s     = 6840  by_direction: {upstream: 5, downstream: 1}
records_seen = 288565  (raw AIS received from broker)

top_ships:
  414402160  count=2   (同一艘船 1h 内往返过桥)
  413267250  count=1
  413438460  count=1
  413621270  count=1
  414402810  count=1

hourly:
  2026081203  1
  2026081204  3
  2026081205  2
```

事件船只全部为 `upAIS/dtu_shui_yu` topic (JSON 格式)，
但因 hifleet 的船名为 UTF-8 中文 (e.g. "沪环货205")，本 MQTT payload 中 ship_name 字段在我们的解析后为空字符串 — 后续版本可改进 hifleet JSON 字段映射。
