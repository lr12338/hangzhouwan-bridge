# -*- coding: utf-8 -*-
"""测试用 Stub 数据源：注入预定义的 AIS 记录序列。"""
from __future__ import annotations

from typing import Iterator, List

from ..models import AisRecord
from . import AisSource


class StubAisSource(AisSource):
    def __init__(self, records: List[AisRecord], loop: bool = False) -> None:
        self.records = list(records)
        self.loop = bool(loop)
        self._idx = 0

    def stream(self) -> Iterator[AisRecord]:
        while True:
            while self._idx < len(self.records):
                yield self.records[self._idx]
                self._idx += 1
            if not self.loop:
                return
            self._idx = 0
