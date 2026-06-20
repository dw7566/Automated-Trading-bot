"""
디버그 추출기 — Claude 업로드용 단일 파일 생성
================================================
사용법:
  python export_debug.py                  # logs/ 전체 → debug_export.json
  python export_debug.py --days 7         # 최근 7일만

텔레그램에서 /debug 를 보내면 이 파일이 자동 생성되어 전송된다.
생성된 debug_export.json을 Claude에 업로드하면 다음을 분석할 수 있다:

  · 거래별 MFE/MAE → 손절·목표·부분익절 파라미터가 적절한지
  · 진입 시점 캔들 120봉 → 파동 분석을 재현해 신호 품질 검증
  · 청산 사유 분포 / R배수 분포 → 어디서 기대값이 새는지
  · 신호 거부 카운트 → 필터가 과하게/덜 거르는지
  · 설정 스냅샷 + 방어 장치 발동 + 에러 트레이스백

개인정보·API 키는 포함되지 않는다 (가격·시각·설정값만).
"""
import argparse
import glob
import json
import os
from collections import Counter
from datetime import date, timedelta

MAX_TRADES_WITH_CANDLES = 25   # 캔들 컨텍스트 포함 거래 수 상한 (파일 크기 관리)


def load_records(days: int | None):
    paths = sorted(glob.glob("logs/journal_*.jsonl"))
    if days:
        cutoff = f"{date.today() - timedelta(days=days):%Y%m%d}"
        paths = [p for p in paths
                 if os.path.basename(p)[8:16] >= cutoff]
    recs = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        recs.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
    return recs, paths


def pair_trades(recs):
    """entry와 exit를 순서대로 짝지어 거래 단위로 묶는다."""
    trades, pending = [], None
    for r in recs:
        if r["kind"] == "entry":
            pending = {"entry_rec": r}
        elif r["kind"] == "exit" and pending:
            pending["exit_rec"] = r
            trades.append(pending)
            pending = None
    return trades, pending  # pending = 미청산 포지션


def summarize(trades):
    if not trades:
        return {"trades": 0}
    pnls = [t["exit_rec"]["pnl_pct"] for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    rs = [t["exit_rec"].get("r_multiple") for t in trades
          if t["exit_rec"].get("r_multiple") is not None]
    reasons = Counter(t["exit_rec"]["reason"] for t in trades)
    by_setup = Counter(t["entry_rec"].get("setup", "?") for t in trades)
    pnl_by_reason = {}
    for t in trades:
        r = t["exit_rec"]["reason"]
        pnl_by_reason[r] = round(pnl_by_reason.get(r, 0) + t["exit_rec"]["pnl_pct"], 5)
    return {
        "trades": len(trades),
        "win_rate": round(len(wins) / len(pnls), 3),
        "total_pnl_pct": round(sum(pnls), 5),
        "avg_win": round(sum(wins) / len(wins), 5) if wins else None,
        "avg_loss": round(sum(losses) / len(losses), 5) if losses else None,
        "profit_factor": round(sum(wins) / abs(sum(losses)), 3)
                         if losses and sum(losses) != 0 else None,
        "avg_r_multiple": round(sum(rs) / len(rs), 3) if rs else None,
        "exit_reasons": dict(reasons),
        "pnl_by_exit_reason": pnl_by_reason,
        "trades_by_setup": dict(by_setup),
        "avg_hold_min": round(sum(t["exit_rec"]["hold_sec"]
                                  for t in trades) / len(trades) / 60, 1),
    }


def build_export(days: int | None = None) -> dict:
    recs, paths = load_records(days)
    trades, open_pos = pair_trades(recs)

    configs = [r for r in recs if r["kind"] == "config"]
    rejects = [r for r in recs if r["kind"] == "reject"]
    guards = [r for r in recs if r["kind"] == "guard"]
    errors = [r for r in recs if r["kind"] == "error"]

    reject_total = Counter()
    for r in rejects:
        reject_total.update(r.get("counts", {}))

    # 거래 상세 — 최근 거래만 캔들 컨텍스트 포함
    trade_rows = []
    n = len(trades)
    for i, t in enumerate(trades):
        en, ex = t["entry_rec"], t["exit_rec"]
        row = {
            "entry_ts": en["ts"], "exit_ts": ex["ts"],
            "setup": en.get("setup"), "note": en.get("note"),
            "entry": en["price"], "stop": en["stop"], "target": en["target"],
            "exit": ex["price"], "reason": ex["reason"],
            "pnl_pct": ex["pnl_pct"], "r_multiple": ex.get("r_multiple"),
            "mfe": ex.get("mfe"), "mae": ex.get("mae"),
            "half_done": ex.get("half_done"),
            "hold_min": round(ex["hold_sec"] / 60, 1),
            "risk_pct_used": en.get("risk_pct"),
        }
        if i >= n - MAX_TRADES_WITH_CANDLES:
            row["candles_ohlc"] = en.get("candles")   # [ts,o,h,l,c] × 120봉
        trade_rows.append(row)

    return {
        "_readme": ("Elliott bot 디버그 추출. candles_ohlc는 진입 직전 마감봉 120개 "
                    "[시각,시가,고가,저가,종가]. mfe/mae는 보유 중 진입가 대비 "
                    "최대 유리/불리 변동률. r_multiple은 초기 리스크(진입-초기손절) "
                    "대비 실현 손익 배수."),
        "files_analyzed": [os.path.basename(p) for p in paths],
        "config_snapshots": configs[-3:],
        "summary": summarize(trades),
        "open_position": open_pos["entry_rec"] if open_pos else None,
        "trades": trade_rows,
        "reject_counts_total": dict(reject_total.most_common()),
        "reject_bars_analyzed": len(rejects),
        "guards": guards,
        "errors": [{"ts": e["ts"], "error": e["error"],
                    "traceback_tail": e.get("traceback", "")[-600:]}
                   for e in errors[-10:]],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=None, help="최근 N일만")
    ap.add_argument("--out", default="debug_export.json")
    args = ap.parse_args()

    data = build_export(args.days)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    size_kb = os.path.getsize(args.out) / 1024
    s = data["summary"]
    print(f"생성: {args.out} ({size_kb:.0f}KB)")
    if s.get("trades"):
        print(f"  거래 {s['trades']}건 | 승률 {s['win_rate']:.0%} | "
              f"합계 {s['total_pnl_pct']:+.2%}")
    print("이 파일을 Claude에 업로드하면 전략 디버깅이 가능합니다.")


if __name__ == "__main__":
    main()
