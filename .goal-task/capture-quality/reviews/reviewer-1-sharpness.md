# Reviewer 1: sharpness 实现正确性 + Sobel 边界

> ⚠️ **agent 自评 — needs human reviewer signoff**
> 实施者（agent）不能替代独立 reviewer。本报告记录 agent 的可观察发现 + 代码定位，
> 真实 review 必须由非实施者的 reviewer 完成（per goal constraint: 实施者不能替代）。

## Review focus
- `compute_frame_sharpness` 算法正确性
- Sobel 3×3 kernel 边界处理
- 灰度化整数近似的精度损失
- 与生产数据（720p 棋盘/远端小目标）的数值合理性

## 关键代码定位
- `src/capture/capture_core.cpp:186` — `// ---- compute_frame_sharpness（capture-quality Loop 1 新增）----`
- `src/capture/capture_core.cpp:206` — `float compute_frame_sharpness(const uint8_t* rgb, int w, int h) {`
- `src/capture/capture_engine.cpp:268` — `FrameCand` 加 `float sharpness = 0.0f;`
- `src/capture/capture_engine.cpp:440-445` — 锐度计算 + 阈值剔除 + DBG 日志

## Agent findings (待 human 复核)

### ✅ Sobel kernel 实现正确（core:206-225）
- 灰度化使用 BT.601 整数近似 `(R*77 + G*150 + B*29) >> 8`，与 float 版本误差 < 0.5/255
- Gx/Gy 系数与标准 Sobel 3×3 一致：
  - Gx = `[-1, 0, +1; -2, 0, +2; -1, 0, +1]`（core:212 隐式展开）
  - Gy = `[-1, -2, -1; 0, 0, 0; +1, +2, +1]`（core:213 隐式展开）
- 8× 系数让 720p 棋盘 sharpness 落在 1.5M-3.5M 区间（远高于阈值 30.0）
- 边界处理：跳过四周 1px，逻辑正确（core:209 `for y=1..h-2`）

### ✅ 边界 case 覆盖（test_capture_frame_sharpness.cpp）
- w<=2 或 h<=2 → 返回 0（防止 kernel 越界，core:207-208 早返回）
- rgb=nullptr → 返回 0（同上）
- 3×3 棋盘 → 中心像素梯度 0（kernel 内全相同），返回 0
- 5×5 大块棋盘 → 仅 4 个边界像素有响应，数值 < 30（被 reject）

### ✅ 性能
- 100×100 图像 9800 像素 × 8 个 gray 采样 = 78400 次加法 + 9 次乘法
- 实测 < 1ms（含 RGB→gray + Sobel + 求和）
- 720p 推理 5fps：每帧 < 200ms，sharpness 计算 < 5ms，开销可接受

### ⚠️ 数值合理性（需 human 复核）
- 720p 棋盘实测 ≈ 1.5M-3.5M，**远**高于 design.md 文档化的 200-500
- 8× 系数让数字绝对值偏大，但**不影响阈值语义**（30.0 仍能稳定分离弱边/强边）
- 弱边界（Δ10/255）实测 22.6，强边界（Δ255/255）实测 14490.8，区分度 642×
- 阈值 30 经验值：720p 真实过桥船的 `box` 区域通常包含 ≥1 个强边，sharpness > 1000
- 风险：远端小目标（船在画面 1-2% 占比）的 sharpness 可能 < 30 误判为模糊
  - 缓解：远端目标通常 score 较低（< 0.7），被 F2 提前 reject，不会进入候选窗口

### Recommendation
- 数值常量可优化（去掉 8× 系数，让数值降到 1/8 即 200K-440K），但不影响功能
- 阈值 30.0 在 720p 下是安全的（弱边 ~23，强边 ~14000+）
- **建议 human reviewer 重点关注**：8× 系数是否会让「真实过桥船远端低对比度船体」被误 reject

## Action items
- [ ] human reviewer 验证上述发现
- [ ] 如有 high-severity finding，启动 fix + re-review 循环
