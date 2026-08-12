#!/usr/bin/env bash
# activate_release.sh <release_dir>
# 原子切换 /opt/hangzhouwan-bridge/current -> release，保留 previous，可回滚。
# 不自动 restart 服务（由调用方显式 systemctl restart hangzhouwan-bridge.service）。
set -euo pipefail
FORCE=0
[[ "${1:-}" == "--force" ]] && { FORCE=1; shift; }
REL="${1:-}"
if [[ -z "$REL" || ! -d "$REL" ]]; then
  echo "usage: activate_release.sh [--force] <release_dir>" >&2
  exit 2
fi
RELEASE_ROOT="${BRIDGE_RELEASE_ROOT:-/opt/hangzhouwan-bridge}"
REL="$(cd "$REL" && pwd)"
CUR="${RELEASE_ROOT}/current"
PREV="${RELEASE_ROOT}/previous"

# 校验 release 通过
SELF_DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ $FORCE -ne 1 ]]; then
  if ! "$SELF_DIR/verify_release.sh" "$REL"; then
    echo "ERROR: release verification failed; refusing to activate (use --force for legacy/emergency rollback)" >&2
    exit 1
  fi
else
  echo "==> --force: skipping verify (legacy/emergency)"
fi

OLD="$(readlink -f "$CUR" 2>/dev/null || true)"
echo "==> activating ${REL}"
echo "    current -> ${OLD:-<none>}"

# 保留 previous
if [[ -n "$OLD" && "$OLD" != "$REL" ]]; then
  ln -sfn "$OLD" "$PREV"
  echo "    previous -> ${OLD}"
fi

# 原子切换 current（先写临时符号链接再 mv）
TMP="${RELEASE_ROOT}/.current.tmp.$$"
ln -sfn "$REL" "$TMP"
mv -Tf "$TMP" "$CUR"
echo "==> current -> ${REL}"
if [[ -n "$OLD" && "$OLD" != "$REL" ]]; then
  echo "    rollback: activate_release.sh ${OLD}"
else
  echo "    (no previous to rollback to)"
fi
