# TODO: 抓拍图片质量修复

依赖：loop 1 → loop 2 → loop 3 → loop 4 串行；loop 1 内 sharp + forbidden 可同步实现。

## Loop 1: Sharpness filter + Forbidden region
- [ ] capture_core.h 加 `compute_frame_sharpness(const uint8_t*, int, int)` 声明
- [ ] capture_core.cpp 实现 Sobel 3×3（8×Gx²+Gy² 求平均）
- [ ] capture_core.h `BridgeCaptureConfig::min_sharpness = 30.0f` 字段
- [ ] capture_core.h `FrameCand::sharpness = 0.0f` 字段
- [ ] capture_engine.cpp::run_session 候选评分循环里填 `fc.sharpness`
- [ ] capture_engine.cpp::run_session sharpness < min_sharpness 跳过 + `DBG | sharp reject` 日志
- [ ] capture_engine.cpp::run_session Top-N 排序用 sharpness 加权
- [ ] bridge_capture_app.cpp `make_bridge_cfg("north")` 写入 `forbidden_regions` + `min_vertical_position=0.55f`
- [ ] bridge_capture_app.cpp 新增 `--forbidden-region x1,y1,x2,y2` CLI（可多次）
- [ ] bridge_capture_app.cpp 新增 `--min-sharpness F` CLI
- [ ] tests/unit_cpp/test_capture_frame_sharpness.cpp 4 case
- [ ] tests/unit_cpp/test_capture_forbidden_region.cpp 5 case
- [ ] CMakeLists.txt 新增 2 个 test target
- [ ] ctest 25/25 pass
- [ ] git commit (capture 端)
- [ ] 推 release v5.1-sharp-forbidden

## Loop 2: min_top_score 置信度地板
- [ ] capture_core.h `BridgeCaptureConfig::min_top_score = 0.7f` 字段
- [ ] capture_engine.cpp::run_session best_det 选定后、consecutive_count++ 之前加 F2 检查
- [ ] capture_engine.cpp::run_session `DBG | low_conf reject: score=%.3f < min_top_score=%.3f` 日志
- [ ] bridge_capture_app.cpp `make_bridge_cfg("north")` 写入 `min_top_score=0.7f`
- [ ] bridge_capture_app.cpp 新增 `--min-top-score F` CLI
- [ ] tests/unit_cpp/test_capture_min_top_score.cpp 5 case
- [ ] CMakeLists.txt 新增 1 个 test target
- [ ] ctest 26/26 pass
- [ ] git commit (capture 端)
- [ ] 推 release v5.1-capture-quality

## Loop 3: 部署 + smoke + 真流量抓拍
- [ ] `tools/release/build_release.sh` 打 v5.1-capture-quality 包
- [ ] `tools/release/verify_release.sh` 校验
- [ ] `tools/release/activate_release.sh --operational-recovery` 激活
- [ ] 60s smoke（result code 预期 10/0）
- [ ] `systemctl status hangzhouwan-bridge`（无需 restart，桥端无改动）
- [ ] 等 ≥1 次 north 真实抓拍
- [ ] 验证 box 坐标 nx ≥ 0.32 + ny ≥ 0.55 + score ≥ 0.7
- [ ] 验证模糊帧不入 ready/

## Loop 4: 评审 + lessons
- [ ] mkdir -p reviews
- [ ] reviewer 1: sharpness 实现正确性 + Sobel 边界
- [ ] reviewer 2: min_top_score 放置点 + 误伤风险
- [ ] reviewer 3: north 专属配置 + 部署兼容性
- [ ] 收集 review 报告至 reviews/{1,2,3}-*.md
- [ ] 修复高 severity（≤ 3 轮 fix/re-review）
- [ ] lessons.md 累积 reusable rules
- [ ] state.md 标记 6/6 gates 100%
- [ ] 桥端 commit "docs(goal): capture-quality 完成 — 6/6 gates, 3 reviewers Pass"

## 总进度
- [ ] Loop 1 完成
- [ ] Loop 2 完成
- [ ] Loop 3 完成
- [ ] Loop 4 完成
