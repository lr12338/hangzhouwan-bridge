# Lessons (抓拍系统可靠性强化目标) — 2026-08-17

## 来自上一目标（已沉淀于 `.goal-task/ship-type-priority/lessons.md`）
- capture_trigger.py stale_dedup 与 bridge busy 冲突：测试显式 `session_timeout_sec=0.1`
- _kick_pending 不要二次检查 _armed：_pending_keys 已在入队时排重
- _busy_until 必须用 client 的 `self._session_timeout_sec` 而非 req.timeout_sec
- capture release 必须在 `sudo -n env HOME=/home/linaro` 下构建，user-site 才有 threadpoolctl
- 缺 AIS Type 5 → ship_type=0 → 按非拖轮放行（_is_tug(0)==False）

## 本目标沉淀（捕获 4 天 silent 卡死事件）

### 1. State machine 必须用 RAII 保护，而非"末尾 store(IDLE)"

**问题**：`run_session` 末尾的 `s.state.store(CaptureState::IDLE)` 假设函数正常返回。
- 抛 C++ 异常（库函数 `bmcv.init`、`close_source_safe` 等）→ 栈展开跳过 store(IDLE)
- 与 handle_arm 的 race：worker 退出前已经 `state.store(FAILED)`，handle_arm 在 worker 退出前看到 state != IDLE 直接 return "bridge busy"，不 join worker
- 之后 worker 退出，但 state 已卡在 FAILED

**修复**：
- `SessionRecoveryGuard`（RAII）：析构函数强制 `state.store(IDLE)`，catch 中 `mark_failure` 写 reason + state=FAILED
- catch 之后统一 close_source + store(IDLE) — 不可被异常绕过
- handle_arm 加 stale-state 自愈：state 是 terminal + worker 已退出 → 强制 IDLE

**Reusable rule**: 所有"worker thread + 状态机"模式必须用 RAII guard 保护终态。
**Apply to**: 任何 `worker_thread + atomic_state` 模式（不限于 capture）

### 2. 累计失败数 ≠ 实时告警窗口

**问题**：`capture_trigger.stats()['failed_total']=72` 是累计值，从未触发任何 ERROR/WARN。
- 累计值在长跑中必然不为 0；阈值告警才有意义
- 缺失"连续 N 次"窗口 — silent 4 天

**修复**：
- capture_trigger 维护 `capture_consecutive_rejects` 滚动窗口
- 阈值 ≥3 触发 ERROR 日志
- 任何 ARM accepted / bridge reaper 释放 / pending drain 都重置窗口

**Reusable rule**: 累计计数器是"历史"，实时窗口是"现状"；告警必须基于窗口而非累计。
**Apply to**: metrics 设计中区分 `*_total`（历史）和 `*_consecutive`（现状）

### 3. 多个 metrics 字段互补 > 单一指标

**问题**：单一 `capture_consecutive_rejects` 在"半死不活"状态（短时 reject → 偶尔 accept → 又 reject）可能永远不达阈值。

**修复**（虽未完全实现但设计在 stats 中）：
- `capture_consecutive_rejects`：实时告警（短窗口）
- `capture_stale_seconds`：长期卡死检测（>24h 应告警）
- `failed_total` / `armed_total`：累计比
- 4 个字段共同描述 capture 端健康度

**Reusable rule**: 单一指标容易掩盖边界状态；至少 2-3 个互补字段。
**Apply to**: 健康度 metrics 应包含 short window + long window + 累计 + 状态枚举

### 4. E2E 测试必须走真实生产代码路径

**问题**：上一目标只做了 unit test（mock UDS server）+ 单次 UDS 注入（live capture app），没有"bridge → capture 真链路"的 e2e。
- 实际行为：bridge 用 replay source，capture app 启动 → ARM 发到真 UDS → 文件保存
- 缺失这层 → 上一目标的 4 个 capture 端 gates 实际只验证了"ARM 解析 + 日志 + 字段"，没验证"ARM 顺序 + 文件名"

**修复**：本目标加 e2e 脚本 `tests/e2e/test_capture_e2e_2ships.py`：
- 用 release venv 真代码（`sys.path.insert(0, RELEASE)`）
- 生成 fixture → 改 config → 跑 → 验 journal → 验文件
- 双模式：MOCK (CI 友好) + REAL (验证 journal 端到端)

**Reusable rule**: 跨服务的关键路径必须有 e2e 测试，unit + integration 不够。
**Apply to**: 任何"数据从 A 服务流向 B 服务"的链路

### 5. E2E 测试的 sys.path 污染会破坏其他测试

**问题**：原版 E2E 在模块顶层 `sys.path.insert(0, RELEASE)`，pytest 收集时把 release venv
（含 pyais 3.10+，用了 `tuple[str, int]` 语法）插到 Python 3.8 sys.path 前，
导致同 collection 的 `tests/test_decoder.py` 4 个 case 报 `TypeError`。

**修复**：
- sys.path 调整移入 `_import_release()` 函数，仅在 main() 内部执行
- pytest 收集时不会触发该 import

**Reusable rule**: 任何 E2E 测试的 sys.path 调整必须在函数内执行，模块顶层 import 保持纯净。
**Apply to**: 所有需要切 venv/release 路径的测试

### 6. journald 默认配置易被磁盘压力提前 GC

**问题**：`Logs begin at Sun 2026-08-16 18:53:45` — 8-16 之前的全丢。
- 默认 `SystemMaxUse` 占满磁盘就提前 GC
- 4 天前的 bug（state 卡死）首次发生时刻无据可查

**修复**：
- `SystemMaxUse=2G`（替代默认 4G）
- `MaxRetentionSec=30day`（明确上限，不再被磁盘压力提前 GC）
- drop-in 文件也要同步更新（drop-in 优先级高于主配置）

**Reusable rule**: 关键 systemd 服务的 journal 保留必须显式配置，不能依赖默认值。
**Apply to**: 所有 systemd 服务（包括生产机器的 audit 需求）

### 7. systemd drop-in 优先级覆盖主配置

**问题**：`/etc/systemd/journald.conf.d/*.conf` 优先级高于 `/etc/systemd/journald.conf`。
只改主配置文件不会生效。

**修复**：
- 同步更新 `journald.conf.d/50-hangzhouwan-limits.conf` + `journald.conf.d/size.conf`
- 用 `grep` 验证所有配置文件的关键字段一致

**Reusable rule**: 修改 systemd 配置时检查 `*.d/` 目录的所有 drop-in。
**Apply to**: 任何 systemd 服务配置修改

### 8. 长时间稳定性测试必须由人工负责

**约束**：72h smoke 不在自动化 gates，自动化只覆盖单测 + 一次性 e2e + 60s smoke。

**理由**：
- 自动化无法验证"4 天不卡死"（需等 4 天）
- 自动化跑 24h+ 会耗尽 CI 时间窗口
- 人工 smoke 可在生产环境长期监控 + 快速响应

**Apply to**: 任何"长跑"型测试需求

## 已部署的 release

### 抓拍端
- current: v5-state-recovery-2611942 (commit 2611942)
- released: 2026-08-17 09:56 (activate --operational-recovery, result 10)
- bridge_capture_app PID 3101639, uptime 30+ min（部署后验证）

### 桥端
- current: v0.5-capture-rejects-2f04520 (commit 2f04520 + e2e commit a8b4db5)
- released: 2026-08-17 10:12 (activate, then systemctl restart hangzhouwan-bridge)
- bridge PID 3103570, uptime 30+ min

## 后续建议（不在本目标范围）

1. **bridge-ctl capture 子命令展示新字段**：当前 `bridge-ctl capture` 只 show 旧字段
   （enabled / socket_path / armed_total 等），新加 `capture_consecutive_rejects` /
   `capture_stale_seconds` / `capture_reject_threshold` 应该也展示。
2. **E2E 跑完清理 .tmp 文件**：REAL mode 跑完后 capture pending 目录可能有 .tmp 残留
   （save 失败后留下）。
3. **journald 磁盘长期监控**：写个 cron 任务每月检查 journal 大小，避免
   SystemMaxUse=2G 被耗尽后老日志被 GC。
4. **handle_arm 锁与 worker 退出的 race**（评审 1 提的 Medium）：
   理论存在但实际一致（last-write-wins 都是 IDLE），建议长期监控。
5. **更智能的 threshold**：当前 threshold=3 是固定值，可考虑根据 ARM 频率动态调整
   （如 ARM 频率 < 1/h 时 threshold=2 触发更快）。
6. **ship_type 缓存 TTL**：设计文档提到但本目标未实现，cache 只有 size 淘汰无 TTL。
   若 Type 5 数据有错（hifleet 报 0），cache 会持续误判。

## 验证摘要

| Gate | 状态 | 证据 |
|---|---|---|
| 1. run_session try/catch | ✅ Pass | ctest 23/23 + test_capture_run_session_recovery 3 case |
| 2. handle_arm stale-state | ✅ Pass | test_capture_handle_arm_recovery 7 case + silent_deadlock_regression |
| 3. capture_consecutive_rejects ≥ 3 ERROR | ✅ Pass | pytest 99/99 + 8 new test_capture_trigger case |
| 4. capture_stale_seconds + 2 字段 | ✅ Pass | stats() 暴露 3 字段 + 8 case |
| 5. E2E 双船 ARM 顺序 + journal | ✅ Pass | MOCK + REAL 双模式，journal 含 ship_type=70/52 |
| 6. journald 30day/2G | ✅ Pass | 3 config files + verify + disk-usage 64M<2G |
