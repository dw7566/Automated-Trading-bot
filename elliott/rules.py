"""
엘리어트 파동 규칙 검증
=======================
충격파(Impulse)의 3대 절대 규칙 + 닐리가 강조하는 피보나치 관계/되돌림
조건을 코드화한다. 규칙 위반 가격 = 카운트 무효화 지점 = 손절가로 직결되는
것이 이 이론을 매매에 쓰는 핵심 장점이다.

절대 규칙 (상승 충격파 기준):
  R1. 파동2는 파동1의 시작점을 하회할 수 없다 (되돌림 < 100%)
  R2. 파동3은 파동 1·3·5 중 가장 짧을 수 없다
  R3. 파동4는 파동1의 가격 영역과 겹칠 수 없다
가이드라인:
  G1. 파동 1·3·5 중 하나는 '연장(extension)'된다 (보통 1.618배 이상)
  G2. 교대(alternation): 파동2와 파동4는 깊이/형태가 다르다
  G3. 파동2 되돌림은 보통 0.382~0.786, 파동4는 0.236~0.5
"""
from dataclasses import dataclass, field
from typing import List, Optional
from .monowave import Monowave

# 피보나치 상수
FIB = {
    "0.236": 0.236, "0.382": 0.382, "0.5": 0.5,
    "0.618": 0.618, "0.786": 0.786,
    "1.0": 1.0, "1.272": 1.272, "1.618": 1.618, "2.618": 2.618,
}


@dataclass
class ImpulseCheck:
    valid: bool
    violations: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    score: float = 0.0   # 가이드라인 부합도 (0~1) — 높을수록 '교과서적' 카운트


def check_impulse(waves: List[Monowave]) -> ImpulseCheck:
    """
    연속된 모노웨이브 5개가 충격파 1~5에 해당하는지 검증.
    상승/하락 충격파 모두 지원 (첫 파동 방향 기준).
    """
    if len(waves) != 5:
        return ImpulseCheck(False, ["파동 5개 필요"])

    w1, w2, w3, w4, w5 = waves
    d = w1.direction
    # 방향 교대 확인: 1,3,5 같은 방향 / 2,4 반대 방향
    if not (w3.direction == d and w5.direction == d
            and w2.direction == -d and w4.direction == -d):
        return ImpulseCheck(False, ["파동 방향 배열이 충격파 형태가 아님"])

    violations, notes, score = [], [], 0.0

    # R1: 파동2 되돌림 < 100%
    r2 = w2.retracement_of(w1)
    if r2 >= 1.0:
        violations.append(f"R1 위반: 파동2 되돌림 {r2:.1%} ≥ 100%")

    # R2: 파동3은 가장 짧을 수 없음
    if w3.length <= w1.length and w3.length <= w5.length:
        violations.append("R2 위반: 파동3이 가장 짧음")

    # R3: 파동4와 파동1 영역 겹침 금지
    if d == 1:
        if w4.end.price <= w1.end.price:
            violations.append("R3 위반: 파동4가 파동1 고점 아래로 침범")
    else:
        if w4.end.price >= w1.end.price:
            violations.append("R3 위반: 파동4가 파동1 저점 위로 침범")

    if violations:
        return ImpulseCheck(False, violations)

    # --- 가이드라인 점수 (매매 신호의 신뢰도 가중치로 사용) ---
    # G1: 연장 파동 존재
    lengths = [w1.length, w3.length, w5.length]
    if max(lengths) >= 1.618 * sorted(lengths)[1]:
        score += 0.3
        notes.append("G1 충족: 연장 파동 존재")
    # G3: 파동2 되돌림 황금 구간
    if 0.382 <= r2 <= 0.786:
        score += 0.3
        notes.append(f"G3 충족: 파동2 되돌림 {r2:.1%}")
    r4 = w4.retracement_of(w3)
    if 0.236 <= r4 <= 0.5:
        score += 0.2
        notes.append(f"G3 충족: 파동4 되돌림 {r4:.1%}")
    # G2: 교대 (되돌림 깊이 차이 30% 이상이면 교대로 간주)
    if abs(r2 - r4) >= 0.2:
        score += 0.2
        notes.append("G2 충족: 파동2/4 교대")

    return ImpulseCheck(True, [], notes, round(score, 2))


def check_zigzag(waves: List[Monowave]) -> bool:
    """조정파 지그재그(A-B-C, 5-3-5) 근사 검증: B 되돌림이 A의 61.8% 이하."""
    if len(waves) != 3:
        return False
    a, b, c = waves
    if not (b.direction == -a.direction and c.direction == a.direction):
        return False
    rb = b.retracement_of(a)
    return rb <= 0.618 and c.length >= 0.618 * a.length


def check_flat(waves: List[Monowave]) -> bool:
    """플랫(3-3-5) 근사 검증: B가 A의 81% 이상 되돌림 (닐리 기준)."""
    if len(waves) != 3:
        return False
    a, b, c = waves
    if not (b.direction == -a.direction and c.direction == a.direction):
        return False
    return b.retracement_of(a) >= 0.81


def fib_targets(w1: Monowave, w2_end_price: float, direction: int) -> dict:
    """파동1·2 확정 후 파동3 피보나치 확장 목표가."""
    return {
        "T1 (1.0x)": w2_end_price + direction * w1.length * 1.0,
        "T2 (1.618x)": w2_end_price + direction * w1.length * 1.618,
        "T3 (2.618x)": w2_end_price + direction * w1.length * 2.618,
    }
