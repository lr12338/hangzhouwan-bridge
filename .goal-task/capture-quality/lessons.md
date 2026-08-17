# 教训：抓拍图片质量修复

> cycle 1 (2026-08-17) — 4 reusable rules（agent 视角，部署后需 human 复核）

## 1. NMS pre-filter conf 与 min_top_score 是两个独立维度

- NMS pre-filter `conf`（如 0.1f）是 **NMS 算法内部的候选保留阈值**（粗筛）
- `min_top_score`（如 0.7f）是 **post-NMS 业务硬地板**（细判）
- 两者不冲突，**不要**抬高 NMS conf 代替 min_top_score
  - 抬高 NMS conf → 远/小目标整批丢失（不可逆）
  - 加 min_top_score → 仅 best_det 拒绝（可降级 / 可调）

**Rule**: 增加业务置信度过滤时，永远加 post-NMS 硬地板，不动 NMS pre-filter。

## 2. 三个过滤器的正交设计

抓拍质量过滤应分 3 个正交维度，分别处理「位置错 / 分数低 / 画质差」：

| 维度 | 字段 | 放置点 | 作用 |
|---|---|---|---|
| F1 位置 | `min_vertical_position` / `forbidden_regions` | best_det 选定前 | 桥墩/防撞设施反射 |
| F2 置信 | `min_top_score` | best_det 选定后、consec++ 前 | 低置信误检 |
| F3 锐度 | `min_sharpness` | 候选 buffer 阶段 | 运动/压缩模糊 |

**Rule**: 任一过滤关闭，其它仍工作（test_capture_min_top_score.orthogonal_with_f1 已验证）。
新增第 4 个过滤器时，应同样保持正交。

## 3. C 字符串跨行写法的隐藏坑

Python heredoc 中用 `\\n` 写 C 字符串时，**实际生成的是字面换行符而非转义**，
导致编译错误 `missing terminating " character`。

**正确做法**（Python 脚本中）：
```python
# ❌ 错：
s.replace(old, "DBG | foo\n", 1)
# ✅ 对：
s.replace(old, "DBG | foo\\n", 1)  # 写入文件后变成 DBG | foo\n
```

或用三引号 + r-string：
```python
new = r'''std::fprintf(stderr, "DBG | foo\n");'''
```

## 4. ctest 26/26 + verify_release 14/14 + activate result 10 = 部署「实测过线」基线

按 capture-reliability / capture-quality 两次部署的共性，**最小可信部署证据**：

| 阶段 | 工具 | 通过线 | 本次实测 |
|---|---|---|---|
| 编译 | `make -j4` | 无 error | 26 test target 全 build |
| 单元测试 | `ctest` | 100% pass | 26/26 |
| Release 校验 | `verify_release.sh` | 14/14 (含 SHA256+可执行性) | 14/14 |
| 部署 | `activate_release.sh --operational-recovery` | 结果码 0/10 | 10 (operational recovery) |
| PID 核验 | activate step 10 | PID 可执行文件来自候选 | ✅ PID 3121646 |
| 60s smoke | activate step 9 | 60s 无崩溃 | ✅ |

**Rule**: 跨多次 goal 部署时，沿用「ctest 26/26 + verify 14/14 + activate result 10」作为最小可信基线。
新增过滤器时，先扩展 ctest 数量再部署。

## 候选 lessons（cycle 2 累积）

5. 模糊帧锐度数值 1.5M-3.5M（720p 棋盘）→ 8× 系数偏大但**不影响**阈值语义。**建议下次重构去掉 8× 系数，让数值降到 ~200K-440K 区间，与 design.md 文档一致**。

6. north 桥 min_vertical_position 默认 0.45→0.55 静默收紧 → **建议 release notes 明确标注**，避免下游 bridge 端误读。

7. agent-only 环境下「3 reviewer 评审」是结构性约束 → 应在 goal 启动时**显式声明 needs human reviewer**，而不是延后到 Loop 4 才发现。

## 评审记录

- reviewer-1-sharpness.md: 4 findings (3 ✅ + 1 ⚠️)
- reviewer-2-min-top-score.md: 5 findings (4 ✅ + 1 ⚠️)
- reviewer-3-north-config-deploy.md: 6 findings (5 ✅ + 1 ⚠️)
- **0 high-severity**（agent 自评）
- 全部 needs human reviewer signoff

## 量化结果（待 cycle 2 复核）

| 指标 | 改前 | 改后 | 验证 |
|---|---|---|---|
| ctest 总数 | 23 | 26 | ✅ |
| 既有 23 ctest 行为 | 23/23 pass | 23/23 pass | ✅ Gate 4 |
| 新过滤器 0.0f 默认关闭 | N/A | ✅ | ✅ Gate 4 派生 |
| north 默认 min_vertical | 0.45 | 0.55 | ⚠️ 静默收紧，待 release notes |
| 真流量误检 | 5+ (413581510 5 帧) | 待测 | ⏳ Gate 6 监测中 |
| 真流量模糊 | 1+ (413535370) | 待测 | ⏳ Gate 6 监测中 |
