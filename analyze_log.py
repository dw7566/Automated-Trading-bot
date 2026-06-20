"""
일지 분석기 — 봇 실행 로그 자가 진단
=====================================
사용법:
  python analyze_log.py                 # logs/ 전체 분석
  python analyze_log.py logs/journal_20260615.jsonl

출력: 거래 성과, 청산 사유 분포, 신호 거부 사유 Top, 에러 목록.
더 깊은 분석이 필요하면 이 JSONL 파일을 Claude에 업로드하면 된다.
"""
import json
import sys
import glob
from collections import Counter


def load(paths):
    recs = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            recs += [json.loads(line) for line in f if line.strip()]
    return recs


def main():
    paths = sys.argv[1:] or sorted(glob.glob("logs/journal_*.jsonl"))
    if not paths:
        print("로그 없음. live_bot.py 실행 후 logs/ 폴더가 생성됩니다.")
        return
    recs = load(paths)
    exits = [r for r in recs if r["kind"] == "exit"]
    rejects = [r for r in recs if r["kind"] == "reject"]
    guards = [r for r in recs if r["kind"] == "guard"]
    errors = [r for r in recs if r["kind"] == "error"]

    print(f"{'='*56}\n  일지 분석 — {len(paths)}개 파일, 기록 {len(recs)}건\n{'='*56}")

    if exits:
        pnls = [r["pnl_pct"] for r in exits]
        wins = [p for p in pnls if p > 0]
        print(f"\n[거래 성과] {len(exits)}건")
        print(f"  승률 {len(wins)/len(pnls):.1%} | 합계 {sum(pnls):+.2%} | "
              f"평균 {sum(pnls)/len(pnls):+.3%} | 최악 {min(pnls):+.2%}")
        print(f"  청산 사유: {dict(Counter(r['reason'] for r in exits))}")
        avg_hold = sum(r["hold_sec"] for r in exits) / len(exits)
        print(f"  평균 보유: {avg_hold/60:.0f}분")
        # 진단 힌트
        reasons = Counter(r["reason"] for r in exits)
        if reasons.get("시간 청산", 0) > len(exits) * 0.4:
            print("  ⚠ 시간 청산 비중 과다 → 모멘텀 없는 진입 多, threshold 상향 검토")
        if reasons.get("손절", 0) > len(exits) * 0.5:
            print("  ⚠ 손절 비중 과다 → 이 시장과 전략이 안 맞음, 페이퍼로 회귀 권장")
    else:
        print("\n[거래 성과] 청산 기록 없음")

    if rejects:
        total = Counter()
        for r in rejects:
            total.update(r.get("counts", {}))
        print(f"\n[신호 거부 사유] (봉 {len(rejects)}개 분석)")
        for k, v in total.most_common():
            print(f"  {k}: {v}건")
        if total.get("레짐 필터(SMA200) 역방향", 0) > sum(total.values()) * 0.5:
            print("  → SMA200 아래 구간이 길었음 = 하락장. 봇이 정상적으로 매수를 참은 것")
        if not total:
            print("  → 파동 후보 자체가 없었음 = 변동성 부족. threshold 하향 검토")

    if guards:
        print(f"\n[방어 장치 발동] {len(guards)}건")
        for g in guards:
            print(f"  {g['ts']} {g['which']}: {g.get('detail','')}")

    if errors:
        print(f"\n[에러] {len(errors)}건 — 최근 3건:")
        for e in errors[-3:]:
            print(f"  {e['ts']}: {e['error']}")
        print("  (전체 트레이스백은 JSONL 파일 안에 있음 — Claude에 업로드하면 분석 가능)")


if __name__ == "__main__":
    main()
