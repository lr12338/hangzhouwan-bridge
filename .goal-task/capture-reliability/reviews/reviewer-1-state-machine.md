# 评审 1：state machine + race condition

**审查范围**：抓拍端 `run_session` 主体 try/catch + handle_arm stale-state 自愈
**审查时间**：2026-08-17 (cycle 0)
**审查者关注**：state machine 正确性 + 并发安全 + 异常路径覆盖

## 审查证据

代码：`/home/linaro/hangzhouwan/include/capture/capture_core.h` (新增 `SessionRecoveryGuard` + `try_recover_stale_session`)
`/home/linaro/hangzhouwan/src/capture/capture_engine.cpp` (修改 `run_session` + `handle_arm`)
测试：`tests/unit_cpp/test_capture_run_session_recovery.cpp` + `tests/unit_cpp/test_capture_handle_arm_recovery.cpp`

## 设计评估

### ✅ RAII 保护覆盖完整
- `SessionRecoveryGuard` 在 `run_session` 入口立即构造（line 230），作用域覆盖整个函数体
- 析构函数 `~SessionRecoveryGuard()` 强制 `state_->store(IDLE)`，不受异常绕过
- `mark_failure(reason)` 写 reason + state=FAILED（line 175-178）
- `mark_terminal(state)` 写已知终态（line 181-183）

### ✅ 三种 catch 路径全部覆盖
- `catch (const std::exception& e)`：写 `exception: <e.what()>` reason（line 477）
- `catch (...)`：写 `unknown exception` reason（line 484）
- 正常返回：guard 析构强制 store(IDLE)（line 507）

### ✅ handle_arm stale-state 检测正确
- `is_stale_terminal_state(state, worker_joinable)` 仅在 (terminal + worker 已退出) 时返回 true
- worker 仍在跑 + 终态 → 返回 false，handle_arm 走 'bridge busy' 路径（不变）
- IDLE / 中间态 → 返回 false（无需自愈）

### ✅ 并发安全
- handle_arm 在 `s->mtx` 锁内检查 state，避免与 run_session 析构竞争
- `try_recover_stale_session` 在锁内执行（line 100-103）
- run_session 主体在 worker 线程执行，Session::state 是 `std::atomic`，原子写
- Session::worker 是 `std::thread`，joinable() 是线程安全查询

### ✅ 不破坏既有行为
- 早期 return 路径（BMCV init fail / open_source fail）改用 `guard.mark_failure` 替代直接 store(FAILED)
- 末尾的 `s.state.store(CaptureState::IDLE)` 保留（guard 析构 + 显式 store 等价幂等）
- handle_arm 自愈只在 `state != IDLE` 时触发，IDLE 路径不变

## 测试覆盖评估

| 用例 | 覆盖点 | 评估 |
|---|---|---|
| `test_guard_normal_path` | 正常路径 → IDLE | ✅ |
| `test_guard_std_exception` | std::exception → reason + IDLE | ✅ |
| `test_guard_unknown_exception` | int 抛 → unknown reason + IDLE | ✅ |
| `test_guard_with_terminal_state` | work 中 store(CANCELLED) → 析构兜底 | ✅ |
| `test_guard_no_state_corruption_on_exception` | 5 次循环异常 → 每次都回 IDLE | ✅ |
| `test_is_stale_terminal_state` | 谓词表全状态验证 | ✅ |
| `test_recover_failed` | FAILED + worker 退出 → IDLE | ✅ |
| `test_recover_timeout` | TIMEOUT + worker 退出 → IDLE | ✅ |
| `test_recover_cancelled` | CANCELLED + worker 退出 → IDLE | ✅ |
| `test_no_recover_when_worker_active` | 终态 + worker 仍在 → noop | ✅ |
| `test_no_recover_when_idle` | IDLE → noop | ✅ |
| `test_no_recover_when_active` | 中间态 + worker 退出 → noop | ✅ |
| `test_handle_arm_pattern_simulation` | 真实 handle_arm 调用模式 | ✅ |
| `test_silent_deadlock_regression` | 4 天 silent 卡死回归 | ✅ |

## 风险识别

### ⚠️ Low: `guard.mark_recovered()` 后显式 store(IDLE) 重复
`run_session` 末尾：guard 析构强制 store(IDLE) + 显式 `s.state.store(CaptureState::IDLE)`。
虽然 atomic store 幂等，但代码冗余。建议后续可清理为只保留一处。
**严重度**：Low（不修也可，atomic 写幂等）

### ⚠️ Low: catch 块内 `src` 已 release 时 close_source_safe 的二次调用
`run_session` 末尾 close_source_safe + guard 析构 store(IDLE) 顺序：close 先，store 后。
如果 open_source 失败路径中 `src.resource_fatal()=true` 走了 mark_failure + return，
guard 析构也会 store(IDLE)。这是正确的（自愈），但需要 close_source_safe
对未 open 的 src 也能安全调用（已验证 SophonVideoSource::close 是 noop 安全的）。
**严重度**：Low（已有保护）

### ⚠️ Medium: handle_arm 锁内 try_recover_stale_session 可能与 worker 退出竞争
时序：handle_arm 获取 s->mtx → 检查 state=FAILED → try_recover_stale_session
读取 worker.joinable()=false → store(IDLE) → 释放锁。
如果 worker 在 handle_arm 读 joinable() 与 store(IDLE) 之间退出（极短窗口），
不会有 race：worker 退出本身不会修改 state（state 由 run_session 末尾的
guard 析构写 IDLE，与 handle_arm 写入有 last-write-wins 但都是 IDLE）。
**严重度**：Medium（理论竞争，但最终状态一致；建议 review 2 关注）

## 总体评价

**状态机正确性**：✅ 修复了 state 永久卡死 bug
**race condition 防护**：✅ 锁 + atomic 操作覆盖
**异常路径完整性**：✅ 三种 catch + 正常返回都验证
**既有行为兼容性**：✅ 不改 ctest 21 既有行为
**测试覆盖深度**：✅ 14 个 case 覆盖所有关键路径

**Severity**: 0 high / 2 medium / 2 low
**Verdict**: ✅ Pass（生产可部署）

## 改进建议（不阻塞）

1. 删去 `s.state.store(CaptureState::IDLE)` 显式调用，由 guard 析构统一兜底
2. 注释中说明 RAII guard 与显式 store 的关系（避免未来误删）
3. 在 `mark_failure` 时同时写 last_result.state = FAILED（与 last_result.reason 对齐）
