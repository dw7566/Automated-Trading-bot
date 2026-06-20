"""
엘리어트 파동 매매봇 실행 스크립트
==================================
사용법:
  python run_bot.py                          # 스윙 모드 데모 (합성 일봉)
  python run_bot.py --mode scalp             # 스캘핑 모드 데모 (합성 5분봉)
  python run_bot.py --csv mydata.csv         # CSV 데이터
  python run_bot.py --ticker 005930.KS       # yfinance (로컬, 설치 필요)

옵션:
  --threshold    ZigZag 반전 임계 비율 (스윙 기본 0.03, 스캘핑 기본 0.008)
  --min-rr 1.5   최소 손익비 필터 (스윙)
  --fee 0.0005   편도 수수료+슬리피지 (국내주식 매도세 포함 시 0.002 권장)
"""
import argparse
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from elliott.data import synthetic_waves, synthetic_intraday, load_csv
from elliott.monowave import find_pivots
from elliott.signals import scan_signals
from elliott.backtest import run_backtest
from elliott.scalper import scan_scalp_signals, run_scalp_backtest, RiskConfig


def load_data(args, intraday=False):
    if args.csv:
        return load_csv(args.csv), args.csv
    if args.ticker:
        from elliott.data import load_yfinance
        interval = "5m" if intraday else "1d"
        period = "1mo" if intraday else "2y"
        return load_yfinance(args.ticker, period, interval), args.ticker
    if intraday:
        return synthetic_intraday(), "합성 5분봉 (20거래일)"
    return synthetic_waves(), "합성 일봉 (엘리어트 구조 내장)"


def plot_report(df, result, title, out, signals=None, pivots=None):
    plt.rcParams["font.family"] = "DejaVu Sans"
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14, 9), sharex=True,
                                   gridspec_kw={"height_ratios": [3, 1]})
    ax1.plot(df.index, df["close"], lw=0.7, color="#444", alpha=0.7)
    if pivots:
        px = [df.index[p.index] for p in pivots]
        py = [p.price for p in pivots]
        ax1.plot(px, py, "-o", color="#1f77b4", ms=3, lw=1.2, label="ZigZag (monowaves)")
        ax1.legend(loc="upper left")
    for t in result.trades:
        s = t.signal
        pnl = getattr(t, "pnl_pct", None)
        pnl = pnl if pnl is not None else t.pnl_cash
        c = "g" if pnl > 0 else "r"
        m = "^" if s.side == "long" else "v"
        ax1.scatter(s.time, s.entry, marker=m, s=60, color=c, zorder=5)
        ax1.scatter(t.exit_time, t.exit_price, marker="x", s=45, color=c, zorder=5)
    ax1.set_title(title)
    ax1.grid(alpha=0.3)
    ax2.plot(result.equity.index, result.equity, color="#2ca02c", lw=1.2)
    ax2.set_ylabel("Equity")
    ax2.grid(alpha=0.3)
    plt.tight_layout()
    plt.savefig(out, dpi=130)
    print(f"\n  차트 저장: {out}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["swing", "scalp"], default="swing")
    ap.add_argument("--csv")
    ap.add_argument("--ticker")
    ap.add_argument("--threshold", type=float, default=None)
    ap.add_argument("--min-rr", type=float, default=1.5)
    ap.add_argument("--fee", type=float, default=0.0005)
    ap.add_argument("--out", default="elliott_report.png")
    args = ap.parse_args()

    if args.mode == "scalp":
        df, name = load_data(args, intraday=True)
        th = args.threshold or 0.004
        signals = scan_scalp_signals(df, threshold=th)
        cfg = RiskConfig(fee=args.fee)
        result = run_scalp_backtest(df, signals, cfg)

        print(f"\n{'='*60}\n  스캘핑 모드 (손실 방지 우선) — {name}\n{'='*60}")
        print(f"  데이터: {len(df)}봉, 신호 {len(signals)}개\n  [최근 신호 8개]")
        for s in signals[-8:]:
            print(f"   {s.time} {s.side:5s} [{s.setup}] "
                  f"진입 {s.entry:,.0f} / 손절 {s.stop:,.0f} / 목표 {s.target:,.0f} — {s.note}")
        print("\n  [백테스트 결과]")
        for k, v in result.stats.items():
            print(f"   {k:14s}: {v}")
        plot_report(df, result,
                    f"Scalping (capital-preservation first) — {result.stats['거래 수']} trades, "
                    f"return {result.stats['총 수익률']}, MDD {result.stats['최대 낙폭(MDD)']}",
                    args.out)
        return

    # --- 스윙 모드 ---
    df, name = load_data(args)
    th = args.threshold or 0.03
    pivots = find_pivots(df, th)
    signals = scan_signals(df, th, min_rr=args.min_rr)
    result = run_backtest(df, signals)

    print(f"\n{'='*60}\n  엘리어트 파동 매매봇 (스윙) — {name}\n{'='*60}")
    print(f"  데이터: {len(df)}봉, 피벗 {len(pivots)}개, 신호 {len(signals)}개\n  [신호 내역]")
    for s in signals:
        print(f"   {s.time.date()} {s.side:5s} [{s.setup:5s}] "
              f"진입 {s.entry:,.0f} / 손절 {s.stop:,.0f} / 목표 {s.target:,.0f} "
              f"(RR {s.rr:.1f}, 신뢰도 {s.confidence}) — {s.note}")
    print("\n  [백테스트 결과]")
    for k, v in result.stats.items():
        print(f"   {k:12s}: {v}")
    plot_report(df, result,
                f"Elliott Wave Bot — {len(signals)} signals, "
                f"return {result.stats['총 수익률']}, MDD {result.stats['최대 낙폭(MDD)']}",
                args.out, signals, pivots)


if __name__ == "__main__":
    main()
