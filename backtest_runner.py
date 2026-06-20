"""
멀티 코인 백테스트 러너
========================
여러 코인 × 여러 파라미터 조합을 일괄 백테스트하고 비교 표를 출력한다.
실제 봇과 동일한 엔진(scalper.run_scalp_backtest)을 사용 — 손실방지 5중
장치·킬스위치·안티마틴게일이 그대로 반영되므로 결과가 실거래와 일치한다.

데이터는 바이낸스 공개 API로 받으므로 API 키 불필요.
(이 환경에서 바이낸스 접속이 막혀 있으면 서버에서 실행할 것)

사용법:
  python backtest_runner.py                          # 기본: 상위 거래대금 12종, 5m, 60일
  python backtest_runner.py --days 90 --tf 15m
  python backtest_runner.py --symbols BTC/USDT,ETH/USDT --days 120
  python backtest_runner.py --top 20                 # 거래대금 상위 20종 자동 선정

출력:
  · 터미널: 파라미터 조합별 통합 성과 (전체 코인 합산)
  · backtest_results.json: Claude 업로드용 상세 결과 (코인별 × 조합별)
"""
import argparse
import json
import time
import itertools
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from elliott.scalper import (scan_scalp_signals, run_scalp_backtest,
                             RiskConfig)

TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000,
         "15m": 900_000, "1h": 3_600_000}


# ----------------------------------------------------- 데이터 수집
def make_exchange():
    import ccxt
    return ccxt.binance({"enableRateLimit": True})


def top_symbols(ex, n: int):
    """24h 거래대금(quoteVolume) 상위 USDT 현물 페어 n개 (스테이블/레버리지 토큰 제외)."""
    ex.load_markets()
    tickers = ex.fetch_tickers()
    skip = ("USDC", "FDUSD", "TUSD", "DAI", "BUSD", "EUR", "USDP")
    rows = []
    for sym, t in tickers.items():
        if not sym.endswith("/USDT"):
            continue
        base = sym.split("/")[0]
        if base in skip or "UP" in base or "DOWN" in base or "BULL" in base \
                or "BEAR" in base:
            continue
        m = ex.markets.get(sym, {})
        if not (m.get("active") and m.get("spot")):
            continue
        qv = t.get("quoteVolume") or 0
        rows.append((sym, qv))
    rows.sort(key=lambda r: r[1], reverse=True)
    return [s for s, _ in rows[:n]]


def fetch_history(ex, symbol: str, tf: str, days: int) -> pd.DataFrame:
    """페이지네이션으로 days일치 OHLCV 수집 (1회 1000봉 한도 우회)."""
    step = TF_MS[tf]
    since = ex.milliseconds() - days * 86_400_000
    out = []
    while True:
        batch = ex.fetch_ohlcv(symbol, tf, since=since, limit=1000)
        if not batch:
            break
        out += batch
        since = batch[-1][0] + step
        if len(batch) < 1000 or since >= ex.milliseconds():
            break
        time.sleep(ex.rateLimit / 1000)
    if not out:
        return pd.DataFrame()
    df = pd.DataFrame(out, columns=["ts", "open", "high", "low", "close", "vol"])
    df = df.drop_duplicates("ts")
    df.index = pd.to_datetime(df["ts"], unit="ms")
    return df[["open", "high", "low", "close"]]


# ----------------------------------------------------- 파라미터 그리드
def param_grid():
    """검증할 조합 — PDF 가설 기반.
    min_rr: 손익비 게이트 (한화: 2~3:1 / 크크리: 검증 필요)
    threshold: 미세 파동 민감도 (거래 빈도 ↔ 품질)
    regime_sma: 레짐 필터 길이 (0=끔). 추세 필터가 도움 되는지.
    """
    base = []
    for thr in (0.003, 0.004):
        for rr in (1.2, 1.5, 2.0, 2.5):
            for sma in (200, 0):
                base.append({"threshold": thr, "min_rr": rr, "regime_sma": sma})
    return base


def apply_min_rr(signals, min_rr):
    """체결시점 RR 게이트를 사후 적용 (스캐너 기본은 1.2)."""
    if min_rr <= 1.2:
        return signals
    out = []
    for s in signals:
        if s.r > 0 and abs(s.target - s.entry) / s.r >= min_rr:
            out.append(s)
    return out


# ----------------------------------------------------- 단일 백테스트
def backtest_one(df, p, fee):
    sigs = scan_scalp_signals(df, threshold=p["threshold"],
                              roundtrip_cost=fee * 2 + 0.0005,
                              regime_sma=p["regime_sma"])
    sigs = apply_min_rr(sigs, p["min_rr"])
    longs = sum(1 for s in sigs if s.side == "long")
    shorts = len(sigs) - longs
    cfg = RiskConfig(fee=fee)
    res = run_scalp_backtest(df, sigs, cfg=cfg, capital=10_000)
    pnls = [t.pnl_cash for t in res.trades]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x <= 0]
    eq = res.equity
    dd = float((eq / eq.cummax() - 1).min()) if len(eq) else 0.0
    gross_w = sum(wins)
    gross_l = abs(sum(losses))
    return {
        "signals": len(sigs), "longs": longs, "shorts": shorts,
        "trades": len(res.trades),
        "win_rate": round(len(wins) / len(pnls), 4) if pnls else None,
        "total_return": round(eq.iloc[-1] / 10_000 - 1, 5) if len(eq) else 0,
        "mdd": round(dd, 5),
        "profit_factor": round(gross_w / gross_l, 3) if gross_l > 0 else None,
        "avg_win": round(np.mean(wins) / 10_000, 5) if wins else None,
        "avg_loss": round(np.mean(losses) / 10_000, 5) if losses else None,
        "expectancy": round(np.mean(pnls) / 10_000, 6) if pnls else None,
        "kill_switch": res.stats.get("킬 스위치"),
    }


def aggregate(per_symbol_results):
    """여러 코인 결과를 합산 — 표본을 합쳐 통계적 신뢰도를 높임."""
    agg = {}
    for sym, by_param in per_symbol_results.items():
        for key, r in by_param.items():
            a = agg.setdefault(key, {"trades": 0, "wins": 0, "gross_w": 0.0,
                                     "gross_l": 0.0, "ret_sum": 0.0,
                                     "worst_mdd": 0.0, "coins": 0,
                                     "longs": 0, "shorts": 0,
                                     "kills": 0})
            if r["trades"] == 0:
                continue
            a["trades"] += r["trades"]
            a["longs"] += r["longs"]
            a["shorts"] += r["shorts"]
            a["coins"] += 1
            wr = r["win_rate"] or 0
            a["wins"] += round(wr * r["trades"])
            if r["avg_win"]:
                a["gross_w"] += r["avg_win"] * round(wr * r["trades"])
            if r["avg_loss"]:
                a["gross_l"] += abs(r["avg_loss"]) * (
                    r["trades"] - round(wr * r["trades"]))
            a["ret_sum"] += r["total_return"]
            a["worst_mdd"] = min(a["worst_mdd"], r["mdd"])
            if r["kill_switch"] and r["kill_switch"] != "미발동":
                a["kills"] += 1
    rows = []
    for key, a in agg.items():
        if a["trades"] == 0:
            continue
        rows.append({
            "params": key,
            "coins_traded": a["coins"],
            "total_trades": a["trades"],
            "long_short": f"{a['longs']}/{a['shorts']}",
            "win_rate": round(a["wins"] / a["trades"], 4),
            "profit_factor": round(a["gross_w"] / a["gross_l"], 3)
                             if a["gross_l"] > 0 else None,
            "avg_total_return": round(a["ret_sum"] / a["coins"], 5),
            "expectancy_per_trade": round(
                (a["gross_w"] - a["gross_l"]) / a["trades"], 6),
            "worst_coin_mdd": round(a["worst_mdd"], 5),
            "kill_switches": a["kills"],
        })
    # 기대값(거래당) 내림차순
    rows.sort(key=lambda x: (x["expectancy_per_trade"] or -9), reverse=True)
    return rows


def fmt_pct(x):
    return f"{x*100:+.2f}%" if isinstance(x, (int, float)) else str(x)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default=None, help="콤마 구분. 없으면 자동 선정")
    ap.add_argument("--top", type=int, default=12, help="자동 선정 시 상위 N종")
    ap.add_argument("--tf", default="5m")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--fee", type=float, default=0.0005)
    ap.add_argument("--out", default="backtest_results.json")
    args = ap.parse_args()

    ex = make_exchange()
    if args.symbols:
        symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    else:
        print(f"거래대금 상위 {args.top}종 자동 선정 중...")
        symbols = top_symbols(ex, args.top)
    print(f"대상: {', '.join(symbols)}")
    print(f"기간: 최근 {args.days}일 | 봉: {args.tf}\n")

    grid = param_grid()
    per_symbol = {}
    meta = {}
    for sym in symbols:
        try:
            df = fetch_history(ex, sym, args.tf, args.days)
        except Exception as e:
            print(f"  {sym}: 수집 실패 ({e})")
            continue
        if len(df) < 300:
            print(f"  {sym}: 데이터 부족({len(df)}봉) 건너뜀")
            continue
        meta[sym] = {"bars": len(df), "from": str(df.index[0]),
                     "to": str(df.index[-1])}
        by_param = {}
        for p in grid:
            key = f"thr{p['threshold']}_rr{p['min_rr']}_sma{p['regime_sma']}"
            by_param[key] = backtest_one(df, p, args.fee)
        per_symbol[sym] = by_param
        best = max(by_param.values(), key=lambda r: r["expectancy"] or -9)
        print(f"  {sym}: {len(df)}봉, 최고 기대값 조합 거래 {best['trades']}건 "
              f"승률 {fmt_pct(best['win_rate'] or 0)}")

    if not per_symbol:
        print("\n수집된 데이터가 없습니다. 네트워크/심볼을 확인하세요.")
        return

    rows = aggregate(per_symbol)
    out = {
        "_readme": ("멀티코인 백테스트. params 형식 thr<파동임계>_rr<최소손익비>"
                    "_sma<레짐필터>. expectancy_per_trade=거래당 평균 손익률"
                    "(양수여야 기대값 플러스). 전체 코인 표본 합산 기준."),
        "config": {"timeframe": args.tf, "days": args.days, "fee": args.fee,
                   "symbols": symbols, "generated": datetime.now(
                       timezone.utc).isoformat()},
        "data_coverage": meta,
        "ranking_by_expectancy": rows,
        "per_symbol_detail": per_symbol,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

    # 터미널 요약 (상위 10개 조합)
    total_trades = sum(m["bars"] for m in meta.values())
    print(f"\n{'='*78}")
    print(f"통합 결과 — {len(per_symbol)}개 코인, 파라미터 {len(grid)}조합")
    print(f"{'='*78}")
    print(f"{'조합':<26}{'코인':>4}{'거래':>6}{'롱/숏':>9}"
          f"{'승률':>8}{'PF':>7}{'거래당기대':>11}{'최악MDD':>9}")
    print("-" * 78)
    for r in rows[:10]:
        print(f"{r['params']:<26}{r['coins_traded']:>4}{r['total_trades']:>6}"
              f"{r['long_short']:>9}{fmt_pct(r['win_rate']):>8}"
              f"{(r['profit_factor'] or 0):>7.2f}"
              f"{fmt_pct(r['expectancy_per_trade']):>11}"
              f"{fmt_pct(r['worst_coin_mdd']):>9}")
    print("-" * 78)
    print(f"상세 결과 저장: {args.out}")
    print("이 파일을 Claude에 업로드하면 어느 설정이 최적인지 함께 분석할 수 있습니다.")


if __name__ == "__main__":
    main()
