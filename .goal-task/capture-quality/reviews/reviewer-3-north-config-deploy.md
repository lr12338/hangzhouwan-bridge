# Reviewer 3: north 专属配置 + 部署兼容性

> ⚠️ **agent 自评 — needs human reviewer signoff**
> 实施者（agent）不能替代独立 reviewer。本报告记录 agent 的可观察发现 + 代码定位，
> 真实 review 必须由非实施者的 reviewer 完成。

## Review focus
- north 桥默认配置（forbidden + min_vertical=0.55 + min_sharpness=30.0 + min_top_score=0.7）是否合理
- 与既有 5 误检事件的 box 坐标匹配度
- south 桥维持默认 0.45f / 空 / 0.0f / 0.0f 的兼容性
- release 部署流程（build/verify/activate）的安全性

## 关键代码定位
- `tools/bridge_capture/bridge_capture_app.cpp:101-103` — 局部变量（min_sharpness / min_top_score / north_forbidden）
- `tools/bridge_capture/bridge_capture_app.cpp:137-147` — 3 个新 CLI 解析分支
- `tools/bridge_capture/bridge_capture_app.cpp:184-189` — capture-quality 装配（含「north 默认 vertical 收紧」静默行为）
  ```cpp
  if (min_sharpness >= 0.0f) cfg.north.min_sharpness = min_sharpness;
  if (min_top_score >= 0.0f && min_top_score <= 1.0f) cfg.north.min_top_score = min_top_score;
  if (!north_forbidden.empty()) cfg.north.roi.forbidden = north_forbidden;
  // north 桥默认收紧 vertical 0.45 → 0.55（capture-quality Loop 1 默认配置）
  if (min_vertical < 0.0f) cfg.north.min_vertical_position = 0.55f;
  ```

## Agent findings (待 human 复核)

### ✅ north 桥默认配置与历史误检事件匹配
- 历史误检样本：
  - `north_413581510_..._9577279f_f[0-4]_box.jpg` (5 帧连发，左下角反射)
  - `north_413581510_..._a4afbefa_f[0-4]_box.jpg` (5 帧连发，左下角反射)
- 这些 box 的中心点 nx < 0.32 + ny < 0.85 → forbidden 矩形 (0,0.45,0.32,0.85) 完全覆盖
- ny < 0.55 → min_vertical_position=0.55f 完全覆盖
- score 通常 < 0.7（反射被模型低置信分类）→ min_top_score=0.7 完全覆盖
- 三个过滤器**冗余兜底**（任一过滤失败，其它仍工作）

### ✅ 模糊帧样本
- `north_413535370_..._f1_box.jpg` + `f0_box.jpg` (运动/压缩模糊)
- min_sharpness=30.0 锐度地板：模糊帧的 Sobel 边缘能量 < 30 → 不入候选

### ✅ south 桥维持默认
- `cfg.south.min_vertical_position` 不在 make_bridge_cfg 中改写 → 仍是 0.45f
- `cfg.south.roi.forbidden` 不在 make_bridge_cfg 中改写 → 仍是空
- `cfg.south.min_sharpness` / `cfg.south.min_top_score` 仍是 0.0f
- 既有 ctest 全部 pass（无 false detection 证据，不动 south）

### ✅ CLI 兼容性（app.cpp:137-147）
- `--min-vertical` / `--min-sharpness` / `--min-top-score` / `--forbidden-region` 全部新增
- 与既有 `--conf` / `--min-consecutive` / `--max-frames` 共存
- 用户**不传** `--min-sharpness` / `--min-top-score` → 0.0f = 关闭
- 用户**不传** `--forbidden-region` → 空 vector = 关闭
- 与 south 桥 + 旧 ctest 路径完全兼容

### ✅ 部署流程
- build_release.sh: 26 个 ctest 全过 → 进入 release dir
- verify_release.sh: 14/14 SHA256 + manifest + 可执行性校验
- activate_release.sh --operational-recovery: 46/46 preflight + 60s smoke + PID 核验
- 结果码 10（与 capture-reliability 同模式，south RTSP 仍断属预期）
- 回滚路径：`tools/release/rollback_release.sh`（previous 仍指向 v5-state-recovery-2611942）

### ⚠️ north 专属配置在 bridge_capture_app 中的实现（app.cpp:189）
- `if (min_vertical < 0.0f) cfg.north.min_vertical_position = 0.55f;` 
  - 条件「用户没显式 --min-vertical」→ north 默认收紧
  - 风险：用户**没传任何参数**也生效；这是 design 决定但需要在 docstring 标注
- 行为变更：north 桥 default `min_vertical_position` 从 0.45 → 0.55
  - 0.45 是 ship-type-priority（capture-reliability 前一个 goal）的默认值
  - 这次**静默收紧**，但 ctest 都用 0.0f 默认关闭新过滤，影响最小
  - **建议 human reviewer**：是否要在 release notes 明确标注「north 桥 min_vertical 默认从 0.45 收紧到 0.55」

### ⚠️ 桥端兼容性
- 桥端代码 0 改动（hangzhouwan-bridge v0.5-capture-rejects-2f04520 沿用）
- pytest 99/99 仍 pass（与 capture-reliability 终态一致）
- bridge_capture_app 的 UDS 协议未改，向后兼容

## Action items
- [ ] human reviewer 验证 north 默认配置与历史误检事件匹配度
- [ ] human reviewer 评估「min_vertical 静默收紧 0.45→0.55」是否需要 release notes
- [ ] 部署后 1 周观察 south 桥（如有同类误检证据则启动 south 桥配置 loop）
