# 日常运维手册 (RUNBOOK)

## 服务控制

```bash
# 启动 / 停止 / 重启
sudo systemctl start   hangzhouwan-bridge.service
sudo systemctl stop    hangzhouwan-bridge.service
sudo systemctl restart hangzhouwan-bridge.service

# 开机自启
sudo systemctl enable  hangzhouwan-bridge.service
sudo systemctl disable hangzhouwan-bridge.service

# 当前状态
sudo systemctl is-active hangzhouwan-bridge.service
sudo systemctl is-enabled hangzhouwan-bridge.service
```

`bridge-ctl` 是友好的封装：

```bash
sudo -u hangzhouwan-business /opt/hangzhouwan-bridge/current/bin/bridge-ctl {start|stop|restart|enable|disable}
```

## 状态 / 健康

```bash
# 一行看状态 + 关键计数
sudo -u hangzhouwan-business bridge-ctl status

# 详细健康 (HEALTHY/DEGRADED/FAILED)
sudo -u hangzhouwan-business bridge-ctl health
sudo -u hangzhouwan-business bridge-ctl health --json
```

返回值：
- `HEALTHY` — MQTT 已连接，事件正常
- `DEGRADED` — MQTT 断开或磁盘满；服务不退出，会自愈
- `FAILED` — 长期异常，需介入 (连续 5 分钟无数据且 source 报错)
- `STARTING` — 启动 < 30s 还未确认 MQTT

## 统计查询

```bash
# 表格输出
bridge-ctl stats
# 字段：events_total / by_bridge / by_direction / by_bridge_direction / hourly[24] / top_ships[10]

# JSON 给下游消费
bridge-ctl stats --json | jq '.by_bridge, .by_direction, .top_ships[:3]'
```

详见 [STATS.md](STATS.md)。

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

## 日志

```bash
# 最近 200 行
journalctl -u hangzhouwan-bridge -n 200 --no-pager

# 实时跟踪
journalctl -u hangzhouwan-bridge -f

# 仅错误级别
journalctl -u hangzhouwan-bridge -p err -f

# 按时间范围
journalctl -u hangzhouwan-bridge --since "1 hour ago"
```

封装：`bridge-ctl logs [-n 200] [-f]`

## 配置热重载

```bash
# 1) 修改 /etc/hangzhouwan/bridge.yaml
sudo vim /etc/hangzhouwan/bridge.yaml

# 2) 触发 reload (不重连 MQTT)
bridge-ctl reload
# 或
sudo systemctl reload hangzhouwan-bridge.service    # 若 unit 配置了 ExecReload
```

注意：当前 `daemon.py` 的 reload 仅标记 `_reload_event` 并在下一轮日志输出，不会重读 yaml。下个版本实现真正热重载；现阶段用 `systemctl restart` 即可。

## 启动前自检

```bash
bridge-ctl preflight
```

逐项检查：
1. config 文件存在且可解析
2. env 变量注入
3. broker TCP 可达
4. output_dir 可写
5. control socket 目录存在 (缺失会在启动时创建)

## 数据文件

| 路径 | 说明 | 滚动 |
|---|---|---|
| `/data/hangzhouwan/bridge/logs/bridge/crossings-{date}.jsonl` | 过桥事件 | UTC 日 |
| `/data/hangzhouwan/bridge/logs/bridge/alerts-{date}.jsonl` | 告警 (含 crossing) | UTC 日 |
| `/data/hangzhouwan/bridge/logs/bridge/crossings.schema.json` | JSON Schema | 一次性 |
| `/run/hangzhouwan/bridge.sock` | 控制 socket | 临时 |
| `journalctl -u hangzhouwan-bridge` | 运行日志 | journald 管理 |

## 容量预估

- 假设每 30s 一艘船过桥，每天 ~3000 条事件
- 每条 ~500 字节 → 1.5 MB/天
- 30 天 → 45 MB
- alerts 与 events 同等量级
- journald 上限 50MB (与现有配置一致)
- 总磁盘占用 < 200MB / 月

## 备份与归档

```bash
# 打包昨日数据
DATE=$(date -u -d "yesterday" +%Y%m%d)
tar czf /backup/bridge-${DATE}.tar.gz /data/hangzhouwan/bridge/logs/bridge/crossings-${DATE}.jsonl \
                                       /data/hangzhouwan/bridge/logs/bridge/alerts-${DATE}.jsonl

# 清理 90 天前数据 (慎用)
find /data/hangzhouwan/bridge/logs/bridge/ -name "*.jsonl" -mtime +90 -delete
```

## 服务在 hangzhouwan.target 里的角色

`hangzhouwan-bridge.service` 声明 `PartOf=hangzhouwan.target` 与 `WantedBy=hangzhouwan.target`。
`sudo systemctl start hangzhouwan.target` 会拉起本服务；`stop hangzhouwan.target` 会一并停。
