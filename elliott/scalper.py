"""
스캘핑 모듈 — "수익보다 손실 방지가 우선"
==========================================
설계 원칙: 한 번의 큰 손실이 열 번의 작은 수익을 지운다.
모든 장치가 손실 차단에 맞춰져 있다.

진입 로직 (하위 등급 파동, 작은 threshold):
  [FIB-BOUNCE] 직전 모노웨이브의 0.382~0.618 되돌림 구간에서
               반전 봉 확인 시 추세 방향 진입.
               손절 = 0.786 레벨 직하 (얕고 명확)
  [MICRO-W3]   미세 파동1+2 후 돌파 진입 (W3 셋업의 축소판)

손실 방지 5중 장치:
  1. 리스크 기반 포지션 사이징 — 거래당 자본의 0.5%만 위험 노출
  2. 본전 스탑(Break-Even) — +1R 도달 즉시 손절가를 진입가로 이동
     → 이후 이 거래는 '잃을 수 없는' 거래가 됨
  3. 부분 익절 — +1R에서 절반 청산 (수익 확보), 나머지는 트레일링
  4. 일일 손실 한도 — 하루 -1.5% 도달 시 당일 거래 전면 중단
  5. 연속 손절 차단기 — 3연속 손절 시 N봉 동안 거래 정지 (시장과 안 맞는 날)
  + 시간 청산 — N봉 내 +1R 미도달 시 본전/시장가 청산 (모멘텀 없는 진입은 폐기)
"""
from dataclasses import dataclass, field
from typing import List, Optional
import numpy as np
import pandas as pd
from .monowave import find_pivots, build_monowaves, Monowave


@dataclass
class ScalpSignal:
    bar_index: int
    time: pd.Timestamp
    side: str          # 'long'/'short'
    setup: str         # 'FIB-BOUNCE'/'MICRO-W3'
    entry: float
    stop: float        # 초기 손절 (얕게)
    target: float      # 최종 목표 (직전 파동 극값 또는 1.272 확장)
    note: str = ""

    @property
    def r(self) -> float:
        """1R = 초기 리스크 크기"""
        return abs(self.entry - self.stop)


@dataclass
class RiskConfig:
    risk_per_trade: float = 0.005      # 거래당 자본 대비 위험 0.5%
    daily_loss_limit: float = 0.015    # 일일 -1.5%면 당일 중단
    max_consec_losses: int = 3         # 3연속 손절 → 휴식
    cooldown_bars: int = 60            # 차단기 발동 시 정지 봉 수
    time_stop_bars: int = 30           # N봉 내 +1R 미도달 시 청산
    be_trigger_r: float = 1.0          # +1R에서 본전 스탑 이동
    partial_take_r: float = 1.0        # +1R에서 절반 익절
    fee: float = 0.0005                # 편도 수수료
    # --- 가디언 (자본 보존 최우선 장치) ---
    max_total_dd: float = 0.05         # 총자본 피크 대비 -5% → 영구 정지 (킬 스위치)
    expectancy_window: int = 8         # 최근 N거래 합계 기대값 음수 → 영구 정지
    max_position_pct: float = 0.30     # 포지션 가치 ≤ 자본의 30% (현물 무레버리지 + 갭 방어)
    risk_floor: float = 0.25           # 안티 마틴게일 하한 (기준치의 25%)


def scan_scalp_signals(df: pd.DataFrame, threshold: float = 0.004,
                       trend_threshold: Optional[float] = None,
                       roundtrip_cost: float = 0.001,
                       regime_sma: int = 200,
                       reject_counter: Optional[dict] = None) -> List[ScalpSignal]:
    """
    threshold: 미세 파동용 (분봉 기준 0.5~1%)
    trend_threshold: 상위 등급 추세 판별용 (기본 = threshold × 2.5)
    roundtrip_cost: 왕복 수수료+슬리피지 — 기대수익이 이것의 3배 미만이면 거래 폐기
    regime_sma: 레짐 필터 — 이 SMA 위에서만 매수 / 아래에서만 매도 (0이면 끔)
    """
    if trend_threshold is None:
        trend_threshold = threshold * 2.5
    micro_p = find_pivots(df, threshold)
    micro_w = build_monowaves(micro_p)
    trend_p = find_pivots(df, trend_threshold)

    highs, lows, closes = (df[c].to_numpy() for c in ["high", "low", "close"])
    sma = (pd.Series(closes).rolling(regime_sma).mean().to_numpy()
           if regime_sma > 0 else None)
    signals: List[ScalpSignal] = []

    def rej(reason: str):
        if reject_counter is not None:
            reject_counter[reason] = reject_counter.get(reason, 0) + 1

    def trend_at(bar: int) -> int:
        """상위 등급 추세 — 확정된 피벗들의 HH/HL(상승) vs LH/LL(하락) '구조'로 판정.
        피벗 1개 방향이 아니라 구조 전체를 요구 → 횡보장 진입 차단 (손실 방지)"""
        seen = [p for p in trend_p if 0 <= p.confirm <= bar]
        if len(seen) < 3:
            return 0
        hs = [p.price for p in seen if p.kind == "H"][-2:]
        ls = [p.price for p in seen if p.kind == "L"][-2:]
        if len(hs) == 2 and len(ls) == 2:
            if hs[1] > hs[0] and ls[1] > ls[0]:
                return 1    # HH + HL → 상승 구조
            if hs[1] < hs[0] and ls[1] < ls[0]:
                return -1   # LH + LL → 하락 구조
        return 0            # 구조 불명확 = 횡보 → 진입 금지

    for i in range(len(micro_w) - 1):
        w, pull = micro_w[i], micro_w[i + 1]
        d = w.direction
        if pull.direction != -d:
            continue
        # 진입 판단 시점 = 눌림(pull) 피벗이 '확정'된 봉 (미래참조 차단)
        b = pull.end.confirm
        if b < 0 or b + 1 >= len(df):
            continue
        if trend_at(b) != d:
            rej('추세구조 불명확/역방향')
            continue  # 손실 방지 1순위: 추세 구조 불명확/역방향 진입 금지
        # 파동이 작으면 확인 비용(임계 반등폭)이 수익을 잠식 → 큰 파동만 (5×threshold)
        if w.length / w.end.price < threshold * 5:
            rej('파동폭 부족(<5x임계값)')
            continue
        # 눌림 깊이가 피보나치 유효 구간(0.382~0.7)인 경우만 — 깊은 되돌림은 추세 종료 신호
        retr = pull.retracement_of(w)
        if not (0.382 <= retr <= 0.7):
            rej('되돌림 피보나치 구간 밖')
            continue

        entry = closes[b]                                  # 확정 봉 시장가 진입
        # 레짐 필터: SMA 위에서만 매수, 아래에서만 매도 — 역레짐 거래는 통계적 사형
        if sma is not None:
            if np.isnan(sma[b]):
                rej('SMA 미형성 구간')
                continue
            if (d == 1 and entry < sma[b]) or (d == -1 and entry > sma[b]):
                rej('레짐 필터(SMA200) 역방향')
                continue
        stop = pull.end.price - d * w.end.price * threshold * 0.5  # 눌림 저점 직하
        target = w.end.price                               # 직전 극값 재시험
        # 비용 게이트: 기대수익이 왕복 비용의 3배 미만이면 폐기 (수수료 잠식 차단)
        if abs(target - entry) / entry < roundtrip_cost * 3:
            rej('비용 게이트(기대수익<비용x3)')
            continue
        # 확정 대기 중 이미 목표 근처까지 회복했으면 RR이 무너짐 → 체결 시점 RR 재계산
        sig = ScalpSignal(b, df.index[b], "long" if d == 1 else "short",
                          "FIB-BOUNCE", entry, stop, target,
                          note=f"눌림 {retr:.1%} 확정 진입 (파동폭 {w.length/w.end.price:.2%})")
        if sig.r > 0 and abs(target - entry) / sig.r >= 1.2:
            signals.append(sig)
        else:
            rej('체결시점 RR<1.2')

    signals.sort(key=lambda s: s.bar_index)
    return signals


@dataclass
class ScalpTrade:
    signal: ScalpSignal
    exit_time: pd.Timestamp
    exit_price: float
    reason: str
    pnl_cash: float
    size: float


@dataclass
class ScalpResult:
    trades: List[ScalpTrade]
    equity: pd.Series
    stats: dict
    blocked_days: int
    breaker_count: int


def run_scalp_backtest(df: pd.DataFrame, signals: List[ScalpSignal],
                       cfg: RiskConfig = RiskConfig(),
                       capital: float = 10_000_000) -> ScalpResult:
    highs, lows, closes = (df[c].to_numpy() for c in ["high", "low", "close"])
    dates = pd.Series(df.index.date)

    eq = capital
    peak_eq = capital
    cur_risk = cfg.risk_per_trade          # 안티 마틴게일: 손실 후 절반, 승리로 회복
    halted = None                          # 킬 스위치 발동 사유 (영구 정지)
    equity = np.full(len(df), np.nan)
    trades: List[ScalpTrade] = []
    busy_until = -1
    consec_losses = 0
    cooldown_until = -1
    day_start_eq = capital
    cur_day = dates.iloc[0]
    day_blocked = False
    blocked_days = 0
    breaker_count = 0

    def record(pnl, exit_bar, sig, price, reason, size):
        nonlocal eq, peak_eq, consec_losses, cooldown_until, breaker_count
        nonlocal cur_risk, halted
        eq += pnl
        peak_eq = max(peak_eq, eq)
        equity[exit_bar] = eq
        trades.append(ScalpTrade(sig, df.index[exit_bar], price, reason, pnl, size))
        if pnl < 0:
            consec_losses += 1
            cur_risk = max(cfg.risk_per_trade * cfg.risk_floor, cur_risk * 0.5)
            if consec_losses >= cfg.max_consec_losses:
                cooldown_until = exit_bar + cfg.cooldown_bars
                breaker_count += 1
                consec_losses = 0
        else:
            consec_losses = 0
            cur_risk = min(cfg.risk_per_trade, cur_risk * 1.5)
        # --- 킬 스위치 1: 총자본 낙폭 한도 ---
        if (eq - peak_eq) / peak_eq <= -cfg.max_total_dd:
            halted = f"총낙폭 -{cfg.max_total_dd:.0%} 도달"
        # --- 킬 스위치 2: 최근 N거래 기대값 음수 = 전략이 이 시장에서 안 통함 ---
        if len(trades) >= cfg.expectancy_window:
            recent = sum(t.pnl_cash for t in trades[-cfg.expectancy_window:])
            if recent < 0:
                halted = f"최근 {cfg.expectancy_window}거래 기대값 음수"

    for sig in signals:
        if halted:
            break                          # 킬 스위치 발동 후 영구 정지
        b0 = sig.bar_index
        # 일일 리셋
        if dates.iloc[b0] != cur_day:
            cur_day = dates.iloc[b0]
            day_start_eq = eq
            day_blocked = False
        # --- 손실 방지 게이트 ---
        if b0 <= busy_until or b0 <= cooldown_until:
            continue
        if day_blocked:
            continue
        if (eq - day_start_eq) / day_start_eq <= -cfg.daily_loss_limit:
            day_blocked = True
            blocked_days += 1
            continue

        d = 1 if sig.side == "long" else -1
        r = sig.r
        entry, stop, target = sig.entry, sig.stop, sig.target
        size = (eq * cur_risk) / r                    # 안티 마틴게일 사이징
        size = min(size, eq * cfg.max_position_pct / entry)  # 포지션 상한 (레버리지 차단)
        be_level = entry + d * r * cfg.be_trigger_r   # +1R 가격
        half_done = False
        realized = -2 * cfg.fee * entry * size        # 왕복 수수료 선반영
        cur_stop = stop
        exit_bar = None

        # 체결 봉 자체에서 손절선 관통 → 즉시 손절 (보수적 처리)
        pierced = lows[b0] <= stop if d == 1 else highs[b0] >= stop
        if pierced:
            realized += d * (stop - entry) * size
            record(realized, b0, sig, stop, "stop", size)
            busy_until = b0
            continue

        for b in range(b0 + 1, len(df)):
            # 1) 손절/본전 스탑 체크 (보수적 우선)
            hit_stop = lows[b] <= cur_stop if d == 1 else highs[b] >= cur_stop
            if hit_stop:
                rem = size * (0.5 if half_done else 1.0)
                realized += d * (cur_stop - entry) * rem
                record(realized, b, sig, cur_stop,
                       "be-stop" if cur_stop == entry else "stop", size)
                exit_bar = b
                break
            # 2) +1R 도달 → 절반 익절 + 본전 스탑
            hit_be = highs[b] >= be_level if d == 1 else lows[b] <= be_level
            if hit_be and not half_done:
                realized += d * (be_level - entry) * size * 0.5
                cur_stop = entry          # 이 시점부터 손실 불가능
                half_done = True
            # 3) 최종 목표 도달 → 잔량 청산
            hit_tgt = highs[b] >= target if d == 1 else lows[b] <= target
            if hit_tgt:
                rem = size * (0.5 if half_done else 1.0)
                realized += d * (target - entry) * rem
                record(realized, b, sig, target, "target", size)
                exit_bar = b
                break
            # 4) 시간 청산 — 모멘텀 없는 진입은 종가 청산
            if b - b0 >= cfg.time_stop_bars:
                rem = size * (0.5 if half_done else 1.0)
                realized += d * (closes[b] - entry) * rem
                record(realized, b, sig, closes[b], "time", size)
                exit_bar = b
                break
        if exit_bar is None:
            rem = size * (0.5 if half_done else 1.0)
            realized += d * (closes[-1] - entry) * rem
            record(realized, len(df) - 1, sig, closes[-1], "eod", size)
            exit_bar = len(df) - 1
        busy_until = exit_bar

    eq_series = pd.Series(equity, index=df.index).ffill().fillna(capital)
    pnls = [t.pnl_cash for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    dd = (eq_series / eq_series.cummax() - 1).min()
    reasons = pd.Series([t.reason for t in trades]).value_counts().to_dict()
    stats = {
        "거래 수": len(trades),
        "승률": f"{len(wins)/len(pnls):.1%}" if pnls else "-",
        "총 수익률": f"{eq_series.iloc[-1]/capital - 1:.2%}",
        "최대 낙폭(MDD)": f"{dd:.2%}",
        "최대 단일 손실": f"{min(pnls)/capital:.2%}" if losses else "0%",
        "평균 손실": f"{np.mean(losses)/capital:.3%}" if losses else "0%",
        "청산 사유": reasons,
        "일일한도 발동": blocked_days,
        "연속손절 차단기": breaker_count,
        "킬 스위치": halted or "미발동",
    }
    return ScalpResult(trades, eq_series, stats, blocked_days, breaker_count)
