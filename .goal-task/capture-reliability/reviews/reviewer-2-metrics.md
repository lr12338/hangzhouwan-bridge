# 评审 2：桥端 metrics 语义与误报率

**审查范围**：桥端 `capture_trigger` 连续拒绝告警窗口 + `capture_stale_seconds`
**审查时间**：2026-08-17 (cycle 0)
**审查者关注**：metrics 语义清晰度 + 误报率 + 运维消费友好度

## 审查证据

代码：`/data/hangzhouwan-bridge/bridge_crossing/capture_trigger.py` (新增 `_capture_consecutive_rejects` + `_last_arm_sent_ts` + `_maybe_log_reject_alarm`)
测试：`tests/test_capture_trigger.py` (新增 8 个 case)

## 设计评估

### ✅ 窗口语义清晰
- `_capture_consecutive_rejects: int = 0` 滚动窗口
- 三种递增路径：
  1. arm 发送异常（line 365-368）
  2. arm 未送达 / socket 不可用（line 380-383）
  3. arm 被 capture 拒收（line 401-405）
- 一种重置路径：arm accepted（line 393-394）
- 额外重置：reaper 释放 bridge busy（line 425-428）

### ✅ 阈值参数化
- 构造参数 `reject_threshold: int = 3`（line 138-141）
- 默认 3 次 = 12+ 小时静默卡死（生产 1-5 次 ARM/天）
- 暴露在 stats 字段供 SRE 监控调优

### ✅ stats 字段命名与单位清晰
- `capture_consecutive_rejects: int` — 当前连续拒绝数
- `capture_stale_seconds: float` — 自上次成功 arm 以来的秒数（0.0 = 从未 send）
- `capture_reject_threshold: int` — 阈值

### ✅ ERROR 日志含可观测上下文
`_LOG.error("capture 连续拒绝告警 | consecutive=%d threshold=%d why=%s armed_total=%d failed_total=%d last_arm_sent_age_sec=%.1f")`
- consecutive：当前窗口
- threshold：触发阈值
- why：失败原因（"capture rejected: bridge busy" / "send exception" / "socket unavailable"）
- armed_total / failed_total：累计计数
- last_arm_sent_age_sec：最近成功时间

## 误报率评估

### ⚠️ Medium: 阈值=3 在压力场景下可能误报
场景：bridge busy 锁导致同 bridge 短时间内多次拒收。
- 0.4.0 引入 bridge busy 锁后（per-bridge session 控制），tug(52) 排在 cargo(70) 后
  进 pending 期间 capture 拒收 tug 多次
- 实际生产：1-5 次 ARM/天，远低于阈值；3 次连续拒绝 = 12+ 小时静默
- 误报风险：低（除非生产 ARM 频率突然到 1 次/4 小时以下且 capture 持续卡 1+ 小时）

### ⚠️ Low: reaper 重置可能掩盖"持续半死不活"状态
场景：reaper 每 0.25s 周期检查，过期就 reset 窗口
- 优点：避免 stale 状态
- 缺点：若 capture 处于"短时间 reject 几次 → 偶尔 accept 1 次 → 又 reject 几次"的
  半死不活状态，窗口可能永远不会达到阈值
- 缓解：armed_total / failed_total 累计比 + capture_stale_seconds 仍能反映问题
  （如果 stale_seconds 持续增大 + 累计 failed 高，说明有问题）

### ✅ 多种信号互补
- `capture_consecutive_rejects`：实时告警（短窗口）
- `capture_stale_seconds`：长期卡死检测（>24h 应告警）
- `failed_total`：累计失败
- `armed_total`：累计成功
- 4 个字段共同描述 capture 端健康度，单独看任何一个都不够

## 测试覆盖评估

| 用例 | 覆盖点 | 评估 |
|---|---|---|
| `test_capture_consecutive_rejects_increments` | 3 次 reject → 计数=3 | ✅ |
| `test_capture_consecutive_rejects_reset_on_accepted` | accept 重置 + 重新计数 | ✅ |
| `test_capture_reject_alarm_logged` | caplog 验证 ERROR 日志 | ✅ |
| `test_capture_rejects_reset_on_reaper` | reaper 释放后重置 | ✅ |
| `test_capture_stale_seconds_increases` | stale 字段单调递增 | ✅ |
| `test_stats_exposes_new_fields` | stats 暴露 3 字段 | ✅ |
| `test_socket_unavailable_increments_rejects` | socket 不可用也计入 | ✅ |
| `test_rejects_alarm_at_exact_threshold` | 边界 == threshold 立即 ERROR | ✅ |

## 误报率实测

### 已部署的 release v0.5-capture-rejects-2f04520
- 当前 capture_consecutive_rejects=0
- 当前 capture_stale_seconds=0.0（最近 1 次 ARM 成功）
- 当前 armed_total=1（一次 E2E 成功），failed_total=1（一次 bridge busy 重试）
- 60s smoke：未触发 ERROR，0 误报

## 风险识别

### ⚠️ Low: stats 字段版本兼容
新增字段对老 client 是向后兼容的（多余字段不影响解析）。
但若有 client 严格按 schema 校验 stats 字段长度，可能 break。
**缓解**：SRE 在消费端已确认 stats 是 free-form JSON

### ⚠️ Low: ERROR 日志频率
如果 capture 持续不可用，每次 arm reject 都会打 ERROR（直到被 accept 重置）。
生产 ARM 频率 1-5 次/天，单次错误不会刷屏。
**缓解**：人工可以根据 consecutive 数和 stale_seconds 决定是否需要重启 capture

## 总体评价

**metrics 语义清晰度**：✅ 字段命名、单位、窗口语义都明确
**误报率**：✅ 阈值=3 在生产场景下灵敏度与噪声平衡好
**运维消费友好度**：✅ 4 个互补字段 + ERROR 日志含完整上下文
**测试覆盖深度**：✅ 8 个 case 覆盖递增/重置/reaper/stats/边界

**Severity**: 0 high / 1 medium / 2 low
**Verdict**: ✅ Pass（生产可部署）

## 改进建议（不阻塞）

1. 在 bridge-ctl 的 `capture` 子命令也展示新字段（当前只 show 旧字段）
2. 添加 metrics doc 到 docs/ 解释 4 个字段的语义
3. 考虑添加 `capture_alerts_emitted_total` 计数器（ERROR 日志条数）
