# 设计：抓拍图片质量修复

## 1. 三个过滤器的协议

抓拍端对每一帧检测结果依次应用三道过滤器（与既有 vertical+displacement 串联）：

```
  Detection  ──┐
               ├─► [F1: forbidden + min_vertical_position]  (既有，loop 1 收紧)
               ├─► [F2: min_top_score ≥ 0.7]                (新增，loop 2)
               ▼
          best_det ──► 连续计数 + 候选窗口 + Top-N
                            │
                            ▼
                   [F3: min_sharpness ≥ 30.0]              (新增，loop 1)
                            │
                            ▼
                         save_jpeg
```

| 过滤器 | 字段 | 默认 | 放置点 | 作用 |
|---|---|---|---|---|
| F1 位置 | `min_vertical_position` / `forbidden_regions` | 0.45f / 空 | best_det 选定前 | 桥墩/防撞设施反射 |
| F2 置信 | `min_top_score` | 0.0f (关闭) / 0.7f (north) | best_det 选定后、consec++ 前 | 低置信误检 |
| F3 锐度 | `min_sharpness` | 0.0f (关闭) / 30.0f (north) | 候选 buffer 阶段 | 运动/压缩模糊帧 |

**正交性**：F1 砍位置错的，F2 砍分数低的，F3 砍画质差的。三个阈值独立可调；任一关闭其它仍工作。

## 2. compute_frame_sharpness (Sobel 3×3)

### 接口
```cpp
namespace hzw {
float compute_frame_sharpness(const uint8_t* rgb, int w, int h);
}
```

### 实现（src/capture/capture_core.cpp）
```cpp
// 灰度化: BT.601 luma = 0.299R + 0.587G + 0.114B
// Sobel 3x3 (Gx / Gy) 沿 W/H 计算 8 * (Gx² + Gy²) 求和
// 返回 sum / (w*h)，即每像素平均边缘能量
//   纯色 → 0
//   棋盘 / 强边 → 远 > 30
//   强边 + 高斯模糊后 → 显著下降但仍 > 30（敏感性验证）
// 零硬件依赖，可独立单测
```

### 阈值选择
- 经验值 30.0f：720p 棋盘图 sharpness 约 200~500，10x10 模糊后约 50~100，纯色=0
- north 桥写入 30.0f；south 维持 0.0f（默认关闭，行为不变）
- 通过 `--min-sharpness F` CLI 调

## 3. FrameCand + run_session 注入

```cpp
struct FrameCand {
  float score = -1.0f;
  float sharpness = 0.0f;     // 新增：候选写入时计算
  float bx1, by1, bx2, by2;
  int64_t ts_ms = 0;
  Image rgb;
};
```

```cpp
// run_session 候选评分循环里：
if (in_candidate_window) {
  Image rgb_full;
  bool conv_ok = bmcv.crop_to_rgb(vf.frame, 0, 0, src.width(), src.height(),
                                  rgb_full, berr, false);
  vf.release();
  if (conv_ok && rgb_full.valid()) {
    float sharp = compute_frame_sharpness(rgb_full.data, src.width(), src.height());
    if (sharp < bc->min_sharpness) {
      if (getenv("HZW_CAPTURE_DEBUG"))
        std::fprintf(stderr, "DBG | sharp reject: sharpness=%.1f < min=%.1f\n",
                     sharp, bc->min_sharpness);
      // 不入 candidates
    } else {
      FrameCand fc;
      fc.score = sc.score;
      fc.sharpness = sharp;
      // ... 同既有
      candidates.push_back(std::move(fc));
    }
  }
}
```

### Top-N 加权（小幅锐利帧偏好）
```cpp
std::sort(candidates.begin(), candidates.end(),
          [](const FrameCand& a, const FrameCand& b) {
            float wa = a.score * (1.0f + std::log1p(std::max(0.0f, a.sharpness - 30.0f) / 30.0f));
            float wb = b.score * (1.0f + std::log1p(std::max(0.0f, b.sharpness - 30.0f) / 30.0f));
            return wa > wb;
          });
// sharpness=30 → 加权 ×1.0
// sharpness=60 → 加权 ×1.69（log(2) 上限）
// 不会让模糊帧（<30）胜出
```

## 4. min_top_score 置信度地板

### 放置点（核心设计决策）
放在 `best_det` 选定**之后**、`consecutive_count++` **之前**：

```cpp
if (best_det) {
  // F2: 置信度地板（新增）
  if (!bc->disable_motion_filter && bc->min_top_score > 0.0f &&
      best_det->score < bc->min_top_score) {
    if (getenv("HZW_CAPTURE_DEBUG"))
      std::fprintf(stderr, "DBG | low_conf reject: score=%.3f < min_top_score=%.3f\n",
                   best_det->score, bc->min_top_score);
    vf.release();
    continue;
  }
  // 既有：运动验证 + 方向一致性
  ...
  consecutive_count++;
}
```

### 设计权衡
- **不**抬高 NMS pre-filter `conf=0.1f → 0.7f`：
  - NMS 预过滤直接砍批，远/小目标（≈100×40 像素，score 0.3-0.5）会整批丢失
  - 抬高 NMS 预过滤的副作用面积太大
- **不**把 min_top_score 加到 score_candidate 的权重：
  - 加权后 score 高的低分框仍可能胜出（只是被压低）
  - 硬地板更直观、更易验证
- 选「best_det 选定后」而非「NMS 之前」：
  - NMS 仍用 0.1f（兜底低分候选），best_det 在 valid_roi + F1 通过后的最高分
  - 0.7f 地板只阻挡「即使位置正确但模型也不确定」的误检

### 误伤风险
- 真实过桥船通常 score 0.85-0.99（5+ 像素检测），0.7f 地板不会误伤
- 远/小目标（远端 first-frame）可能 score 0.5-0.7
  - **缓解**：在 candidate_window_ms（1500ms）内有 5+ 次推理机会，单帧低分不会漏检；
  - 仍连续 3 帧都 < 0.7 → 候选窗口不进入 → 该目标确实低置信，**合理**漏检
- 真流量部署后如出现「真船 score 0.5-0.7」案例 → 临时降级 `--min-top-score 0.5`

## 5. forbidden region + vertical (loop 1 收紧)

### 既有 `point_in_forbidden` (capture_core.cpp:47)
```cpp
bool CaptureRoi::point_in_forbidden(double nx, double ny) const {
  for (auto& r : forbidden) {
    if (nx >= r[0] && nx <= r[2] && ny >= r[1] && ny <= r[3]) return true;
  }
  return false;
}
```
逻辑已正确，loop 1 **不**改实现，只注入配置 + 写 ctest。

### north 桥配置
```cpp
make_bridge_cfg("north"):
  bc.forbidden_regions = {{0.0, 0.45, 0.32, 0.85}}  // 左下角桥墩/防撞设施反射区
  bc.min_vertical_position = 0.55f                   // 0.45→0.55
  bc.min_sharpness = 30.0f                           // loop 1
  bc.min_top_score = 0.7f                            // loop 2
```

### south 桥配置
维持既有 default (0.45f / 空 / 0.0f / 0.0f) — 无 false detection 证据，不动。

## 6. CLI 注入

```bash
bridge_capture_app \
  --forbidden-region 0.0,0.45,0.32,0.85 \    # 可重复
  --min-vertical 0.55 \
  --min-sharpness 30.0 \
  --min-top-score 0.7
```

- `--forbidden-region x1,y1,x2,y2` 可多次调用（多个矩形）
- `--min-vertical / --min-sharpness / --min-top-score` 单值（north/south 同步覆盖；如需 per-bridge 拆 flag，下一 loop 再加）
- 生产环境**不**显式调用，配置固化在 `make_bridge_cfg`

## 7. ctest 设计

### test_capture_frame_sharpness（无硬件依赖）
1. 100×100 纯色 RGB（255,255,255） → sharpness 接近 0（< 1.0）
2. 100×100 棋盘（黑/白 8×8 块） → sharpness 远 > 30（> 200）
3. 100×100 棋盘 + 5×5 高斯模糊（手写 conv）→ sharpness 显著下降但仍 > 30
4. 阈值 30 过滤逻辑：sharpness=20.0 → reject；sharpness=40.0 → accept

### test_capture_forbidden_region（复用 capture_core 现有 ROI 框架）
1. `roi.forbidden = {{0.0, 0.45, 0.32, 0.85}}`
2. `point_in_forbidden(0.15, 0.6)` → true
3. `point_in_forbidden(0.5, 0.6)` → false
4. `point_in_forbidden(0.32, 0.5)` → false（边界外缘，按 in_rect 严格 ≤）
5. `point_in_forbidden(0.0, 0.45)` → true（边界内含）

### test_capture_min_top_score
1. `best_det.score=0.85, min_top_score=0.7` → accept（不 reject）
2. `best_det.score=0.65, min_top_score=0.7` → reject（continue）
3. `best_det.score=0.69, min_top_score=0.7` → reject（严格 ≥）
4. `best_det.score=0.5, min_top_score=0.0` → accept（关闭）
5. 验证 reject 时 consecutive_count 不增加 + 不进入 candidate_window

## 8. 部署

- capture release v5.1-capture-quality
- `tools/release/build_release.sh` → `tools/release/verify_release.sh` → `tools/release/activate_release.sh --operational-recovery`
- 60s smoke（复用 capture-reliability 同模式，result code 预期 10/0）
- `systemctl restart hangzhouwan-bridge`（不需要，桥端无改动）
- 等 ≥1 次 north 真实抓拍 → 抽样验证 gate 6

## 9. 风险与权衡

| 决策 | 风险 | 缓解 |
|---|---|---|
| min_top_score=0.7 放在 best_det 之后 | 真船远端首帧 score 0.5-0.7 会被误伤 | candidate_window 1500ms 多次推理兜底；deployment 后观察；可 CLI 降级 |
| NMS pre-filter conf 维持 0.1f | 低分误检会进 NMS 候选 | F2 地板 + F1 位置过滤双兜底 |
| min_sharpness=30.0f 经验值 | 阈值偏严 → 暗光场景锐利帧也被砍 | 720p 棋盘 ~200-500，余量充足；可通过 `--min-sharpness` 调 |
| Top-N 加权 +log1p 0.69 上限 | 加权效果有限 | 主要是排序 tie-break，不是「锐利帧 vs 模糊帧」分胜负（<30 已 reject） |
| forbidden 区域 (0.0,0.45,0.32,0.85) | nx=0.32 边界 | 严格 ≤ in_rect，nx=0.32 不命中（已在 ctest 验证） |
| north 专属配置 | south 桥若有同类误检需独立处理 | `--forbidden-region` CLI 已为 south 留入口 |

## 10. 不在本次范围

- YOLOv7 bmodel 替换 / 重训
- 视频流源 / RTSP 配置
- ROI 校准 (P5) — geometry 重新对齐
- south 桥（无 false detection 证据）
- 桥端 (hangzhouwan-bridge) 代码改动
- 3 reviewer 流程（capture 质量参数微调，沿用 capture-reliability 的 loop 4 评审模板）
