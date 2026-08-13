# Lessons (按 AIS 船型优先级 ARM 目标)

## 实施中遇到的问题与解决

### 1. capture_trigger.py 旧 stale_dedup_evicts 测试与新 bridge busy 冲突

- 问题: 加了 per-bridge busy 锁后，stale_dedup_evicts 测试用 0.3s stale_sec
  触发同 (mmsi, bridge) 重发，但默认 session_timeout=180s 期间
  bridge busy 锁住第二个事件。
- 解: 测试显式传 `session_timeout_sec=0.1` 配合 0.3s sleep，让 reaper
  在 0.3s 内强制释放 bridge busy。

### 2. capture_trigger._kick_pending 把"刚入队事件"误判为"已发"

- 问题: 在 on_approach 的 busy 分支里我也设了 `_armed[key]=now`，
  导致 _kick_pending 弹出事件时，_armed 还在 stale_sec 内，
  触发"recently-armed skip"逻辑，事件被错误丢弃。
- 解: _armed 只在 ARM 实际发送成功后由 _deliver 设置；
  _kick_pending 不再做 _armed 检查（_pending_keys 已在入队时排重）。

### 3. capture_trigger._busy_until 用 req.timeout_sec=180 写死

- 问题: 第一版 `_busy_until[bridge] = time.monotonic() + timeout_sec`
  用的是 ARM payload 里的 timeout_sec，但 capture_trigger 内部
  timeout_sec 硬编码 180，导致 session_timeout_sec=0.1 测试场景
  失败（busy 实际设成 180s 后）。
- 解: 用 client 自己的 `self._session_timeout_sec` 算 busy_until，
  req.timeout_sec 也从同一变量派生（arm_timeout）。

### 4. capture 端 build_release 在 sudo 下 user-site 不可见

- 问题: `sudo -n bash build_release.sh` 把 HOME 改成 /root，
  python3 importlib.metadata 找不到 /home/linaro/.local/site-packages
  里的 threadpoolctl。
- 解: `sudo -n env HOME=/home/linaro bash build_release.sh`
  保留原 user 上下文，threadpoolctl 可被复制进 venv。

### 5. decoder 缺 Type 5 默认 ship_type=0，按非拖轮放行

- 决策: 这与生产场景一致——"缺 AIS Type 5" 等同 "不识别为拖轮"。
  拖轮必须有 Type 5 上报；没有 Type 5 的船按大船优先级 ARM。
  实现: `is_tug(0) == False`；`get_cached_ship_type(未知 mmsi) == 0`。

## 部署注意事项

1. 桥端先、抓拍端后：必须先升级 bridge 0.4.0（含 ship_type 发送），
   再升级 capture v4-XXX（含 ship_type 接收）；反向部署 capture 会
   出现 ship_type=0 但代码已就位。
2. capture 端 release 必须用 `HOME=/home/linaro` sudo 模式构建，
   否则 venv 缺少 user-site 的 threadpoolctl。
3. activate_release 的 `--operational-recovery` 在南侧 RTSP 断时
   返回结果码 10，是预期值（接受降级）。dual-stream PID 仍核验通过。

## 测试覆盖总结

| 层级 | 数量 | 内容 |
| --- | --- | --- |
| bridge pytest | 91 | 4 decoder case + 4 capture_trigger case + 2 approach case + 81 原有 |
| capture ctest | 21 | 1 capture_core (filename) + 1 capture_protocol (roundtrip) + 19 原有 |
| capture python | 200 | 200/200 (无新增，未受影响) |
| E2E ARM ordering | 4 ships | cargo70→cargo80→tug52→pilot50 非拖轮先 |
| E2E UDS capture parse | 3 cases | cargo70 / tug52 / legacy (缺 ship_type) |

## 后续建议（不在本目标范围）

1. decoder._evict_ship_type_cache 现在只按 size 淘汰，缺严格 TTL；
   可加 last_seen_ms 在 get_cached_ship_type 时校验 TTL。
2. capture_trigger._reap_expired 当前 0.25s 周期，可加 jitter 避免
   多个 worker 抢同一 bridge 的 kick。
3. JPEG 文件名 *t<ship_type>*<mmsi>* 段已加，但 bridge-capture sso
   上传协议还没改，upload_to_server 时 mmsi/ship_type 仍要从文件名解析。
4. __version__ = "0.3.0" 硬编码未改（pre-existing），
   daemon 启动 log 显示 "version=0.3.0" 与实际 release 不一致。
   建议下次发版时改为 VERSION 文件读出或 git describe 自动注入。
