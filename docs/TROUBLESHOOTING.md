# 故障排查 (TROUBLESHOOTING)

## 1. 服务起不来 (`bridge-ctl start` 失败)

```bash
# 看详细错误
sudo systemctl status hangzhouwan-bridge.service
journalctl -u hangzhouwan-bridge -n 50 --no-pager
```

**常见原因**：
- 配置文件不存在 → `bridge-ctl preflight` 查
- 凭证错误 → 检查 `/etc/hangzhouwan/bridge.env` 权限 0640 且含正确 BRIDGE_MQTT_*
- `/run/hangzhouwan` 不可写 → 确认 systemd `RuntimeDirectory=hangzhouwan` 生效
- Python venv 缺失 → 重跑 `pip install -r requirements.lock`

## 2. control socket 不通

```bash
ls -la /run/hangzhouwan/bridge.sock
# 正常：srw-rw---- hangzhouwan-business hangzhouwan ...
```

- 文件不存在 → 服务没启动；`journalctl -u hangzhouwan-bridge -n 30` 看启动错误
- 文件存在但权限错 → 改 `umask` 或 `chmod 0660`；同时 chgrp hangzhouwan
- 文件存在但命令无响应 → 进程僵死但 socket 未清理；`systemctl restart` 即可

## 3. MQTT 一直断开

`bridge-ctl health` 中 `mqtt_connected=false`。

```bash
# 看 reconnect 计数和错误
journalctl -u hangzhouwan-bridge | grep -E "MQTT|connect"
```

可能原因：
- broker 端 IP 白名单 (生产环境常见)
- 凭证过期
- 网络抖动：service 已内置重连 (默认 5s)，无需介入
- 防火墙：`python3 -c "import socket; s=socket.create_connection(('iot.hifleet.com',1883),timeout=3); s.close()"`

## 4. 磁盘满

`bridge-ctl health` 中 `status=DEGRADED` (但不退出)，日志 `alerts write failed (disk full?)`。

- 清理：`find /data/hangzhouwan/bridge/logs/ -name "*.jsonl" -mtime +90 -delete`
- 检查 journald 占用：`journalctl --disk-usage`
- 容量预估见 [RUNBOOK.md](RUNBOOK.md) 容量章节

## 5. events JSONL 不增长

```bash
ls -la /data/hangzhouwan/bridge/logs/bridge/
wc -l /data/hangzhouwan/bridge/logs/bridge/crossings-$(date -u +%Y%m%d).jsonl
```

- 0 行 + 进程在跑 + `records_seen > 0` → 算法侧无事件；检查船是否真的过桥或调参 (`min_crossing_interval_sec`, `min_displacement_m`)
- 0 行 + `records_seen = 0` → MQTT 没数据；回到 case 3
- 文件名不是今天的 → UTC 跨天了；正常

## 6. stats 异常

```bash
bridge-ctl stats --json | jq .
```

- `by_bridge` 总和 ≠ `events_total` → 早期版本 bug，重启即可
- `hourly` 老于 1 小时 → 时区错；确认 `bridge.yaml` 中 `storage.rotation_tz`
- `top_ships` 全是同一艘 → 该船异常频繁过桥，可用 `inspect MMSI` 看时间分布

## 7. JSONL 解析失败 (下游消费报错)

```bash
python3 -c "
import json
with open('/data/hangzhouwan/bridge/logs/bridge/crossings-$(date -u +%Y%m%d).jsonl') as f:
    for i, line in enumerate(f, 1):
        try: json.loads(line)
        except Exception as e: print(f'line {i}: {e}')
"
```

如果出错：
- 进程被 kill -9 中断写入 → 文件末尾可能残缺；用 `jq -c .` 过滤掉
- 升级过程中 schema 变更 → 见 schema_version 字段

## 8. systemd OOM Kill

`journalctl -u hangzhouwan-bridge | grep -i oom`

- 默认 `MemoryMax=256M`，可临时放宽：
  ```ini
  MemoryMax=512M
  ```
- 长期方案：检查 `tracked_mmsi` 是否膨胀 (stats 内存边界见 [STATS.md](STATS.md))，或拆分南北桥到两个实例

## 9. daemon 启停日志高频 "signal received"

正常 — systemd `Restart=on-failure` 在崩溃时重启。每次启动都会先打 `daemon start`。
非正常：连续几分钟内多次重启 → `journalctl -u hangzhouwan-bridge --since "10 minutes ago" | grep "service start" | wc -l`

## 10. 升级到新版本后 service 启动失败

```bash
# 1) 看错
journalctl -u hangzhouwan-bridge -n 30

# 2) 回滚
sudo systemctl stop hangzhouwan-bridge.service
sudo ln -sfn /opt/hangzhouwan-bridge/releases/<prev> /opt/hangzhouwan-bridge/current
sudo systemctl start hangzhouwan-bridge.service
```

## 11. 性能调优参考

| 现象 | 调整 |
|---|---|
| 误报太多 | 加大 `gate.min_displacement_m` (如 50)、`gate.min_crossing_interval_sec` (如 60) |
| 漏报 | 缩小 `gate.half_width_m` (如 400)、`gate.range_along_axis_m` (如 1200) |
| 内存过高 | 调小 `daemon.stats_log_interval_sec` (不重要) — stats 本身有界；通常是 journald 满 |
| CPU 高 | 检查 `tracks_mmsi` 是否过多 (远海船舶进来又出去) — 调小 `gate.range_along_axis_m` |

调参后 `bridge-ctl reload` 标记，下一轮循环读取 (目前需 restart 真正生效)。
