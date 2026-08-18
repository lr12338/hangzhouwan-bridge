# 日常运维手册 (RUNBOOK)

`hangzhouwan-bridge` 在 `bm1684` 上的运维速查与日常检查流程。

📦 项目: <https://github.com/lr12338/hangzhouwan-bridge>
📍 安装: `/opt/hangzhouwan-bridge/current` (symlink → releases/<version>)
🔧 CLI: `bridge-ctl` (软链 → `/opt/hangzhouwan-bridge/current/bin/bridge-ctl`)
🩺 Socket: `/run/hangzhouwan/bridge.sock`
📂 数据: `/data/hangzhouwan/bridge/logs/bridge/` + `/data/hangzhouwan/bridge/captures/`
📚 架构: [ARCHITECTURE.md](ARCHITECTURE.md) | 部署: [DEPLOY.md](DEPLOY.md) | 故障: [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

---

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

---

## 日常检查清单 (Daily Checklist)

每天（或交接班时）按以下顺序检查，确认系统健康。

### 1. 服务状态 (30 秒)

```bash
bridge-ctl status
```

**验收标准：**
- `active: active`
- `enabled: enabled`
- `health: HEALTHY`
- `mqtt_connected=True`
- `records_seen` > 0 且与上次检查相比有增长

### 2. AIS 数据流 (30 秒)

```bash
bridge-ctl health
```

确认：
- `mqtt_connected = True`
- `records_seen` 持续增长（正常 ~25-40 条/s）
- `mqtt_dropped = 0`（或极少量）
- `mqtt_decoded / mqtt_received` 比例 > 70%（解码率）

**快速增长验证：**
```bash
bridge-ctl health | grep records_seen; sleep 15; bridge-ctl health | grep records_seen
```
两次值必须有明显差异（>300）。

### 3. 穿桥事件 (1 分钟)

```bash
bridge-ctl events -n 20
bridge-ctl stats
```

确认：
- 有近期事件（视实际通航情况；0 事件不一定是故障）
- `by_bridge` 中 north/south 分布合理
- `by_direction` upstream/downstream 正确
- `top_ships` 无异常高频重复 MMSI

**检查事件 JSONL 文件：**
```bash
ls -la /data/hangzhouwan/bridge/logs/bridge/
wc -l /data/hangzhouwan/bridge/logs/bridge/crossings-$(date -u +%Y%m%d).jsonl
```

### 4. 趋近预警与抓拍 (1 分钟)

```bash
bridge-ctl approach -n 20
bridge-ctl capture
```

确认：
- `approach_total` 与 `events` 数量大致对应（每个穿桥应先有一个 approach）
- capture `armed_total` ≥ approach 数（ARM 成功）
- `failed_total = 0`（或极少）
- `dropped_total = 0`（队列未溢出）
- `worker_alive = True`
- `socket_available = True`

### 5. 抓拍图片 (1 分钟)

```bash
find /data/hangzhouwan/bridge/captures/ready -maxdepth 1 -type f -name '*.jpg' \
  -printf '%TY-%Tm-%Td %TH:%TM  %p\n' | sort | tail -10
```

确认：
- 有近期 JPEG（与 approach/crossing 时间对应）
- 各子目录：`find /data/hangzhouwan/bridge/captures/{ready,pending,failed} -type f | wc -l`
- `failed/` 不应有大量积压

### 6. 共享运行时目录 (30 秒)

```bash
stat -c '%U:%G %a %n' /run/hangzhouwan
ls -la /run/hangzhouwan/
```

**必须满足：**
- `root:hangzhouwan 770 /run/hangzhouwan`
- 4 个 socket 存在：`bridge.sock`、`bridge-capture.sock`、`business.sock`、`video-health.sock`

**如果权限不对：** 见 [TROUBLESHOOTING §14](TROUBLESHOOTING.md#14-runhangzhouwan-权限被改--video-healthsock-创建失败-历史事故)

### 7. 全部服务 (30 秒)

```bash
for s in hangzhouwan-video hangzhouwan-business hangzhouwan-bridge hangzhouwan-bridge-capture; do
  printf "%-32s %s\n" "$s" "$(systemctl is-active $s)"
done
```

全部必须 `active`。bridge 重启不得影响 video/business。

### 8. 磁盘与内存 (30 秒)

```bash
df -h / /data
systemctl show -p MemoryCurrent hangzhouwan-bridge.service
systemctl show -p NRestarts hangzhouwan-bridge.service
```

确认：
- `/data` 使用率 < 80%
- `MemoryCurrent` < 256MB（MemoryMax 限制）
- `NRestarts = 0`（或仅因部署重启）

### 9. 日志异常 (1 分钟)

```bash
journalctl -u hangzhouwan-bridge -n 200 --no-pager | grep -iE 'error|warn|exception|traceback|fail'
```

正常情况下应无输出或有少量 warning（如 capture socket 短暂不可用）。

---

## 服务控制

```bash
# systemctl (原生命令)
sudo systemctl start   hangzhouwan-bridge.service
sudo systemctl stop    hangzhouwan-bridge.service
sudo systemctl restart hangzhouwan-bridge.service
sudo systemctl enable  hangzhouwan-bridge.service
sudo systemctl is-active hangzhouwan-bridge.service
```

`bridge-ctl` 封装（查状态无需 sudo；启停仍需 sudo）：

```bash
sudo bridge-ctl start|stop|restart|enable|disable
```

> **安全红线：** 禁止 `sudo systemctl restart hangzhouwan.target`（会连带重启 video/business）。
> 只允许 `sudo systemctl restart hangzhouwan-bridge.service`。

## 状态 / 健康

```bash
bridge-ctl status          # systemd active + 关键计数
bridge-ctl health          # HEALTHY/DEGRADED/FAILED + mqtt/records
bridge-ctl health --json   # JSON 格式
```

## 生产健康分级

- `HEALTHY` - service active + MQTT connected + records_seen 持续增长 + bridge.sock 正常 +
  CrossingDetector 正常 + capture trigger 配置与 socket 匹配，无持续异常。
- `DEGRADED` - MQTT 暂时断连但服务仍活；或 capture socket 不可用但 AIS/Crossing 正常；
  或磁盘接近阈值。**capture 服务故障只体现为 capture 子系统 DEGRADED，不得使整个 Bridge 变 FAILED。**
- `FAILED` - daemon 退出 / MQTT 长期无数据 / control socket 不可访问 / 事件目录不可写。
- `STARTING` - 启动 < 30s 还未确认 MQTT 连接。

> 不得因为 0 Approach / 0 Crossing 判系统故障；判断依据是 AIS 是否持续进入、
> 状态机是否正常跟踪、真实船是否满足门限。

## 统计查询

```bash
bridge-ctl stats           # 表格输出
bridge-ctl stats --json    # JSON 格式
```

输出包括：events_total / events_today / by_bridge / by_direction / by_bridge_direction /
top_ships / hourly 桶。

## 穿桥事件查询

```bash
bridge-ctl events -n 20                           # 最近 20 条
bridge-ctl events -n 50 --bridge north            # 仅北桥
bridge-ctl events -n 50 --direction upstream      # 仅上行
bridge-ctl events --json                          # JSON 格式
bridge-ctl inspect 413621270                      # 查单船历史
```

## 趋近预警查询

```bash
bridge-ctl approach -n 20      # 最近 20 条趋近/ARM 事件
bridge-ctl approach --json     # JSON 格式
```

输出字段：time_utc / bridge / dir / mmsi / name / dist_m / eta_s / state

## 抓拍触发状态

```bash
bridge-ctl capture             # 抓拍触发子系统状态
bridge-ctl capture --json      # JSON 格式
```

输出字段：enabled / socket_path / socket_available / worker_alive /
armed_total(成功) / failed_total(失败) / dropped_total(丢弃) / pending_keys / queue

## 抓拍图片检查

```bash
# ready 目录最新图片
find /data/hangzhouwan/bridge/captures/ready -maxdepth 1 -type f -name '*.jpg' \
  -printf '%TY-%Tm-%Td %TH:%TM  %s  %p\n' | sort | tail -20

# 各状态目录文件数
for d in ready pending failed diagnostics raw; do
  printf "%-12s %s\n" "$d" "$(find /data/hangzhouwan/bridge/captures/$d -type f 2>/dev/null | wc -l)"
done
```

> **注意：** JPEG 文件名中的时间戳可能显示 `19700124...`（capture app 外部缺陷，
> 见 [TROUBLESHOOTING §16](TROUBLESHOOTING.md#16-capture_timestamp_blocker-capture-app-文件名-1970)）。
> 以文件系统 mtime 为准。

## 日志

```bash
# Bridge 日志
journalctl -u hangzhouwan-bridge -n 200          # 最近 200 行
journalctl -u hangzhouwan-bridge -f              # 实时跟随
journalctl -u hangzhouwan-bridge --since "1 hour ago"

# Capture 日志
journalctl -u hangzhouwan-bridge-capture -n 100

# 快捷命令
bridge-ctl logs -n 200
bridge-ctl logs -f
```

## Socket 检查

```bash
ls -la /run/hangzhouwan/
stat -c '%U:%G %a %n' /run/hangzhouwan
```

期望：
```
root:hangzhouwan 770 /run/hangzhouwan
srw-rw---- ... bridge.sock            (hangzhouwan-business)
srw-rw---- ... bridge-capture.sock    (hangzhouwan-video)
srw-rw---- ... business.sock          (hangzhouwan-business)
srw-rw---- ... video-health.sock      (hangzhouwan-video)
```

## 磁盘检查

```bash
df -h / /data
```

清理旧日志（>90 天）：
```bash
find /data/hangzhouwan/bridge/logs/ -name "*.jsonl" -mtime +90 -delete
```

## 预检

```bash
bridge-ctl preflight
```

检查：配置文件可加载 / broker TCP 可达 / 输出目录可写 / socket 目录存在。

## raw_capture 部署 (v0.6+)

> ARM 接受时用 ffmpeg 重拉 RTSP 一帧到 `captures/raw/{...}_raw.png`（原始参考轨，不进 ready/）。
> 详见 [CAPTURE_QUALITY.md](CAPTURE_QUALITY.md) §4 (raw_capture 并行参考轨)。
> **operator 注意**: 所有 `tools/release/*raw_capture*.sh` 在 dev box (`/data/hangzhouwan-bridge`) 跑；不在 release 内（runtime 只装 bridge_crossing/）。

### 0) 部署前 (只读自检)

```bash
cd /data/hangzhouwan-bridge

# 1) release + symlink + service readiness
./tools/release/preflight_raw_capture.sh

# 2) ffmpeg rtsp:// protocol 支持探测 (生产镜像常缺)
./tools/release/check_ffmpeg_rtsp.sh
# 期望:
#   ok=2+ warn=0-3 fail=0
#   PROBE PASS → 可继续
#   PROBE WARN → live ARM smoke 不可用但 fixture OK；先修 ffmpeg (apt pin / libavformat / gstreamer)
#   PROBE FAIL → 缺 ffmpeg；先装
```

### 1) 部署 (激活 + restart)

```bash
cd /data/hangzhouwan-bridge
./tools/release/deploy_raw_capture.sh
# 默认激活 v0.6-raw-capture-c5fef43 + restart hangzhouwan-bridge + 等 health=HEALTHY
# 不翻 raw_capture.enabled (operator 手动做下一步)
```

### 2) 启用 (operator 手动)

```bash
# 在 /etc/hangzhouwan/bridge.yaml 加 raw_capture 段并翻 enabled=true
sudo tee -a /etc/hangzhouwan/bridge.yaml >/dev/null <<'YAML'
raw_capture:
  enabled: true
  output_format: png
  jpeg_quality: 95
  timeout_sec: 5.0
  queue_size: 8
  north_url_env: CAPTURE_NORTH_URL
  south_url_env: CAPTURE_SOUTH_URL
YAML
sudo systemctl restart hangzhouwan-bridge
bridge-ctl health
# 期望: status=HEALTHY + 含 raw_capture 字段
```

### 3) 验证 (部署后 gate 审计)

```bash
cd /data/hangzhouwan-bridge
./tools/release/verify_deploy.sh
# 期望:
#   ok=6-8 warn=0-2 fail=0
#   8 段: current symlink / C++ symlink (Excludes) / service / health / capture --json / bridge.yaml / captures/raw/ / (可选 pytest)
# 看 raw_capture_total / success / failed 三个计数

# 等真实 ARM 触发后 (或人工 trigger)
bridge-ctl capture --json | grep raw_capture_total
# 期望: raw_capture_total >= 1 (live) 或 0 (fixture only)
ls -lt /data/hangzhouwan/bridge/captures/raw/ | head -5
```

### 4) 关闭 / 回滚

```bash
# (a) 关闭 raw_capture 模块: 翻 enabled=false
sudo sed -i 's/^  enabled: true$/  enabled: false/' /etc/hangzhouwan/bridge.yaml
sudo systemctl restart hangzhouwan-bridge

# (b) 回滚 release 到 v0.5
sudo tools/release/activate_release.sh /opt/hangzhouwan-bridge/releases/v0.5-capture-rejects-2f04520
sudo systemctl restart hangzhouwan-bridge
bridge-ctl health
# 期望: status=HEALTHY；capture RPC 不含 raw_capture_* 字段（v0.5 无此模块）
```

### 5) 故障排查速查

| 症状 | 排查命令 | 修复 |
|---|---|---|
| `bridge-ctl capture --json` 无 `raw_capture_*` 字段 | `./tools/release/preflight_raw_capture.sh` | active release 不是 v0.6+；跑 deploy_raw_capture.sh |
| raw_capture_failed 单调递增 | `./tools/release/check_ffmpeg_rtsp.sh` | ffmpeg 缺 rtsp://；修 ffmpeg (apt pin / libavformat / gstreamer) |
| captures/raw/ 空 | `bridge-ctl events -n 5` 看有无 ARM | 无 ARM 触发；用 `bridge-ctl approach` 制造 fake event (调试用) |
| `raw_capture: cannot create` warning | `ls -ld /data/hangzhouwan/bridge/captures` | capture_dir 不可写；改 `raw_capture.capture_dir` 或修目录权限 |
| health 不含 `raw_capture` 字段 | `grep -A1 raw_capture /etc/hangzhouwan/bridge.yaml` | bridge.yaml 无 raw_capture 段；按上面 §2 加段 |

## 回滚

```bash
# 查看当前/上一个版本
readlink -f /opt/hangzhouwan-bridge/current
readlink -f /opt/hangzhouwan-bridge/previous

# 回滚到上一个版本（legacy release 用 --force）
sudo tools/release/activate_release.sh --force /opt/hangzhouwan-bridge/previous
sudo systemctl restart hangzhouwan-bridge.service
bridge-ctl health
```

## 版本信息

```bash
bridge-ctl version
cat /opt/hangzhouwan-bridge/current/VERSION
```
