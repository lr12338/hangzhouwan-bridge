# -*- coding: utf-8 -*-
"""虚拟门线：在「通航孔/通航口」处与桥轴垂直的直线。

语义：
  - 桥轴 = 从「下」到「上」的方向向量 (米制)。
  - 门线 = 垂直于桥轴、过通航孔的直线，附 ``half_width_m`` 容差带。
  - 船相对于门线的「侧」按 **沿桥轴投影** 判定：
        side = -1 表示船在通航孔的下游侧 (along < nav_along)
        side = +1 表示船在通航孔的上游侧 (along > nav_along)
        side =  0 表示船在通航孔附近 (|along - nav_along| <= along_band_m)
    之所以用沿轴而不是垂直轴，是因为船舶通过桥墩是沿轴方向运动。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Tuple

from .geo import haversine_m, project_onto_axis, local_meters


@dataclass
class GateLine:
    bridge: str
    down_lon: float
    down_lat: float
    nav_lon: float
    nav_lat: float
    up_lon: float
    up_lat: float
    half_width_m: float = 600.0      # 容差带垂直方向半宽
    range_along_axis_m: float = 1500.0  # 沿桥轴合理活动区
    along_band_m: float = 50.0       # 通航孔附近的小带宽 (避免数值抖动)

    axis_dx: float = 0.0
    axis_dy: float = 0.0
    axis_len_m: float = 0.0
    nav_along: float = 0.0

    def __post_init__(self) -> None:
        # 米制方向向量 (从 down 指向 up)
        mx, my = local_meters(self.up_lon, self.up_lat, self.down_lon, self.down_lat)
        total = math.hypot(mx, my)
        self.axis_len_m = total
        if total <= 0:
            self.axis_dx, self.axis_dy = 1.0, 0.0
        else:
            self.axis_dx = mx / total
            self.axis_dy = my / total
        self.nav_along, _ = project_onto_axis(
            self.nav_lon, self.nav_lat,
            self.down_lon, self.down_lat,
            self.axis_dx, self.axis_dy,
        )

    # ---- 查询 ----
    def side(self, lon: float, lat: float) -> int:
        """返回 -1 (下端一侧) / +1 (上端一侧) / 0 (通航孔附近)。"""
        along, _ = project_onto_axis(
            lon, lat,
            self.down_lon, self.down_lat,
            self.axis_dx, self.axis_dy,
        )
        diff = along - self.nav_along
        if diff < -self.along_band_m:
            return -1
        if diff > self.along_band_m:
            return +1
        return 0

    def in_range(self, lon: float, lat: float) -> bool:
        """点是否在合理活动区内 (沿桥轴方向 nav±range 且 |perp| <= half_width_m*2)。"""
        along, perp = project_onto_axis(
            lon, lat,
            self.down_lon, self.down_lat,
            self.axis_dx, self.axis_dy,
        )
        if abs(along - self.nav_along) > self.range_along_axis_m:
            return False
        # 防止远离桥轴的点参与
        if abs(perp) > self.half_width_m * 2:
            return False
        return True

    def projection(self, lon: float, lat: float) -> Tuple[float, float]:
        return project_onto_axis(
            lon, lat,
            self.down_lon, self.down_lat,
            self.axis_dx, self.axis_dy,
        )
