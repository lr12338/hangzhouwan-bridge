# -*- coding: utf-8 -*-
"""地理计算单元测试。"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bridge_crossing.geo import (
    dms_to_decimal,
    haversine_m,
    local_meters,
    project_onto_axis,
)


def test_dms_to_decimal_basic():
    assert abs(dms_to_decimal("30°34.085′N") - 30.568083) < 1e-4
    assert abs(dms_to_decimal("121°3.250′E") - 121.054167) < 1e-4
    # 负值
    assert dms_to_decimal("30°00.000′S") < 0
    assert dms_to_decimal("120°00.000′W") < 0


def test_haversine_zero():
    assert haversine_m(121.0, 30.0, 121.0, 30.0) < 1e-6


def test_haversine_known():
    # 上海外滩 (121.4905, 31.2363) -> 陆家嘴 (121.5054, 31.2396) ≈ 1.5km
    d = haversine_m(121.4905, 31.2363, 121.5054, 31.2396)
    assert 1400 < d < 1600


def test_local_meters():
    x, y = local_meters(121.05417, 30.56808, 121.05417, 30.56808)
    assert abs(x) < 1e-6 and abs(y) < 1e-6
    x, y = local_meters(121.05417, 30.56818, 121.05417, 30.56808)
    # 纬度增加 0.0001 度 ≈ 11.1m，向北为正
    assert abs(y - 11.1) < 0.5
    assert abs(x) < 0.5


def test_project_onto_axis_along():
    along, perp = project_onto_axis(
        121.05417, 30.56808,
        121.05417, 30.56808,
        1.0, 0.0,  # 桥轴指向正东
    )
    assert abs(along) < 1e-3 and abs(perp) < 1e-3
