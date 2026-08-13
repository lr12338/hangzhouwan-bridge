# 设计：按 AIS 船型优先级 ARM (0.4.0 / v4-XXX)

## 决策表

| 触发场景 | 行为 |
| --- | --- |
| 当前 bridge 空闲 | ApproachEvent → worker 立即 ARM；payload 含 ship_type |
| 当前 bridge 跑非拖轮 | 后续 ARM 进 pending；非拖轮排前，拖轮排后 |
| 当前 bridge 跑拖轮 | 后续 ARM 进 pending（**非拖轮不抢占**，与生产同 0.3.1 单 worker 语义一致） |
| pending 中同桥排序 | 全部入队后 `_sort_pending` 重排：非拖轮先，拖轮后；各自保持入队相对顺序 |
| session 完成 | `confirm_crossing(mmsi, bridge)` 释放 busy；`_kick_pending` 拉下一条 |
| session 超时 | worker 空轮询时 `_reap_expired` 强制释放（默认 180s）并拉下一条 |
| 缺 Type 5 | ship_type=0 → 按非拖轮放行；不阻塞 ARM（"safe default"） |

## 关键不变量

1. `on_approach` 永不阻塞 AIS 主循环（worker 串行处理；队列满丢弃并计数）
2. `on_approach` 永不丢弃超过 stale_sec 的合法事件（去重 + bridge busy 是独立维度）
3. 拖轮白名单 = {50, 51, 52, 53, 54}；非白名单一律按非拖轮处理
4. 同一 (mmsi, bridge) 一次过桥只 ARM 一次；同一 trigger_ts_ms 不会入队两次
5. bridge busy 与 capture app 端实际会话状态独立：bridge busy 仅是桥端的"乐观锁"，
   防止单 bridge 短时间内被多条 ARM 灌爆。Capture app 端仍以单 session 串行处理。

## 关键文件

- `bridge_crossing/decoder.py` — Type 5 多片段组装 + ship_type 模块缓存
- `bridge_crossing/models.py` — `AisRecord.ship_type` / `ApproachEvent.ship_type` / `CrossingEvent.ship_type`
- `bridge_crossing/approach.py` — `_Track.last_ship_type`；`_arm` 透传到 ApproachEvent
- `bridge_crossing/detector.py` — `CrossingEvent.new` 接受 ship_type
- `bridge_crossing/capture_trigger.py` — per-bridge pending queue + reaper + ship_type 载荷
- `bridge_crossing/sources/mqtt_source.py` — `decode_payload` 提取 ship_type
- `bridge_crossing/sources/replay_source.py` — 三处 AisRecord 构造补 ship_type
- `tests/test_decoder.py` — 4 个新 case
- `tests/test_capture_trigger.py` — 4 个新 case（payload / priority / sort / reaper）
- `tests/test_approach.py` — 2 个新 case（ship_type 透传 / 默认 0）
