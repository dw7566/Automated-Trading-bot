"""
매매 신호 생성
==============
엘리어트 이론의 실전 강점: "카운트가 무효화되는 가격"이 명확하므로
손절가가 이론적으로 정의된다.

구현 전략 (가장 승률 높은 셋업 2가지):

  [W3 셋업] 파동1(상승) + 파동2(0.382~0.786 되돌림) 확인 후,
            가격이 파동1 고점을 돌파하면 매수 → 파동3 탑승
            손절: 파동2 저점 (R1 위반 = 카운트 무효)
            목표: 파동1의 1.618배 확장

  [C-END 셋업] 충격파 5파 완성 후 A-B-C 지그재그 조정이
            파동4 영역 / 0.382~0.618 되돌림 구간에서 마무리되면
            추세 방향 재진입
            손절: 충격파 시작점
"""
from dataclasses import dataclass
from typing import List, Optional
import pandas as pd
from .monowave import Monowave, find_pivots, build_monowaves
from .rules import check_impulse, check_zigzag, fib_targets


@dataclass
class Signal:
    time: pd.Timestamp
    bar_index: int
    side: str            # 'long' / 'short'
    setup: str           # 'W3' / 'C-END'
    entry: float
    stop: float
    target: float
    confidence: float    # 규칙/가이드라인 부합 점수
    note: str = ""

    @property
    def rr(self) -> float:
        risk = abs(self.entry - self.stop)
        reward = abs(self.target - self.entry)
        return reward / risk if risk > 0 else 0.0


def scan_signals(df: pd.DataFrame, threshold: float = 0.03,
                 min_confidence: float = 0.3, min_rr: float = 1.5) -> List[Signal]:
    """
    전체 데이터에서 파동 구조를 읽고 신호 목록 생성.
    미래 참조 방지: 신호 시점은 항상 '돌파 확인 봉'으로 잡는다.
    """
    pivots = find_pivots(df, threshold)
    waves = build_monowaves(pivots)
    signals: List[Signal] = []

    closes = df["close"].to_numpy()
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()

    for i in range(1, len(waves)):
        w1, w2 = waves[i - 1], waves[i]
        d = w1.direction
        if w2.direction != -d:
            continue
        r = w2.retracement_of(w1)
        # 파동2 후보: 황금 되돌림 구간 & 100% 미만 (R1)
        if not (0.382 <= r <= 0.786):
            continue

        # 파동2 종료 후 → 파동1 극값 돌파 시점 탐색 (확인 진입)
        trigger = w1.end.price
        stop = w2.end.price
        start_bar = w2.end.index + 1
        # 다음 피벗 전까지의 구간에서 돌파 탐색
        end_bar = waves[i + 1].end.index if i + 1 < len(waves) else len(df) - 1

        for b in range(start_bar, min(end_bar + 1, len(df))):
            broke = highs[b] > trigger if d == 1 else lows[b] < trigger
            # 돌파 전 손절 선이탈 → 셋업 무효
            invalid = lows[b] < stop if d == 1 else highs[b] > stop
            if invalid:
                break
            if broke:
                targets = fib_targets(w1, w2.end.price, d)
                target = targets["T2 (1.618x)"]
                # 신뢰도: 되돌림이 0.5~0.618 중심부일수록 가점
                conf = 0.4 + (0.3 if 0.5 <= r <= 0.618 else 0.0)
                # 직전 5파가 유효 충격파의 1·2파인지 컨텍스트 확인 (가점)
                if i >= 5:
                    ctx = check_impulse(waves[i - 5:i])
                    if ctx.valid:
                        conf += 0.3 * ctx.score
                sig = Signal(
                    time=df.index[b], bar_index=b,
                    side="long" if d == 1 else "short",
                    setup="W3", entry=trigger, stop=stop,
                    target=target, confidence=round(min(conf, 1.0), 2),
                    note=f"파동2 되돌림 {r:.1%}, 손절=R1 무효화 지점",
                )
                if sig.confidence >= min_confidence and sig.rr >= min_rr:
                    signals.append(sig)
                break

    # C-END 셋업: 충격파 + 지그재그 조정 완성 탐색
    for i in range(7, len(waves)):
        imp, corr = waves[i - 7:i - 2], waves[i - 2:i + 1]
        chk = check_impulse(imp)
        if not (chk.valid and check_zigzag(corr)):
            continue
        d = imp[0].direction
        imp_len = abs(imp[4].end.price - imp[0].start.price)
        corr_len = abs(corr[2].end.price - imp[4].end.price)
        rr_ratio = corr_len / imp_len if imp_len else 0
        if not (0.382 <= rr_ratio <= 0.786):
            continue
        b = corr[2].end.index + 1
        if b >= len(df):
            continue
        entry = closes[b]
        stop = imp[0].start.price
        target = imp[4].end.price  # 1차 목표: 직전 충격파 고/저점 재시험
        sig = Signal(
            time=df.index[b], bar_index=b,
            side="long" if d == 1 else "short",
            setup="C-END", entry=entry, stop=stop, target=target,
            confidence=round(0.4 + 0.4 * chk.score, 2),
            note=f"5파 충격 + ABC 조정 {rr_ratio:.1%} 되돌림 완료",
        )
        if sig.confidence >= min_confidence and sig.rr >= min_rr:
            signals.append(sig)

    signals.sort(key=lambda s: s.bar_index)
    return signals
