"""
실시간 스캘핑 봇 (업비트 / 바이낸스) — 터미널 실행용
====================================================
매매 로직은 elliott/engine.py(LiveEngine)에 있고, 이 파일은 CLI 래퍼다.
텔레그램으로 쓰려면 telegram_bot.py를 실행하면 된다.

사용법 (반드시 페이퍼 모드부터):
  python live_bot.py --exchange upbit --symbol KRW-BTC                # 페이퍼 (기본)
  python live_bot.py --exchange binance --symbol BTC/USDT             # 페이퍼
  python live_bot.py --exchange upbit --symbol KRW-BTC --real --yes-i-know
                                                                      # 실거래
"""
import argparse
from elliott.engine import LiveEngine
from elliott.exchange import UpbitAdapter, BinanceAdapter, PaperAdapter


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exchange", choices=["upbit", "binance"], required=True)
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--interval", default="5m")
    ap.add_argument("--threshold", type=float, default=0.004)
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--real", action="store_true", help="실거래 모드")
    ap.add_argument("--yes-i-know", action="store_true",
                    help="실거래 위험을 이해했음 (--real과 함께 필수)")
    args = ap.parse_args()

    src = UpbitAdapter() if args.exchange == "upbit" else BinanceAdapter()
    if args.real:
        if not args.yes_i_know:
            raise SystemExit("실거래는 --real --yes-i-know 둘 다 필요합니다. "
                             "먼저 페이퍼 모드로 충분히 검증하세요.")
        ex = src
        print("⚠ 실거래 모드 — 실제 자금이 사용됩니다")
    else:
        ex = PaperAdapter(src, capital=args.capital)
        print("페이퍼 모드 — 실시세 기반 가상 체결 (자금 안전)")

    engine = LiveEngine(ex, args.symbol, args.interval, args.threshold,
                        paper=not args.real)
    engine.run()


if __name__ == "__main__":
    main()
