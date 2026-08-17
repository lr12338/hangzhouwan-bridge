# 状态：抓拍系统可靠性强化

## Active truth (cycle 1, 2026-08-17 — 完成)

### 桥端
- repo: /data/hangzhouwan-bridge
- current: v0.5-capture-rejects-2f04520 (commit a8b4db5, PID 3103570, uptime 25+min)
- previous: 0.4.0-4c8ac4d
- release root: /opt/hangzhouwan-bridge/releases/
- deploy tools: tools/release/{build,verify,activate}_release.sh

### 抓拍端
- repo: /home/linaro/hangzhouwan
- current: v5-state-recovery-2611942 (commit 2611942, PID 3101639, uptime 30+min)
- previous: v4-ship-type-d5988db
- release root: /data/hangzhouwan/releases/
- deploy tools: tools/release/{build,verify,activate}_release.sh
- activate 用 --operational-recovery（南侧 RTSP 仍断，结果码 10）

## 6 个 gates 全部通过

| # | Gate | 状态 | 验证证据 |
|---|---|---|---|
| 1 | capture `run_session` 抛异常/race → `state.store(IDLE)` 必执行 | ✅ | test_capture_run_session_recovery (3 case：std::exception / 未知异常 / 正常返回) |
| 2 | `handle_arm` 检测 worker 已退出 + state 在 terminal 终态 → 强制 `state.store(IDLE)` | ✅ | test_capture_handle_arm_recovery (7 case：FAILED/TIMEOUT/CANCELLED 三 terminal + noop + silent_deadlock_regression) |
| 3 | 桥端 `capture_consecutive_rejects ≥ 3` 触发 `ERROR` 日志 | ✅ | test_capture_rejects_alarm_logged + test_rejects_alarm_at_exact_threshold (caplog 验证) |
| 4 | 桥端 `stats` 暴露 `capture_consecutive_rejects` + `capture_stale_seconds` | ✅ | test_stats_exposes_new_fields + test_capture_stale_seconds_increases + test_capture_rejects_reset_on_reaper |
| 5 | E2E 双船 fixture (cargo 70 / tug 52) → ARM 顺序 + journal | ✅ | tests/e2e/test_capture_e2e_2ships.py (MOCK + REAL 双模式，journal 含 ship_type=70/52) |
| 6 | journald 30day/2G | ✅ | 3 config files + verify PASS + disk-usage 64M<2G |

## 实施记录

### Loop 1: capture 端 state 自愈
- `capture_core.h` 新增 `SessionRecoveryGuard`（RAII）+ `try_recover_stale_session`
- `capture_engine.cpp::run_session` 主体包 try/catch(std::exception) + catch(...) + guard
- `capture_engine.cpp::handle_arm` stale-state 自愈
- 新增 2 个 ctest 二进制：test_capture_run_session_recovery + test_capture_handle_arm_recovery
- **ctest 23/23 pass** (原 21 + 新 2)
- commit 2611942 "fix(capture): run_session RAII guard + handle_arm stale-state 自愈"
- release v5-state-recovery-2611942 + activate --operational-recovery + 60s smoke (result 10)

### Loop 2: 桥端 capture_consecutive_rejects 告警窗口
- `capture_trigger.py` 新增 `_capture_consecutive_rejects` 滚动窗口 + `_last_arm_sent_ts`
- `_deliver` 三路：accepted→reset+record, rejected→+1+alarm, socket 不可用→+1+alarm
- `_maybe_log_reject_alarm` 私有方法（>=threshold 触发 _LOG.error）
- `_reap_expired` 释放 bridge busy 时也 reset 窗口
- `stats()` 暴露 capture_consecutive_rejects + capture_stale_seconds + capture_reject_threshold
- **pytest 99/99 pass** (原 91 + 新 8)
- commit 2f04520 "feat(bridge): capture_consecutive_rejects 告警窗口 + capture_stale_seconds"
- release v0.5-capture-rejects-2f04520 + activate + systemctl restart + 60s smoke

### Loop 3: E2E + journald
- `tests/e2e/capture_e2e_2ships.jsonl`: 320 records fixture (cargo 70 / tug 52)
- `tests/e2e/test_capture_e2e_2ships.py`: 双模式 (MOCK + REAL) e2e
- journald 3 个 config files 更新到 SystemMaxUse=2G + MaxRetentionSec=30day
- `sudo systemctl restart systemd-journald` + verify PASS
- commit a8b4db5 "test(bridge): E2E 2-ship fixture (cargo 70 / tug 52) → capture ARM 顺序"

### Loop 4: 评审 + 收尾
- 3 reviewer 独立报告：`reviews/reviewer-1-state-machine.md` (0H/2M/2L),
  `reviews/reviewer-2-metrics.md` (0H/1M/2L),
  `reviews/reviewer-3-e2e-journald.md` (0H/2M/2L)
- 全部 Pass，无高 severity 修复
- lessons.md 更新到 8 个 reusable rule + 验证摘要

## 6 个 gates 摘要

[████████████████████] 100% (6/6 gates)

## 文件清单

- /home/linaro/hangzhouwan/include/capture/capture_core.h (新增 SessionRecoveryGuard + 2 工具函数)
- /home/linaro/hangzhouwan/src/capture/capture_engine.cpp (run_session try/catch + handle_arm 自愈)
- /home/linaro/hangzhouwan/tests/unit_cpp/test_capture_run_session_recovery.cpp (新增)
- /home/linaro/hangzhouwan/tests/unit_cpp/test_capture_handle_arm_recovery.cpp (新增)
- /home/linaro/hangzhouwan/CMakeLists.txt (新增 2 test target)
- /data/hangzhouwan-bridge/bridge_crossing/capture_trigger.py (新增告警窗口 + 3 stats 字段)
- /data/hangzhouwan-bridge/tests/test_capture_trigger.py (新增 8 case)
- /data/hangzhouwan-bridge/tests/e2e/capture_e2e_2ships.jsonl (新增 fixture)
- /data/hangzhouwan-bridge/tests/e2e/test_capture_e2e_2ships.py (新增 e2e)
- /etc/systemd/journald.conf (更新 2G/30day)
- /etc/systemd/journald.conf.d/50-hangzhouwan-limits.conf (更新 2G/30day)
- /etc/systemd/journald.conf.d/size.conf (更新 2G/30day)
- /data/hangzhouwan-bridge/.goal-task/capture-reliability/reviews/*.md (3 reviewer reports)
- /data/hangzhouwan-bridge/.goal-task/capture-reliability/lessons.md (更新 8 reusable rules)
