"""
보조 신호 생성기 — RSI 반전 + 이평선 교차 (레짐 결합)
=======================================================
엘리엇 파동 신호(scalper.py)는 희귀해서 하루 3건이 안 나온다.
이 모듈은 더 자주 발생하는 진입 신호를 ScalpSignal 형식으로 추가 공급한다.

전략 근거 (크크리 trading guide + 자체 백테스트):
  · 박스권(횡보)에서는 RSI 과매도/과매수 반전이 잘 먹힌다
  · 추세장에서는 이동평균 교차(추세 추종)가 잘 먹힌다
  · 그래서 레짐을 먼저 판별하고, 구간에 맞는 신호만 사용한다

⚠ 빈번한 신호 = 자동으로 수익이 아니다. 이 신호들도 반드시
  백테스트(backtest_aux.py)로 기대값 양수를 확인한 뒤 봇에 쓸 것.

손절/목표는 ATR 배수로 설정 → 손익비(rr)를 명시적으로 통제.
"""
from typing import List, Optional
import numpy as np
import pandas as pd

from .scalper import ScalpSignal


def _rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    delta = np.diff(close, prepend=close[0])
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    # Wilder 평활
    rs = np.full_like(close, np.nan)
    avg_g = np.mean(gain[1:period + 1]) if len(gain) > period else np.nan
    avg_l = np.mean(loss[1:period + 1]) if len(loss) > period else np.nan
    for i in range(period + 1, len(close)):
        avg_g = (avg_g * (period - 1) + gain[i]) / period
        avg_l = (avg_l * (period - 1) + loss[i]) / period
        rs[i] = 100 - 100 / (1 + (avg_g / avg_l if avg_l > 0 else np.inf))
    return rs


def _atr(high, low, close, period=14):
    tr = np.maximum(high[1:] - low[1:],
                    np.maximum(np.abs(high[1:] - close[:-1]),
                               np.abs(low[1:] - close[:-1])))
    atr = np.full_like(close, np.nan)
    if len(tr) >= period:
        a = np.mean(tr[:period])
        atr[period] = a
        for i in range(period + 1, len(close)):
            a = (a * (period - 1) + tr[i - 1]) / period
            atr[i] = a
    return atr


def scan_aux_signals(df: pd.DataFrame,
                     rsi_period: int = 14,
                     rsi_os: float = 30.0, rsi_ob: float = 70.0,
                     ema_fast: int = 9, ema_slow: int = 21,
                     regime_sma: int = 100,
                     adx_trend: float = 0.015,   # SMA 기울기 임계(추세 판별)
                     atr_period: int = 14,
                     atr_stop: float = 1.2,      # 손절 = 진입 ± atr_stop*ATR
                     rr: float = 2.0,            # 목표 = 손절거리 * rr
                     allow_short: bool = True,
                     skip_ema_short: bool = True,  # EMA숏 교차 제외(백테스트: -0.24R)
                     trend_filter: str = "off",  # 역추세 필터: off/slope/price/both
                     trend_sma: int = 500,       # 장기 추세 SMA 길이
                     reject_counter: Optional[dict] = None) -> List[ScalpSignal]:
    """
    레짐 판별 후 신호 생성:
      · 추세장(SMA 기울기 큼): EMA 골든/데드 크로스 → 추세 방향 진입
      · 박스권(SMA 평탄): RSI가 과매도 상향돌파(롱)/과매수 하향돌파(숏)
    손절은 ATR 배수, 목표는 손절거리 × rr 로 손익비 고정.
    """
    n = len(df)
    out: List[ScalpSignal] = []
    if n < max(regime_sma, ema_slow, rsi_period, atr_period) + 5:
        return out

    close = df["close"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    idx = df.index

    rsi = _rsi(close, rsi_period)
    atr = _atr(high, low, close, atr_period)
    ema_f = pd.Series(close).ewm(span=ema_fast, adjust=False).mean().to_numpy()
    ema_s = pd.Series(close).ewm(span=ema_slow, adjust=False).mean().to_numpy()
    sma = pd.Series(close).rolling(regime_sma).mean().to_numpy()
    lsma = (pd.Series(close).rolling(trend_sma).mean().to_numpy()
            if trend_filter != "off" and trend_sma > 0 else None)

    def rej(reason):
        if reject_counter is not None:
            reject_counter[reason] = reject_counter.get(reason, 0) + 1

    for b in range(max(regime_sma, ema_slow, rsi_period, atr_period) + 1, n):
        if np.isnan(atr[b]) or atr[b] <= 0 or np.isnan(sma[b]) \
                or np.isnan(rsi[b]) or np.isnan(rsi[b - 1]):
            continue
        price = close[b]
        a = atr[b]

        # --- 레짐 판별: SMA 기울기(최근 regime_sma의 변화율) ---
        slope = (sma[b] - sma[b - regime_sma // 2]) / sma[b - regime_sma // 2] \
            if b >= regime_sma // 2 and sma[b - regime_sma // 2] > 0 else 0.0
        trending = abs(slope) >= adx_trend

        side = None
        setup = None
        if trending:
            # 추세장: EMA 교차 + 추세 방향 일치
            crossed_up = ema_f[b] > ema_s[b] and ema_f[b - 1] <= ema_s[b - 1]
            crossed_dn = ema_f[b] < ema_s[b] and ema_f[b - 1] >= ema_s[b - 1]
            if crossed_up and slope > 0:
                side, setup = "long", "EMA-CROSS"
            elif crossed_dn and slope < 0 and allow_short and not skip_ema_short:
                side, setup = "short", "EMA-CROSS"
            else:
                rej("추세장-교차없음")
                continue
        else:
            # 박스권: RSI 반전 (과매도 상향돌파 / 과매수 하향돌파)
            os_cross = rsi[b - 1] <= rsi_os and rsi[b] > rsi_os
            ob_cross = rsi[b - 1] >= rsi_ob and rsi[b] < rsi_ob
            if os_cross:
                side, setup = "long", "RSI-REV"
            elif ob_cross and allow_short:
                side, setup = "short", "RSI-REV"
            else:
                rej("박스권-RSI반전없음")
                continue

        d = 1 if side == "long" else -1

        # === 역추세 필터 (양방향 대칭): 추세 거스르는 진입 차단 ===
        if lsma is not None and not np.isnan(lsma[b]):
            price_above = price > lsma[b]
            j = trend_sma // 4
            lslope = ((lsma[b] - lsma[b - j]) / lsma[b - j]
                      if b >= j and lsma[b - j] > 0 else 0.0)
            slope_up = lslope > 0
            if trend_filter == "price":
                ok = (d == 1 and price_above) or (d == -1 and not price_above)
            elif trend_filter == "slope":
                ok = (d == 1 and slope_up) or (d == -1 and not slope_up)
            elif trend_filter == "both":
                ok = ((d == 1 and price_above and slope_up) or
                      (d == -1 and not price_above and not slope_up))
            else:
                ok = True
            if not ok:
                rej("역추세 필터 차단(%s)" % ("롱" if d == 1 else "숏"))
                continue

        stop = price - d * atr_stop * a
        target = price + d * (atr_stop * a) * rr
        if (d == 1 and stop >= price) or (d == -1 and stop <= price):
            rej("손절 방향 오류")
            continue
        regime_txt = f"추세({slope:+.1%})" if trending else "박스권"
        out.append(ScalpSignal(
            bar_index=b, time=idx[b], side=side, setup=setup,
            entry=price, stop=round(stop, 8), target=round(target, 8),
            note=f"{setup} {regime_txt} RSI{rsi[b]:.0f} ATR{a:.4g} rr{rr:g}"))
    return out
