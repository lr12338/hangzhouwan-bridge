# -*- coding: utf-8 -*-
"""systemd 单元回归测试：hangzhouwan-bridge.service 不得重新声明
RuntimeDirectory=hangzhouwan，否则会夺走共享 /run/hangzhouwan 的所有权
(改为 hangzhouwan-business:hangzhouwan 0750)，破坏 video-health.sock 创建。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

UNIT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "systemd", "hangzhouwan-bridge.service",
)


def _active_lines(path):
    lines = []
    for raw in open(path):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


def test_no_runtime_directory_claim():
    lines = _active_lines(UNIT)
    offenders = [ln for ln in lines if ln.startswith("RuntimeDirectory")]
    assert not offenders, (
        "hangzhouwan-bridge.service must NOT declare RuntimeDirectory=hangzhouwan; "
        "/run/hangzhouwan is shared and managed by /etc/tmpfiles.d/hangzhouwan.conf. "
        f"Found: {offenders}"
    )


def test_runtime_directory_preserved_as_comment():
    """修复应以注释形式保留，说明历史事故，防止未来误加回。"""
    text = open(UNIT).read()
    assert "RuntimeDirectory=hangzhouwan" in text, "应保留注释说明为何移除 RuntimeDirectory"


def test_readwrite_paths_includes_shared_dir():
    lines = _active_lines(UNIT)
    assert any(ln.startswith("ReadWritePaths=/run/hangzhouwan") for ln in lines), (
        "bridge 需对共享 /run/hangzhouwan 有写权限以创建 bridge.sock"
    )
