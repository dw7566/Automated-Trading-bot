"""
모노웨이브(Monowave) 추출
=========================
닐리 방법론의 출발점: 가격 움직임을 방향이 바뀌지 않는 최소 단위
파동(모노웨이브)으로 분해한다. 실무적으로는 ZigZag 피벗 알고리즘으로
구현하며, 임계 되돌림 비율(threshold) 이상 반전될 때만 새 파동으로 인정한다.
"""
from dataclasses import dataclass
from typing import List
import numpy as np
import pandas as pd


@dataclass
class Pivot:
    index: int          # 데이터프레임 상 위치 (극값 발생 시점)
    time: pd.Timestamp
    price: float
    kind: str           # 'H' (고점) 또는 'L' (저점)
    confirm: int = -1   # 피벗이 '확정'된 봉 (반전이 임계치를 넘은 시점) — 미래참조 방지용


@dataclass
class Monowave:
    start: Pivot
    end: Pivot

    @property
    def direction(self) -> int:
        return 1 if self.end.price > self.start.price else -1

    @property
    def length(self) -> float:
        return abs(self.end.price - self.start.price)

    @property
    def duration(self) -> int:
        return self.end.index - self.start.index

    def retracement_of(self, prev: "Monowave") -> float:
        """이전 파동 대비 되돌림 비율 (닐리의 '되돌림 규칙' 기초값)"""
        if prev.length == 0:
            return np.nan
        return self.length / prev.length


def find_pivots(df: pd.DataFrame, threshold: float = 0.03) -> List[Pivot]:
    """
    ZigZag 피벗 탐지. threshold: 반전으로 인정할 최소 변화율 (예: 0.03 = 3%)
    df는 'high', 'low' 컬럼을 가진 OHLC 데이터.
    """
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    times = df.index

    pivots: List[Pivot] = []
    trend = 0  # 0: 미정, 1: 상승, -1: 하락
    last_h_i, last_h = 0, highs[0]
    last_l_i, last_l = 0, lows[0]

    for i in range(1, len(df)):
        if trend >= 0:  # 상승 추세 중이거나 미정 → 고점 갱신 추적
            if highs[i] > last_h:
                last_h_i, last_h = i, highs[i]
            if lows[i] < last_h * (1 - threshold):  # 고점 대비 임계 하락 → 반전
                pivots.append(Pivot(last_h_i, times[last_h_i], last_h, "H", i))
                trend = -1
                last_l_i, last_l = i, lows[i]
                continue
        if trend <= 0:  # 하락 추세 중이거나 미정 → 저점 갱신 추적
            if lows[i] < last_l:
                last_l_i, last_l = i, lows[i]
            if highs[i] > last_l * (1 + threshold):  # 저점 대비 임계 상승 → 반전
                pivots.append(Pivot(last_l_i, times[last_l_i], last_l, "L", i))
                trend = 1
                last_h_i, last_h = i, highs[i]

    # 마지막 미확정 피벗 추가 (현재 진행 중인 파동의 끝)
    if trend == 1:
        pivots.append(Pivot(last_h_i, times[last_h_i], last_h, "H", len(df) - 1))
    elif trend == -1:
        pivots.append(Pivot(last_l_i, times[last_l_i], last_l, "L", len(df) - 1))

    return pivots


def build_monowaves(pivots: List[Pivot]) -> List[Monowave]:
    return [Monowave(pivots[i], pivots[i + 1]) for i in range(len(pivots) - 1)]
