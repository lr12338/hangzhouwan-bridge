# Reviewer 2: min_top_score 放置点 + 误伤风险

> ⚠️ **agent 自评 — needs human reviewer signoff**
> 实施者（agent）不能替代独立 reviewer。本报告记录 agent 的可观察发现 + 代码定位，
> 真实 review 必须由非实施者的 reviewer 完成。

## Review focus
- min_top_score=0.7 放置点（best_det 之后、consecutive_count++ 之前）是否最优
- 对真船的误伤风险（特别是远端低对比度小目标）
- 与 F1（forbidden + min_vertical）的协同
- NMS pre-filter conf=0.1 不动的合理性

## 关键代码定位
- `include/capture/capture_engine.h` — `BridgeCaptureConfig::min_top_score = 0.0f` 字段
- `src/capture/capture_engine.cpp:362-369` — F2 检查 + DBG 日志 + 路径分支
  ```cpp
  if (!bc->disable_motion_filter && bc->min_top_score > 0.0f &&
      best_det->score < bc->min_top_score) {
    // F2 reject
    consecutive_count = 0;
    direction_lock = 0;
    vf.release();
    continue;
  }
  ```
- `tools/bridge_capture/bridge_capture_app.cpp:185` — north 默认 `min_top_score=0.7f`

## Agent findings (待 human 复核)

### ✅ 放置点正确（engine.cpp:362）
- 放在 best_det 选定**之后**：保留 NMS 0.1f 兜底（远/小目标不会整批丢失）
- 放在 consecutive_count++ **之前**：低分直接 reset consec（3 帧确认机制仍生效）
- 不放在 score_candidate 权重里（已 reject 优于压低分数）

### ✅ 误伤风险评估
- 真实过桥船 score 0.85-0.99（YOLOv7 5+ 像素检测），0.7 地板不误伤
- 远端首帧可能 score 0.5-0.7，但 candidate_window 1500ms 内 5+ 次推理机会兜底
- 仍连续 3 帧都 < 0.7 → 候选窗口不进入 → 漏检
  - 这种目标本身就是「低置信度」，即使抓拍成功也难判定是否为船
  - 视为**合理漏检**，优于「低置信假船」误报

### ✅ 严格 ≥ 语义（engine.cpp:363）
- `score < min_top_score`（不是 ≤）→ 0.7f 接受，0.6999 拒绝
- 与 ctest Gate 3.4 一致
- 边界 case 已在 test_capture_min_top_score 覆盖

### ✅ 与 F1 正交（test_capture_min_top_score.orthogonal_with_f1）
- F1（位置）剔除「在桥墩/防撞设施区」的目标
- F2（置信）剔除「位置对但模型不确定」的目标
- F3（锐度）剔除「已检测但帧模糊」的目标
- 三个过滤器无重叠覆盖，关闭任一仍工作

### ⚠️ 风险：远端小目标连续 3 帧 score < 0.7
- 罕见但可能：远端 100m 外的船 + 镜头快速移动 / 雨雾
- 缓解：CLI `--min-top-score 0.5` 可降级；design.md 已记录
- **建议 human reviewer 关注**：是否需要 `--min-top-score` 默认值改 0.5 而非 0.7

### ⚠️ 风险：score 与 NMS conf 的语义混淆
- NMS pre-filter conf=0.1f 是 NMS 算法内部的「候选保留阈值」（不是模型输出）
- best_det->score 是 NMS 后的最终分类分数（obj_conf * cls_conf）
- 两者不冲突，但新人可能误读；docstring 已说明

## Decision trace
- 不抬高 NMS conf 到 0.7（会让远/小目标整批丢失，影响面太大）
- 不用 score_candidate 加权代替硬地板（语义不清）
- 不用 NMS pre-filter conf 当 min_top_score（语义不同）

## Action items
- [ ] human reviewer 验证放置点与误伤风险评估
- [ ] 部署后 1 周观察真船 score 分布
- [ ] 如有 high-severity finding（远端真船被漏检），启动 fix 循环
