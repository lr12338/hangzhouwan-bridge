#!/usr/bin/env bash
# verify_release.sh <release_dir>
# 校验不可变 release 的完整性与自洽性：VERSION/manifest/sha256/venv 冒烟。
set -euo pipefail
REL="${1:-}"
if [[ -z "$REL" || ! -d "$REL" ]]; then
  echo "usage: verify_release.sh <release_dir>" >&2
  exit 2
fi
REL="$(cd "$REL" && pwd)"
ok=0
say(){ echo "  $1"; }

echo "==> verifying ${REL}"

# 必备文件
for f in VERSION manifest.json sha256sum.txt requirements.lock bridge_crossing venv; do
  if [[ ! -e "$REL/$f" ]]; then echo "  FAIL: missing $f"; ok=1; fi
done

# VERSION
if ! grep -q '^commit=' "$REL/VERSION" 2>/dev/null; then
  echo "  FAIL: VERSION malformed"; ok=1
else say "VERSION ok"; fi

# sha256 自洽（venv 不在清单内）
if ( cd "$REL" && sha256sum -c sha256sum.txt --quiet ); then
  say "sha256sum.txt ok"
else
  echo "  FAIL: sha256sum mismatch (release tampered or incomplete)"; ok=1
fi

# manifest 自洽
if "$REL/venv/bin/python3" - "$REL" <<'PY' 2>/dev/null; then say "manifest ok"; else echo "  FAIL: manifest invalid"; ok=1; fi
import json, os, sys, hashlib
rel = sys.argv[1]
m = json.load(open(os.path.join(rel, "manifest.json")))
sums = open(os.path.join(rel, "sha256sum.txt"), "rb").read()
assert hashlib.sha256(sums).hexdigest() == m["sha256sum_sha256"], "sha256sum_sha256 mismatch"
assert os.path.isfile(os.path.join(rel, "VERSION"))
print("manifest verified")
PY

# 源码可读性：daemon (hangzhouwan-business, group hangzhouwan) 必须能读 .py
_SRC_MODE="$(stat -c %a "$REL/bridge_crossing/__init__.py" 2>/dev/null || echo 0)"
if [[ $(( 8#${_SRC_MODE} & 044 )) -eq 0 ]]; then
  echo "  FAIL: bridge_crossing source mode=${_SRC_MODE} not readable by group/other (daemon cannot import)"; ok=1
else say "source readable (mode=${_SRC_MODE})"; fi

# venv 冒烟
if "$REL/venv/bin/python3" -c "import bridge_crossing.daemon, bridge_crossing.capture_trigger" 2>/dev/null; then
  say "venv import smoke ok"
else
  echo "  FAIL: venv import smoke"; ok=1
fi

# 不可变检查（文件模式不得含写位；root 会绕过 -w 判断，故用模式位）
MODE="$(stat -c %a "$REL/VERSION" 2>/dev/null || echo 777)"
if [[ $(( 8#$MODE & 0222 )) -ne 0 ]]; then
  echo "  WARN: VERSION mode=${MODE} is writable (release not immutable)"
fi

if [[ $ok -eq 0 ]]; then
  echo "==> VERIFY PASS: ${REL}"
  exit 0
else
  echo "==> VERIFY FAIL" >&2
  exit 1
fi
