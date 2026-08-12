# -*- coding: utf-8 -*-
"""门线单元测试。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.gate import GateLine


def _north_gate():
    return GateLine(
        bridge="north",
        down_lon=121.05417, down_lat=30.56808,
        nav_lon=121.04725,  nav_lat=30.56507,
        up_lon=121.03568,   up_lat=30.55877,
    )


def test_side_along_axis():
    """「下」点应在 -1 侧 (通航孔的下游侧)，「上」点应在 +1 侧。"""
    g = _north_gate()
    assert g.side(g.down_lon, g.down_lat) == -1
    assert g.side(g.up_lon, g.up_lat) == 1


def test_in_range_inside_and_outside():
    g = _north_gate()
    assert g.in_range(g.nav_lon, g.nav_lat)
    # 北下离通航孔约 740m，应在范围内 (range=1500)
    assert g.in_range(g.down_lon, g.down_lat)
    # 北上离通航孔约 1310m，仍在范围内
    assert g.in_range(g.up_lon, g.up_lat)
    # 上海外滩离通航孔 ~50km，应在范围外
    assert not g.in_range(121.4905, 31.2363)


def test_side_near_nav_hole_is_zero():
    """通航孔附近 (小带宽内) 应返回 0。"""
    g = GateLine(
        bridge="north",
        down_lon=121.05417, down_lat=30.56808,
        nav_lon=121.04725,  nav_lat=30.56507,
        up_lon=121.03568,   up_lat=30.55877,
        along_band_m=200.0,  # 加宽以确保
    )
    # 极靠近通航孔的合成点
    assert g.side(g.nav_lon, g.nav_lat) == 0


def test_perpendicular_filter():
    """远离桥轴方向的点应被 in_range 排除。"""
    g = _north_gate()
    # 桥轴方向 unit vector ~ (-0.86, -0.50)
    # 法向 ~ (0.50, -0.86) — 任意向法向偏移 1km
    # 取一个 2km 外法向的点 (位于桥轴 along=741 的位置，但 perp=2000m)
    import math
    nav_x, nav_y = 741.0, 0.0
    # 法向：rotate axis 90° CCW → (axis_dy, -axis_dx) = (-0.504, 0.864)
    nx, ny = g.axis_dy, -g.axis_dx
    # 走 2km 法向
    far_x, far_y = nav_x + 2000 * nx, nav_y + 2000 * ny
    # 还原为 (lon, lat) 比较复杂，简化为确认 in_range=False 的几何事实
    # 通过 inverse projection 测试
    from bridge_crossing.geo import local_meters
    # origin = down_lon/lat
    # 已知 down→nav 的米制坐标
    # 用逆向：先拿到 (nav_along, 0) 转换回 (lon, lat)
    along_pt = (g.nav_along, 0.0)
    # 沿轴移动到 0 perp 的点 + 法向 2000m
    px = along_pt[0] * g.axis_dx - along_pt[1] * g.axis_dy
    py = along_pt[0] * g.axis_dy + along_pt[1] * g.axis_dx
    far_px = px + 2000 * nx
    far_py = py + 2000 * ny
    # 还原 (lon, lat)
    from bridge_crossing.geo import _M_PER_DEG_LAT, _m_per_deg_lon
    far_lon = g.down_lon + far_px / _m_per_deg_lon(g.down_lat)
    far_lat = g.down_lat + far_py / _M_PER_DEG_LAT
    assert not g.in_range(far_lon, far_lat)
