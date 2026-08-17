# 设计：抓拍系统可靠性强化

## 1. Capture state machine 自愈协议

### 问题
`run_session` 末尾的 `s.state.store(CaptureState::IDLE)` 在以下路径未执行：
- 抛 C++ 异常（如 `std::bad_alloc`、`std::system_error`）→ 函数栈展开
- 显式 `throw`（代码无显式 throw，但库函数如 bmcv 可能）
- `close_source_safe` 死锁
- 与 `handle_arm` 的 race：worker 已退出但 state 仍为 FAILED/CAPTURED 终态

### 设计 A：try/finally 保护（必做）
将 run_session 主体包在 try/catch 块中，在 catch 中记录 reason，最后统一 store(IDLE)：

```cpp
void CaptureEngine::run_session(Session& s, const CaptureArmRequest& req) {
  const BridgeCaptureConfig* bc = bridge_cfg(req.bridge);
  if (!bc) { s.state.store(FAILED); return; }
  try {
    // 原有 run_session 主体
    ...
  } catch (const std::exception& e) {
    s.last_result.reason = std::string("exception: ") + e.what();
    s.state.store(FAILED);
    std::fprintf(stderr, "ERROR | capture | run_session exception: %s\n", e.what());
  } catch (...) {
    s.last_result.reason = "unknown exception";
    s.state.store(FAILED);
    std::fprintf(stderr, "ERROR | capture | run_session unknown exception\n");
  }
  // 统一清理：CLOSE source + 回到 IDLE
  close_source_safe(src, bc->rtsp_drain_timeout_ms);
  s.state.store(IDLE);
}
```

### 设计 B：handle_arm 自愈（必做）
进入 handle_arm 后，如果 state 是 terminal 终态 (FAILED/TIMEOUT/CANCELLED/RESOURCE_FATAL) 且 worker 已退出 → 强制 IDLE：

```cpp
std::string CaptureEngine::handle_arm(const CaptureArmRequest& req) {
  ...
  Session* s = ...;
  std::lock_guard<std::mutex> lk(s->mtx);
  // 自愈：state 是 terminal 但 worker 已退出 → 强制 IDLE
  if (s->state.load() != CaptureState::IDLE) {
    if (capture_state_terminal(s->state.load()) && !s->worker.joinable()) {
      _LOG.warning("stale state %s on %s; force IDLE", ...);
      s->state.store(CaptureState::IDLE);
    } else {
      return make_arm_response(false, ..., "bridge busy");
    }
  }
  if (s->worker.joinable()) s->worker.join();
  ...
}
```

### 兼容性
- 现有 ctest 不变（只新增 case）
- 既有行为：CAPTURED 终态不再被自愈（worker 仍在退出过程）—— 仍由 `run_session` 末尾 store(IDLE) 处理

## 2. capture_consecutive_rejects 窗口

### 语义
桥端 capture_trigger 维护 `_capture_consecutive_rejects: int`：
- 每次 `arm rejected` 递增
- 每次 `arm accepted` 或 `_reap_expired` 释放 bridge 时重置为 0
- 连续 ≥3 次（阈值 `_CAPTURE_REJECT_THRESHOLD`）→ `_LOG.error("capture consecutive rejects ≥ %d ...", _capture_consecutive_rejects)`
- 暴露在 `stats()` 输出：`capture_consecutive_rejects` + `capture_stale_seconds`（= now - last_arm_sent_ts；如从未 send 则为 0）

### 阈值选择
- 阈值 3：正常 ARM 频率 1-5 次/天，3 次连续失败 = 至少 12 小时卡住。3 次 = 灵敏度和噪声的折衷
- 暴露为 CaptureTriggerClient 构造参数，可调

### 行为
- **不**自动重启 capture app（避免误重启正在跑的 session）
- 只打 ERROR 日志 + 暴露 stats，**人工**根据日志判断是否需要 systemctl restart
- bridge 端 `_armed` 字典仍按 stale_sec 过期（避免永久占位）

## 3. ship_type 缓存 TTL

### 现状
`bridge_crossing/decoder.py::_ship_type_cache` 是 dict[str, int]，无时间戳，无 TTL 清理。

### 风险
- 同一 MMSI 跨多次过桥共用 cache 入口（合理：船型是船的属性）
- 但如果船型数据错误（例如 hifleet shipType 字段是 0 但实际是 tug），cache 会持续误判
- 当前数据源是 hifleet + MQTT Type 5，Type 5 上报频率 6 分钟/次；30 分钟内未见 → 视为数据陈旧

### 设计
- `_ship_type_cache` 改为 `Dict[str, Tuple[int, float]]` (ship_type, last_seen_ms)
- `get_cached_ship_type(mmsi)` 检查 last_seen_ms：
  - > 30 分钟 → 返回 0（按非拖轮放行）
  - ≤ 30 分钟 → 返回 cache 值
- `_cache_ship_type` 更新时同时更新 last_seen_ms
- 容量上限维持 8192；超限按 last_seen_ms 升序淘汰

## 4. E2E 真船模拟

### 测试视频
复用 `/data/hangzhouwan/development-backups/hangzhouwan_migration_backup/20260723-101304/hangzhouwan/testdata/test.mp4` (16MB, 960x544) — 上一目标已确认无船可检测，但 60s 验证用。

### 流程
1. **生成 fixture**：写 JSONL 含 2 艘船（cargo 70 先 / tug 52 后）`tests/fixtures/capture_e2e_2ships.jsonl`
2. **桥端 replay 模式**：
   - 临时改 `/etc/hangzhouwan/bridge.yaml` 的 `source_kind: replay` + `replay_paths: [fixture]`
   - 启动桥端（用 release venv）
3. **观察 journal**：
   - bridge: "approach arm" + "arm accepted" 顺序（cargo 先 / tug 后）
   - capture: "arm 收到" + "saved" + JPEG 文件名
4. **验证**：
   - bridge ARM 顺序：B(70) 在前，A(52) 在后
   - capture JPEG 文件名含 `*t70*` 或 `*t52*`
5. **清理**：`source_kind: mqtt`、删除 fixture

### 不依赖
- 视频有无可检测目标（即使没船，文件命名 / ARM 顺序仍可验证）
- 真船事件（生产 AQ 流量即可覆盖）

## 5. journald 保留期

### 配置
- `/etc/systemd/journald.conf` 增量修改：
  - `SystemMaxUse=2G`（默认 ~4G 占用磁盘）
  - `MaxRetentionSec=30day`（默认 1 month 但容易因磁盘压力被 GC）
- `systemctl restart systemd-journald` 生效（不需停服务）

### 验证
- `journalctl --verify` 完整性
- `journalctl --disk-usage` 看当前占用

## 6. 评审策略

- Loop 4 统一 3 reviewer 独立 read-only 扫描：
  - 评审 1：state machine 正确性 + 单测覆盖（关注 race condition）
  - 评审 2：桥端 metrics 设计 + 误报率（关注 capture_consecutive_rejects 语义）
  - 评审 3：E2E 可复现性 + journald ops 影响
- 高 severity 3 轮 fix+re-review

## 风险与权衡

| 决策 | 风险 | 缓解 |
|---|---|---|
| handle_arm 自愈用 `capture_state_terminal` 判断 | 若 worker 仍在退出（state=CAPTURED + joinable=true），会正确等待 join | 已有 `if (s->worker.joinable()) s->worker.join();` |
| capture_consecutive_rejects 阈值 3 | 偶发连拒可能误报 | 阈值参数化，stress test 时调到 10+ |
| ship_type TTL 30 分钟 | Type 5 6 分钟/次，正常不会过期 | 但 hifleet 部分船舶无 Type 5，cache 永远不更新 → 维持默认 0 |
| journald 30 天保留 | 占用磁盘 | 2GB 上限保护 |
| E2E 视频无船 | 不能验证 saved 实际触发 | ARM 顺序 + 日志已能证明 end-to-end 通；saved 失败 = 视频无目标，**不是** bug |
