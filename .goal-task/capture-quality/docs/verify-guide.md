# Gate 6 用户自助验证指南

> 5/6 gates 已实测通过。Gate 6 (真流量抓拍) 验证需要等下次 ship approach 事件；
> 本指南列出**所有可自助检查的入口**，让运维在事件发生后 5 分钟内完成 Gate 6 验证。

## 0. 一屏速查 (Quick Check Cheat Sheet)

**粘贴 3 行命令即可知 Gate 6 状态：**

```bash
# 1. 激活 release 状态
readlink /opt/hangzhouwan/current && bridge-ctl health | head -7

# 2. 抓拍子系统状态
bridge-ctl capture

# 3. Gate 6 验证
bash /data/hangzhouwan-bridge/.goal-task/capture-quality/scripts/verify_gate6.sh
```

**期望输出**（在 ship approach 自然事件发生前）：

```
/data/hangzhouwan/releases/v5.1-capture-quality-4a25582
status        = HEALTHY
uptime        = <秒数>
version       = 0.3.0
mqtt_connected= True
records_seen  = <持续增长>
events_today  = 0
events_total  = 0

enabled            = True
socket_available   = True
worker_alive       = True
armed_total(成功)  = 0
failed_total(失败) = 0
dropped_total(丢弃)= 0

=== Gate 6 验证 ===
激活时间: <激活时间戳>
当前时间: <当前时间>
等待中: 激活后尚无新 north 抓拍
   最近 capture 文件: <激活前最后一次抓拍>
```

**关键判定**：
- `records_seen` 持续增长 = AIS 数据流通 ✅
- `armed_total > 0` = 已有 ship 进入 1.5km 触发 ARM
- `verify_gate6.sh` 输出 "VERIFIED" = Gate 6 通过
- `failed_total > 0` 或 `dropped_total > 0` = 抓拍端异常，需查 `journalctl -u hangzhouwan.target`

## 1. 入口汇总

> 5/6 gates 已实测通过。Gate 6 (真流量抓拍) 验证需要等下次 ship approach 事件；
> 本指南列出**所有可自助检查的入口**，让运维在事件发生后 5 分钟内完成 Gate 6 验证。

| 类别 | 入口 | 用途 |
|---|---|---|
| **抓拍目录** | `/data/hangzhouwan/bridge/captures/ready/` | 新生成的 `north_<mmsi>_..._fN_box.jpg` |
| **桥端控制 socket** | `/run/hangzhouwan/bridge.sock` | `cmd=health/stats` 查询实时状态 |
| **抓拍端 UDS** | `/run/hangzhouwan/bridge-capture.sock` | 抓拍进程状态 |
| **桥端日志** | `/data/hangzhouwan/bridge/logs/bridge/{crossings,alerts}-YYYYMMDD.jsonl` | 跨越事件 + 告警 |
| **验证脚本** | `.goal-task/capture-quality/scripts/verify_gate6.sh` | 自动化检测新抓拍 |
| **Capture 二进制** | `/opt/hangzhouwan/current/bin/bridge_capture_app` (v5.2+) | cmdline 必须含 F1/F2/F3 flags |
| **Capture systemd unit** | `/etc/systemd/system/hangzhouwan-bridge-capture.service` | ExecStart 含 --min-top-score / --forbidden-region / --min-sharpness |

## 1.5 v5.2 部署修复 (2026-08-17 14:30)

### 背景
v5.1 部署存在 GAP：ctest 26/26 验证 F1/F2/F3 逻辑正确，但 capture 进程 cmdline
缺少 --min-top-score / --forbidden-region / --min-sharpness，导致 414402810
(2026-08-17 14:21) 抓拍出现 3 帧 FALSE POSITIVE (score 0.38-0.39, bbox 在 forbidden 区域)。

### 修复 (v5.2-capture-quality-deploy-8cb9efe)
1. **代码层**: `tools/bridge_capture/bridge_capture_app.cpp` make_bridge_cfg("north")
   写入 capture-quality 全套默认（min_vertical 0.55 + min_sharpness 30 +
   min_top_score 0.7 + roi.forbidden {{0,0.45,0.32,0.85}}）。
2. **systemd unit**: `deploy/systemd/hangzhouwan-bridge-capture.service` ExecStart
   显式加 CLI flags（defense-in-depth，即使代码层默认被改也仍生效）。
3. **CLI 覆盖语义不变**: main() 中 `if (min_X < 0.0f) cfg.north.X = default`
   模式仍允许运维通过 --min-top-score 等 flag 覆盖。

### 验证命令

```bash
# 1. 确认 cmdline 含 F1/F2/F3 flags
CAPTURE_PID=$(pgrep -f bridge_capture_app)
cat /proc $CAPTURE_PID /cmdline | tr '\0' ' ' | grep -E 'min-top-score|forbidden-region|min-sharpness'
# 期望 3 个 flag 都在

# 2. 确认 systemd unit 已更新
systemctl cat hangzhouwan-bridge-capture | grep -E 'min-top-score|forbidden-region|min-sharpness'
# 期望 3 个 flag 都在

# 3. 确认 release 版本
readlink /opt/hangzhouwan/current
# 期望: /data/hangzhouwan/releases/v5.2-capture-quality-deploy-8cb9efe
```

### FP 重演回归
v5.1 的 3 个 FP 帧 (north_414402810_t0_1970012822111*_3f33262f_*.jpg) 保留在
captures/ready/ 作为 evidence。修复后下一个 ship 事件如再次出现类似 bbox + 0.38 score，
应被三个 filter 之一拒绝（不应写入 ready/）。

## 2. 一行检查命令

```bash
bash /data/hangzhouwan-bridge/.goal-task/capture-quality/scripts/verify_gate6.sh
```

输出 3 种情况：
- `等待中: 激活后尚无新 north 抓拍` → 继续等
- `找到 N 个新 north 抓拍 ... Gate 6: VERIFIED` → 已通过
- `Gate 6: 仍有失败项` → 需人工查看 box 坐标

## 3. 桥端 daemon 健康检查

```bash
python3 << 'PYEOF'
import socket, json
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(2)
s.connect('/run/hangzhouwan/bridge.sock')
msg = json.dumps({'cmd':'health'}).encode()
s.sendall(len(msg).to_bytes(4, 'big') + msg)
resp = b''
while True:
    chunk = s.recv(4096)
    if not chunk: break
    resp += chunk
s.close()
d = json.loads(resp[4:])
print(json.dumps(d, indent=2))
PYEOF
```

**关键字段解读**：
- `records_seen` 持续增长 → MQTT 数据流正常
- `events_today` 增长 → 有 ship 过桥
- `approach_total` 增长 → 船进入 1.5km 进近区
- `capture.armed_total` 增长 → ARM 已发到抓拍端
- `capture.failed_total` 增长 → 抓拍端拒绝 (busy/timeout)
- `capture_consecutive_rejects >= 3` → 告警门限 (capture-reliability 沿用)

## 4. captures/ready/ 文件命名规则

```
north_<mmsi>_t<ship_type>_<UTC>_sid8_fN_{orig|box}.jpg
```

字段：
- `north_` = 桥
- `<mmsi>` = 船 MMSI；unknown 表示无 MMSI
- `t<ship_type>` = AIS Type 5 船型；0 = 未知/缺报
- `<UTC>` = YYYYMMDDHHMMSS
- `sid8` = session_id 前 8 字符
- `fN` = f0..f4 (Top-5 候选帧，按 sharpness 加权 score 排序)
- `{orig|box}` = 原始帧 / 带检测框标注帧

## 5. Gate 6 验证清单

每次出现新 `north_*_fN_box.jpg` 时，按以下检查：

| 检查项 | 通过条件 | 检查方法 |
|---|---|---|
| MMSI 不在历史误检白名单 | 排除 413581510 / 413535370 | `ls north_*box.jpg \| grep -E '413581510\|413535370'` 应为空 |
| 文件 size > 100KB | 非空 / 非全黑 | `stat -c %s` |
| box 位置 (nx, ny) | nx >= 0.32 + ny >= 0.55 | 视觉抽检 box.jpg |
| detection score >= 0.7 | best_det->score 不被 F2 reject | ctest 26/26 已验证逻辑 |

**注**：box.jpg 文件**不**包含 score 数值 (仅绘制检测框)。score 验证依赖
ctest 26/26 的逻辑正确性 + bridge daemon capture_consecutive_rejects 统计。

## 6. bridge daemon 日志检查

### crossings (实际过桥事件)
```bash
# 今天的过桥事件
cat /data/hangzhouwan/bridge/logs/bridge/crossings-$(date -u +%Y%m%d).jsonl | tail -5

# 每个事件字段: mmsi / bridge / direction / lon / lat / speed / course / nav_hole_ts_ms
```

### alerts (告警 / ARM 触发记录)
```bash
# 今天的告警
cat /data/hangzhouwan/bridge/logs/bridge/alerts-$(date -u +%Y%m%d).jsonl | tail -10

# 关键 alert kinds:
#   - kind=crossing        -> ship crossing event
#   - kind=approach        -> ship within 1.5km of bridge
#   - kind=capture_reject  -> capture app rejected (>= 3 consecutive -> ERROR log)
```

### capture_consecutive_rejects 告警 (capture-reliability 沿用)
```bash
grep "capture_consec" /data/hangzhouwan/bridge/logs/bridge/alerts-*.jsonl
```

## 7. 抓拍端 systemd 状态

```bash
# capture app 进程
ps -ef | grep bridge_capture_app | grep -v grep

# 当前激活的 release
readlink /opt/hangzhouwan/current
# 应输出: /data/hangzhouwan/releases/v5.1-capture-quality-4a25582

# 抓拍端日志 (systemd journal)
sudo journalctl -u hangzhouwan.target --since "1 hour ago" 2>&1 | tail -30
```

## 8. 已知背景

**历史误检来源** (capture-quality 修复对象)：
- `north_413581510_..._9577279f_f[0-4]_box.jpg` (5 帧连发)
- `north_413581510_..._a4afbefa_f[0-4]_box.jpg` (5 帧连发)
- `north_413535370_..._f0_box.jpg` / `f1_box.jpg` (运动模糊)
- 位置：左下角 (nx < 0.32, ny < 0.55)
- 修复后：F1 forbidden 矩形 (0,0.45,0.32,0.85) + F2 score >= 0.7 + F3 sharpness >= 30

**生产环境状态** (2026-08-17 13:42 激活)：
- 当前 release: v5.1-capture-quality-4a25582
- bridge daemon PID 3121645 健康
- capture 进程 PID 3121646 健康，UDS socket 正常
- 桥端 v0.5-capture-rejects-2f04520 沿用，无代码改动

## 9. 验证完成时

1. 在 captures/ready/ 出现新 north 抓拍
2. 跑 `bash verify_gate6.sh` → "Gate 6: VERIFIED"
3. 桥端 commit: `docs(goal): capture-quality 完成 — 6/6 gates, real traffic VERIFIED`

## 10. 验证失败时

- box 位置违反 (nx >= 0.32, ny >= 0.55): 扩大 forbidden 矩形 / 调高 min_vertical
- MMSI 命中历史白名单: F1/F2/F3 之一失效 -> 重新跑 ctest 检查
- size < 100KB: 抓拍端解码失败 -> 检查 RTSP / bmodel
- 长时间无抓拍 (>24h): 见 `state.md` 的等待策略章节
