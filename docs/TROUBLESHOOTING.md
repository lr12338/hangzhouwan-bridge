# 故障排查 (TROUBLESHOOTING)

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>

## 1. 服务起不来 (`systemctl start` 失败)

```bash
sudo systemctl status hangzhouwan-bridge.service
journalctl -u hangzhouwan-bridge -n 50 --no-pager
```

**常见原因**：
- 配置文件不存在 → `bridge-ctl preflight` 查
- 凭证错误 → 检查 `/etc/hangzhouwan/bridge.env` 权限 0640 且含正确 BRIDGE_MQTT_*
- bridge.yaml 权限错 → `chown root:hangzhouwan /etc/hangzhouwan/bridge.yaml`
- `/run/hangzhouwan` 不可写 → 确认 systemd `RuntimeDirectory=hangzhouwan` 生效
- Python venv 缺失 → 重跑 `pip install -r requirements.lock`
- venv 缺 pip (Python 3.8) → 见 [DEPLOY.md §6](DEPLOY.md#6-python-38-特殊处理)
- `int() '0o660'` 错误 → 已是历史问题 (v0.2.0+ 修复)

## 2. control socket 不通

```bash
ls -la /run/hangzhouwan/bridge.sock
# 正常：srw-rw---- hangzhouwan-business hangzhouwan ...
```

- 文件不存在 → 服务没启动；`journalctl -u hangzhouwan-bridge -n 30` 看启动错误
- 文件存在但权限错 → `sudo chmod 0660 /run/hangzhouwan/bridge.sock; sudo chgrp hangzhouwan /run/hangzhouwan/bridge.sock`
- 文件存在但命令无响应 → 进程僵死但 socket 未清理；`systemctl restart` 即可
- `bridge-ctl` 在 linaro 跑 → 加 `sudo` 或加用户到 hangzhouwan 组

## 3. MQTT 一直断开 (`mqtt_connected=false`)

```bash
# 看 reconnect 计数和错误
journalctl -u hangzhouwan-bridge | grep -E "MQTT|connect|reason_code"
```

可能原因：
- broker 端 IP 白名单 (生产环境常见)
- 凭证过期 / 错
- 网络抖动：service 已内置重连 (默认 5s)，无需介入
- 防火墙：`python3 -c "import socket; s=socket.create_connection(('iot.hifleet.com',1883),timeout=3); s.close()"`
- `reason_code=5 (Not authorized)` → 凭证无效；试 `mqtt_hyw` 等

## 4. 磁盘满

`bridge-ctl health` 中 `status=DEGRADED` (但不退出)，日志 `alerts write failed (disk full?)`。

- 清理：`find /data/hangzhouwan/bridge/logs/ -name "*.jsonl" -mtime +90 -delete`
- 检查 journald 占用：`journalctl --disk-usage`
- 容量预估：~3 事件/小时 → 1.5MB/天 → 200MB/月 (含 journald)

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
- `ship_name` 全空 → 当前 broker 推 AIVDM 不带船名；改 broker 端或接受现状（见 [MQTT_FORMATS.md](MQTT_FORMATS.md)）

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
| CPU 高 | 检查 `tracked_mmsi` 是否过多 (远海船舶进来又出去) — 调小 `gate.range_along_axis_m` |

调参后需 `systemctl restart` 生效（v0.2.0 暂未实现热重载 yaml）。

## 12. linaro 跑 `bridge-ctl logs` 报 "Operation not supported"

linaro 用户不在 `systemd-journal` 组，无法读 journal。两种解法：

```bash
# 方案 1: 加到 journal 组
sudo usermod -aG systemd-journal linaro
# 重新登录生效

# 方案 2: 直接用 sudo
sudo journalctl -u hangzhouwan-bridge -f

# 方案 3: 用桥-ctl 自己的 logs 命令 (也需要组权限)
sudo bridge-ctl logs -f
```

## 13. 部署期常见错误 (与运行时分离)

| 错误 | 原因 | 解决 |
|---|---|---|
| `drwx------` 目录 | `cp -r` 沿用源目录 mode | `sudo chmod -R a+rX /opt/hangzhouwan-bridge/releases/v0.2.0` |
| `ensurepip` 失败 | Python 3.8 缺 ensurepip | 见 [DEPLOY.md §6](DEPLOY.md#6-python-38-特殊处理) |
| `pip ReadTimeoutError` | pypi 网络抖动 | `pip install --timeout 120 ...` |
| `int() '0o660'` | YAML 八进制为字符串 | 已在 v0.2.0+ 修复 |
| `bridge-ctl: No such file` | sh 包装器路径错 | 见 [DEPLOY.md §13](DEPLOY.md#13-常见部署期错误速查) |
| `Unit hangzhouwan-bridge.service not found` | 单元没装 | `sudo cp systemd/*.service /etc/systemd/system/` |

## 14. /run/hangzhouwan 权限被改 / video-health.sock 创建失败 (历史事故)

现象：video 服务报无法创建 `video-health.sock`，`ls -la /run/hangzhouwan` 显示
`hangzhouwan-business:hangzhouwan 0750` 而非 `root:hangzhouwan 0770`。

根因：`hangzhouwan-bridge.service` 曾声明 `RuntimeDirectory=hangzhouwan` +
`RuntimeDirectoryMode=0750`，systemd 在 bridge 每次启动时把共享目录重建为
bridge 用户所有 0750，video (group hangzhouwan) 失去写权限。

修复：bridge.service **不得**声明 RuntimeDirectory；共享目录由
`/etc/tmpfiles.d/hangzhouwan.conf` (root:hangzhouwan 0770) 统一管理。
回归测试 `tests/test_systemd_unit.py` 防止重新加回。

```bash
stat -c '%U:%G %a %n' /run/hangzhouwan   # 必须 root:hangzhouwan 770
# 修复 tmpfiles
sudo systemd-tmpfiles --create /etc/tmpfiles.d/hangzhouwan.conf
```

## 15. capture 触发子系统故障不得拖垮 AIS

设计不变式：capture app 不可达时，AIS / Crossing / MQTT 必须继续运行，
仅 capture 子系统计数 `failed_total`。

- `CaptureTriggerClient.on_approach` 异步入队 (有界队列 + 单 worker)，绝不阻塞 AIS 主循环。
- 队列满 -> 丢弃并计 `dropped_total`。
- 验证：`bridge-ctl capture` 看 `failed_total` / `dropped_total`；
  `bridge-ctl health` 的 `status` 仍为 HEALTHY (capture 故障不降级整体状态)。
- 故障注入测试：`sudo systemctl stop hangzhouwan-bridge-capture.service` 后
  bridge 应保持 active + MQTT connected + records_seen 继续增长。

## 16. CAPTURE_TIMESTAMP_BLOCKER (capture app 文件名 1970)

现象：`/data/hangzhouwan/bridge/captures/ready/` 下的 JPEG 文件名含
`19700124...` 之类 1970 epoch 时间戳 (如 `north_413338340_19700124015244_*.jpg`)，
但文件系统 mtime 正常。

根因：外部 `bridge_capture_app` (C++) 内部时间戳计算错误，**非本仓库问题**。
本仓库不跨仓库修改 capture 源码。

处理：
- 记录为 BLOCKER，提供证据 (文件名 + mtime 对比)。
- 以文件系统 mtime (`stat -c %y`) 作为真实抓拍时刻，关联 Approach trigger_ts 与 Crossing nav_hole_ts。
- 时间线断言：Approach trigger_ts < Capture mtime < Crossing nav_hole_ts (符合当前策略)。
