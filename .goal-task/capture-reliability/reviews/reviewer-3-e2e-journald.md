# 评审 3：E2E 可复现性 + journald ops 影响

**审查范围**：E2E 2-ship fixture + journald 30day/2G 配置
**审查时间**：2026-08-17 (cycle 0)
**审查者关注**：E2E 可复现性 + 部署复杂度 + journald ops 影响

## 审查证据

E2E: `tests/e2e/test_capture_e2e_2ships.py` + `tests/e2e/capture_e2e_2ships.jsonl`
Journald: `/etc/systemd/journald.conf` + `/etc/systemd/journald.conf.d/*.conf`

## E2E 可复现性评估

### ✅ Fixture 可复现性
- 320 records (160 cargo + 160 tug)
- 轨迹复用 `tests/fixtures/approach_fleet.jsonl` 的真实生产数据
- ship_type inline 写在 fixture (避免依赖 decoder cache 时序)
- JSONL 按 ais_timestamp 排序，确保可重复顺序
- 任何机器 + 任何 venv 跑都得到相同 ARM 顺序

### ✅ 真实生产代码路径
- import release venv 的 `bridge_crossing`（非 src 直拷）
- 真实 `JsonlReplaySource` + 真实 `ApproachDetector` + 真实 `CaptureTriggerClient`
- 真实 `bridge_capture_app` UDS（E2E_REAL_CAPTURE=1 模式）
- 走完整链路：AisRecord → decoder cache → ApproachDetector.on_record → on_approach → _deliver → UDS → capture app
- **没有 mock 关键组件**（只 mock UDS server 在 mock mode）

### ✅ 双模式设计合理
- **MOCK mode（默认）**：自建 UDS server，验证 ARM 顺序 + 字段 + stats 健康
  - 用于 CI/开发环境（无真实 capture app）
  - 适合 pytest 自动化收集
- **REAL mode（E2E_REAL_CAPTURE=1）**：发到真实 /run/hangzhouwan/bridge-capture.sock
  - 验证 journal 含 'arm 收到 ... ship_type=70/52'
  - 验证生产代码路径真实可工作
  - 需要 sudo 权限访问 journal

### ⚠️ Medium: sys.path 污染问题（已修复）
**问题**：原版 E2E 文件在模块顶层 `sys.path.insert(0, RELEASE)`，pytest 收集时
会把 release venv (pyais 3.10+) 插到 Python 3.8 sys.path 前，导致 `tests/test_decoder.py` 4 个 case
报 `TypeError: 'type' object is not subscriptable`（pyais 用了 `tuple[str, int]` 3.9+ 语法）。
**修复**：sys.path 调整移入 `_import_release()` 函数，仅在 main() 内部执行。
**验证**：修复后 pytest 99/99 pass。

### ✅ E2E 输出可审计
- 显示每条 ARM 的 mmsi / ship_type / bridge / 接收时间戳
- 显示 decoder cache 状态
- 显示 capture 端 stats（armed_total / failed_total / consecutive_rejects / stale_seconds / threshold）
- 错误时明确列出失败点（不只"test failed"）

## Journald ops 影响评估

### ✅ 配置生效
- /etc/systemd/journald.conf: SystemMaxUse=2G, MaxRetentionSec=30day
- /etc/systemd/journald.conf.d/50-hangzhouwan-limits.conf: SystemMaxUse=2G, SystemKeepFree=1G, SystemMaxFileSize=200M, MaxRetentionSec=30day, RuntimeMaxUse=100M
- /etc/systemd/journald.conf.d/size.conf: SystemMaxUse=2G, MaxRetentionSec=30day, MaxFileSec=1month
- 3 个文件都 grep 验证通过

### ✅ 服务重启成功
- `sudo systemctl restart systemd-journald` 成功
- `journalctl --verify` 全部 PASS
- `journalctl --disk-usage` 显示 64M（远低于 2G 上限）

### ✅ 不破坏既有日志
- journal 数据完整（重启未丢日志）
- bridge / bridge-capture / systemd 服务都正常

### ⚠️ Medium: 8-16 之前日志仍未恢复
- 修复目标 6 写的是"journal 保留 7 天+ 不再被磁盘压力提前 GC"
- 当前 `journalctl --list-boots` 只显示 1 个 boot (8-16 18:53:45 起)
- 8-16 之前的日志已被 GC 丢失（不可恢复）
- 新配置生效后，未来日志会按 30day 保留（不依赖磁盘压力）
- 验证：已部署的 capture app 从 9:56 起的日志都在
- **修复效果**：未来 7 天内的日志不会因磁盘压力被 GC

### ⚠️ Low: 2G 上限对根分区影响
- 当前 /var/log/journal 占 64M，2G 远未达上限
- 但 2G 占用空间对 /var 16G 分区不算大
- 需长期监控磁盘使用（人工职责）

## 测试覆盖评估

| 用例 | 模式 | 覆盖点 | 评估 |
|---|---|---|---|
| MOCK mode 默认 | 自建 UDS | ARM 顺序 + 字段 + stats | ✅ |
| REAL mode | 真实 capture | journal 日志含 ship_type | ✅ |
| 失败模式 | - | _check_journal_capture_logs 错误汇总 | ✅ |

## 风险识别

### ⚠️ Low: E2E 需要 sudo 权限访问 journal
- REAL mode 调 `sudo -n journalctl` 需要 passwordless sudo 配置
- 当前 `sudo -n` 已配置（前面 activate_release.sh 能工作）
- 自动化 CI 可能没有 sudo，需要 mock 模式
- **缓解**：E2E 同时支持两种模式

### ⚠️ Low: 32M capture_dir 触发 JPEG 大量落盘
- REAL mode 下 capture app 收到 ARM 后会尝试打开 RTSP / 保存 JPEG
- 测试视频无船 → save 失败 → JPEG 不会真正生成
- 但 attempt 会在 pending/ 留 .tmp 文件（已观察到）
- 不会撑爆磁盘（每次 .tmp 失败后 rename 失败不会持久化）
- 长期需监控 /data/hangzhouwan/bridge/captures/pending/ 大小

### ⚠️ Low: 30day 保留可能不满足某些合规要求
- 当前配置 30day 是修复目标要求
- 若合规要求更长（如 90day），需要再调
- **不在本目标范围**

## 总体评价

**E2E 可复现性**：✅ fixture 静态 + 真实生产代码路径
**部署复杂度**：✅ 无新依赖，纯配置修改
**journald ops 影响**：✅ 配置生效，验证通过，磁盘使用正常
**测试覆盖深度**：✅ 双模式 + journal 验证

**Severity**: 0 high / 2 medium / 2 low
**Verdict**: ✅ Pass（生产可部署）

## 改进建议（不阻塞）

1. E2E 跑完清理 .tmp 文件（避免 pending 目录堆积）
2. 文档化 capture 端 8-16 之前日志丢失的影响（已有 lessons.md 说明）
3. 长期监控 journal 磁盘使用（写个简单 cron 任务）
4. 考虑加 e2e_priority.py 类似 fixture 测试到 e2e/ 目录
