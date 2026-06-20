"""
고신뢰 필터 검증기 (멀티 코인)
================================
A에서 추가한 필터(min_rr / min_retracement / min_sma_dist)가
여러 코인에서도 기대값을 유지하는지, 그리고 신호가 충분히 남는지 검증한다.

핵심 질문: BTC 합산에서 발견한 "되돌림 깊고 + 추세 강하고 + 손익비 큰 자리가
+0.80R"이 다른 코인에서도 재현되는가? 아니면 BTC 과적합인가?

데이터는 바이낸스 공개 API로 받음 (이 분석환경에선 막혀 있으니 서버에서 실행).

사용법:
  python filter_validation.py --top 20 --days 200
  python filter_validation.py --symbols BTC/USDT,ETH/USDT,SOL/USDT --days 180 --tf 15m

출력:
  · 터미널: 필터 조합별 (전체 코인 합산) 신호수·승률·기대값
  · filter_validation.json: Claude 업로드용 상세 (코인별 × 필터별)
"""
import argparse
import json
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from elliott.scalper import scan_scalp_signals

TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000,
         "15m": 900_000, "1h": 3_600_000}

# 검증할 필터 조합 — A의 발견을 단계적으로 켠다
FILTER_SETS = {
    "baseline": {},
    "rr3": {"min_rr": 3.0},
    "retr55": {"min_retracement": 0.55},
    "dist2": {"min_sma_dist": 0.02},
    "rr3_retr55": {"min_rr": 3.0, "min_retracement": 0.55},
    "rr3_dist2": {"min_rr": 3.0, "min_sma_dist": 0.02},
    "retr55_dist2": {"min_retracement": 0.55, "min_sma_dist": 0.02},
    "all_three": {"min_rr": 3.0, "min_retracement": 0.55, "min_sma_dist": 0.02},
}


def make_exchange():
    import ccxt
    return ccxt.binance({"enableRateLimit": True})


def top_symbols(ex, n):
    ex.load_markets()
    tickers = ex.fetch_tickers()
    skip = ("USDC", "FDUSD", "TUSD", "DAI", "BUSD", "EUR", "USDP")
    rows = []
    for sym, t in tickers.items():
        if not sym.endswith("/USDT"):
            continue
        base = sym.split("/")[0]
        if base in skip or any(x in base for x in ("UP", "DOWN", "BULL", "BEAR")):
            continue
        m = ex.markets.get(sym, {})
        if not (m.get("active") and m.get("spot")):
            continue
        rows.append((sym, t.get("quoteVolume") or 0))
    rows.sort(key=lambda r: r[1], reverse=True)
    return [s for s, _ in rows[:n]]


def fetch_history(ex, symbol, tf, days):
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


def trace_outcome(df, sig, max_bars=60):
    """진입 후 목표 먼저면 +R배수, 손절 먼저면 -1, 시간초과면 종가 R배수."""
    hi, lo, cl = (df[c].to_numpy() for c in ["high", "low", "close"])
    b0 = sig.bar_index
    d = 1 if sig.side == "long" else -1
    R = abs(sig.entry - sig.stop)
    if R <= 0:
        return None
    rr = abs(sig.target - sig.entry) / R
    for b in range(b0 + 1, min(b0 + max_bars, len(df))):
        hit_stop = lo[b] <= sig.stop if d == 1 else hi[b] >= sig.stop
        hit_tgt = hi[b] >= sig.target if d == 1 else lo[b] <= sig.target
        if hit_stop:
            return -1.0
        if hit_tgt:
            return rr
    return d * (cl[min(b0 + max_bars - 1, len(df) - 1)] - sig.entry) / R


def eval_filter(df, fee, fkw):
    sigs = scan_scalp_signals(df, threshold=0.004,
                              roundtrip_cost=fee * 2 + 0.0005,
                              regime_sma=200,
                              min_rr=fkw.get("min_rr", 1.2),
                              min_retracement=fkw.get("min_retracement", 0.0),
                              min_sma_dist=fkw.get("min_sma_dist", 0.0))
    outs, longs, shorts = [], 0, 0
    for s in sigs:
        o = trace_outcome(df, s)
        if o is None:
            continue
        outs.append(o)
        if s.side == "long":
            longs += 1
        else:
            shorts += 1
    if not outs:
        return {"signals": 0, "win_rate": None, "exp_R": None,
                "profit_factor": None, "longs": 0, "shorts": 0}
    wins = [o for o in outs if o > 0]
    gl = abs(sum(o for o in outs if o <= 0))
    return {
        "signals": len(outs),
        "win_rate": round(len(wins) / len(outs), 3),
        "exp_R": round(float(np.mean(outs)), 3),
        "profit_factor": round(sum(wins) / gl, 2) if gl > 0 else None,
        "longs": longs, "shorts": shorts,
    }


def aggregate(per_symbol):
    agg = {}
    for sym, by_f in per_symbol.items():
        for fname, r in by_f.items():
            a = agg.setdefault(fname, {"sig": 0, "win": 0.0, "expsum": 0.0,
                                       "coins": 0, "longs": 0, "shorts": 0,
                                       "Rsum": 0.0})
            if not r["signals"]:
                continue
            a["sig"] += r["signals"]
            a["coins"] += 1
            a["win"] += (r["win_rate"] or 0) * r["signals"]
            a["Rsum"] += r["exp_R"] * r["signals"]   # 신호수 가중
            a["longs"] += r["longs"]
            a["shorts"] += r["shorts"]
    rows = []
    for fname, a in agg.items():
        if a["sig"] == 0:
            continue
        rows.append({
            "filter": fname,
            "coins_with_signals": a["coins"],
            "total_signals": a["sig"],
            "avg_signals_per_coin": round(a["sig"] / a["coins"], 1),
            "win_rate": round(a["win"] / a["sig"], 3),
            "exp_R_weighted": round(a["Rsum"] / a["sig"], 3),
            "long_short": f"{a['longs']}/{a['shorts']}",
        })
    rows.sort(key=lambda x: x["exp_R_weighted"], reverse=True)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default=None)
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--tf", default="5m")
    ap.add_argument("--days", type=int, default=200)
    ap.add_argument("--fee", type=float, default=0.0005)
    ap.add_argument("--out", default="filter_validation.json")
    args = ap.parse_args()

    ex = make_exchange()
    if args.symbols:
        symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    else:
        print(f"거래대금 상위 {args.top}종 선정 중...")
        symbols = top_symbols(ex, args.top)
    print(f"대상 {len(symbols)}종 | {args.tf} | 최근 {args.days}일\n")

    per_symbol, meta = {}, {}
    for sym in symbols:
        try:
            df = fetch_history(ex, sym, args.tf, args.days)
        except Exception as e:
            print(f"  {sym}: 수집 실패 ({e})")
            continue
        if len(df) < 300:
            print(f"  {sym}: 데이터 부족({len(df)})")
            continue
        meta[sym] = {"bars": len(df), "from": str(df.index[0]),
                     "to": str(df.index[-1])}
        by_f = {fn: eval_filter(df, args.fee, fk)
                for fn, fk in FILTER_SETS.items()}
        per_symbol[sym] = by_f
        a = by_f["all_three"]
        print(f"  {sym}: {len(df)}봉 | 전체필터 신호 {a['signals']}건 "
              f"(기대 {a['exp_R'] if a['exp_R'] is not None else '-'}R)")

    if not per_symbol:
        print("\n데이터 수집 실패. 네트워크/심볼 확인.")
        return

    rows = aggregate(per_symbol)
    out = {
        "_readme": ("멀티코인 고신뢰 필터 검증. exp_R_weighted=신호수 가중 평균 "
                    "거래당 R배수. total_signals가 작으면(<30) 통계 신뢰도 낮음. "
                    "all_three가 baseline보다 exp_R 높고 신호도 충분히 남으면 "
                    "필터 채택 근거."),
        "config": {"tf": args.tf, "days": args.days, "fee": args.fee,
                   "symbols": list(per_symbol.keys()),
                   "generated": datetime.now(timezone.utc).isoformat()},
        "coverage": meta,
        "filter_ranking": rows,
        "per_symbol_detail": per_symbol,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

    print(f"\n{'='*72}")
    print(f"필터 검증 결과 — {len(per_symbol)}개 코인 합산")
    print(f"{'='*72}")
    print(f"{'필터':<16}{'코인':>5}{'총신호':>7}{'코인당':>7}"
          f"{'승률':>8}{'거래당기대':>11}{'롱/숏':>9}")
    print("-" * 72)
    for r in rows:
        print(f"{r['filter']:<16}{r['coins_with_signals']:>5}"
              f"{r['total_signals']:>7}{r['avg_signals_per_coin']:>7}"
              f"{r['win_rate']*100:>7.0f}%{r['exp_R_weighted']:>+10.3f}R"
              f"{r['long_short']:>9}")
    print("-" * 72)
    print(f"상세 저장: {args.out}")
    print("이 파일을 Claude에 올리면 어느 필터 조합이 최적인지 함께 결정합니다.")
    print("\n해석 가이드:")
    print("  · all_three의 exp_R이 baseline보다 크게 높고 총신호 30+ → 필터 채택")
    print("  · all_three 신호가 10건 미만 → 과최적화 위험, 필터 완화 필요")


if __name__ == "__main__":
    main()
