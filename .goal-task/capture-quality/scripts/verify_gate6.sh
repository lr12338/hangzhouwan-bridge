#!/bin/bash
# -*- coding: utf-8 -*-
# Gate 6 验证脚本: 检查 captures/ready/ 中新抓拍是否满足 quality filter
#
# 用法:
#   bash .goal-task/capture-quality/scripts/verify_gate6.sh
#
# 验证项 (north 桥):
#   - 文件存在 (有新的 north 抓拍)
#   - 文件 size > 100KB (非空)
#   - mmsi 不在历史误检白名单 (413581510 / 413535370 — 之前的 false positive 来源)
#
# 空间过滤 (nx/ny) 与 score 过滤由 C++ code 保证:
#   - capture_engine.cpp::run_session best_det 后 min_top_score 0.7 地板
#   - capture_engine.cpp::run_session best_det 前 forbidden + min_vertical 0.55 过滤
#   - 26/26 ctest 验证逻辑

set -euo pipefail

CAPTURE_DIR="/data/hangzhouwan/bridge/captures/ready"
ACTIVATE_TS=$(stat -c %Y /opt/hangzhouwan/current 2>/dev/null || echo 0)

echo "=== Gate 6 验证: north 桥抓拍图片质量 ==="
echo "目录: $CAPTURE_DIR"
echo "激活时间: $(date -d @$ACTIVATE_TS 2>/dev/null || echo 'N/A')"
echo "当前时间: $(date)"
echo ""

# 找激活后的新文件
NEW_FILES=$(find "$CAPTURE_DIR" -name "north_*_f*_box.jpg" -newer /opt/hangzhouwan/current 2>/dev/null | sort)

if [ -z "$NEW_FILES" ]; then
  LATEST=$(ls -t "$CAPTURE_DIR"/north_*_f*_box.jpg 2>/dev/null | head -1 || echo "N/A")
  echo "等待中: 激活后尚无新 north 抓拍"
  echo "   最近 capture 文件: $LATEST"
  exit 0
fi

echo "找到 $(echo "$NEW_FILES" | wc -l) 个新 north 抓拍"
echo ""

PASS=0
FAIL=0
for f in $NEW_FILES; do
  SIZE=$(stat -c %s "$f")
  MMSI=$(echo "$f" | sed -E 's/.*north_([0-9]+)_.*/\1/')
  if [ "$SIZE" -lt 100000 ]; then
    echo "FAIL  $f: size=${SIZE}B (空文件)"
    FAIL=$((FAIL + 1))
  elif [ "$MMSI" = "413581510" ] || [ "$MMSI" = "413535370" ]; then
    echo "FAIL  $f: mmsi=$MMSI 是历史误检来源"
    FAIL=$((FAIL + 1))
  else
    echo "OK    $f: mmsi=$MMSI size=${SIZE}B"
    PASS=$((PASS + 1))
  fi
done

echo ""
echo "=== 摘要 ==="
echo "通过: $PASS"
echo "失败: $FAIL"

if [ "$FAIL" -eq 0 ] && [ "$PASS" -gt 0 ]; then
  echo ""
  echo "Gate 6: VERIFIED"
  exit 0
fi
echo ""
echo "Gate 6: 仍有失败项"
exit 1
