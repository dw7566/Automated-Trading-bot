"""
백테스트 엔진
=============
신호 목록을 받아 봉 단위로 체결 시뮬레이션.
- 진입: 신호 봉에서 entry 가격 체결 가정
- 청산: 목표가/손절가 도달 (한 봉에서 둘 다 닿으면 보수적으로 손절 우선)
- 동시 보유 1포지션, 수수료/슬리피지 반영
"""
from dataclasses import dataclass
from typing import List
import pandas as pd
import numpy as np
from .signals import Signal


@dataclass
class Trade:
    signal: Signal
    exit_time: pd.Timestamp
    exit_price: float
    reason: str          # 'target' / 'stop' / 'eod'
    pnl_pct: float


@dataclass
class BacktestResult:
    trades: List[Trade]
    equity: pd.Series
    stats: dict


def run_backtest(df: pd.DataFrame, signals: List[Signal],
                 fee: float = 0.0015, capital: float = 10_000_000) -> BacktestResult:
    highs, lows = df["high"].to_numpy(), df["low"].to_numpy()
    closes = df["close"].to_numpy()

    trades: List[Trade] = []
    equity = np.full(len(df), np.nan)
    eq = capital
    busy_until = -1

    for sig in signals:
        if sig.bar_index <= busy_until:
            continue  # 포지션 보유 중 신호 무시
        entry, stop, target = sig.entry, sig.stop, sig.target
        d = 1 if sig.side == "long" else -1
        exit_price, reason, exit_bar = None, "eod", len(df) - 1

        for b in range(sig.bar_index + 1, len(df)):
            hit_stop = lows[b] <= stop if d == 1 else highs[b] >= stop
            hit_tgt = highs[b] >= target if d == 1 else lows[b] <= target
            if hit_stop:  # 보수적: 손절 우선
                exit_price, reason, exit_bar = stop, "stop", b
                break
            if hit_tgt:
                exit_price, reason, exit_bar = target, "target", b
                break
        if exit_price is None:
            exit_price = closes[-1]

        pnl = d * (exit_price - entry) / entry - 2 * fee
        eq *= (1 + pnl)
        equity[exit_bar] = eq
        busy_until = exit_bar
        trades.append(Trade(sig, df.index[exit_bar], exit_price, reason, pnl))

    eq_series = pd.Series(equity, index=df.index).ffill().fillna(capital)

    pnls = [t.pnl_pct for t in trades]
    wins = [p for p in pnls if p > 0]
    dd = (eq_series / eq_series.cummax() - 1).min()
    stats = {
        "거래 수": len(trades),
        "승률": f"{len(wins)/len(pnls):.1%}" if pnls else "-",
        "평균 손익": f"{np.mean(pnls):.2%}" if pnls else "-",
        "총 수익률": f"{eq_series.iloc[-1]/capital - 1:.2%}",
        "최대 낙폭(MDD)": f"{dd:.2%}",
        "손익비": (f"{np.mean(wins)/abs(np.mean([p for p in pnls if p <= 0])):.2f}"
                  if wins and len(wins) < len(pnls) else "-"),
    }
    return BacktestResult(trades, eq_series, stats)
