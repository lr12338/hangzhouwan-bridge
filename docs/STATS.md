# 事件统计参考 (STATS)

`bridge-ctl stats` 与 control socket `stats` 命令返回的字段含义。

## stats snapshot 字段

```json
{
  "schema_version": 1,
  "uptime_s": 3600,
  "events_total": 1234,
  "events_recent_kept": 200,
  "by_bridge": {"north": 700, "south": 534},
  "by_direction": {"upstream": 612, "downstream": 622},
  "by_bridge_direction": {
    "north/upstream": 351, "north/downstream": 349,
    "south/upstream": 261, "south/downstream": 273
  },
  "hourly": [{"bucket": "2026081200", "count": 12}, ...],
  "top_ships": [{"mmsi": "412345678", "name": "...", "count": 8}, ...],
  "tracked_mmsi": 421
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

## events today (health)

`bridge-ctl health` 与 socket `health` 返回 `events_today`：按 UTC 当天日期前缀聚合的 `hourly` 桶总和。

## 典型查询

### 最近 1 小时过桥数
```bash
bridge-ctl stats --json | jq '.hourly | map(.count) | add'
# 或更精细：
bridge-ctl stats --json | jq '[.hourly[] | select(.bucket >= "2026081211")] | map(.count) | add'
```

### 北桥 / 南桥流量对比
```bash
bridge-ctl stats --json | jq '.by_bridge'
# {"north": 700, "south": 534}
```

### Top 10 高频过桥船
```bash
bridge-ctl stats --json | jq '.top_ships[:10]'
```

### 24 小时按时段分布
```bash
bridge-ctl stats --json | jq '.hourly'
# [{"bucket":"2026081200","count":12}, ...]
```

### 单船历史
```bash
bridge-ctl inspect 412345678
bridge-ctl inspect 412345678 --json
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
- store 写入阻塞（检查磁盘 / journalctl）
- 或控制面 stats 与 service 跨进程 (但本设计是单进程，不会发生)

## 内存边界

- `hourly` 桶：最多 24
- `top_ships`：最多 100 (满后 LRU 淘汰)
- `recent events`：最多 200 (用于 `events` / `inspect` 命令)
- 每 MMSI 事件索引：最多 50

正常情况下，stats 内存 < 1 MB。超过则说明某个 MMSI 异常刷数据 — 用 `inspect` 排查。

## 持久化建议 (当前不实现)

如果需要历史 > 24h 的统计或更深的 top_ships，建议二选一：
1. **每日 cron 抓 stats 落盘**：
   ```bash
   bridge-ctl stats --json > /data/hangzhouwan/bridge/stats/stats-$(date -u +%Y%m%d).jsonl
   ```
2. **对 events JSONL 做离线聚合**：
   ```bash
   jq -r '"\(.bridge) \(.direction)"' crossings-*.jsonl | sort | uniq -c
   ```
