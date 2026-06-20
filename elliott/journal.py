"""
거래 일지 (Journal) — 디버깅의 원천 데이터
==========================================
봇이 내린 모든 결정을 JSONL로 기록한다. 문제가 생기면 이 파일을
Claude에게 업로드하면 원인 분석이 가능하다.

기록 종류:
  signal   — 신호 발생 (진입/손절/목표/근거)
  entry    — 실제 진입 체결
  exit     — 청산 (사유, 손익)
  reject   — 봉마다 신호가 '왜' 안 나왔는지 필터별 거부 카운트
  guard    — 손실 방지 장치 발동 (일일한도/차단기/킬스위치)
  error    — 예외 발생 시 전체 트레이스백

파일 위치: logs/journal_YYYYMMDD.jsonl (하루 단위 회전)
"""
import json
import os
import traceback
from datetime import datetime, date


class Journal:
    def __init__(self, log_dir: str = "logs"):
        self.log_dir = log_dir
        os.makedirs(log_dir, exist_ok=True)

    def _path(self) -> str:
        return os.path.join(self.log_dir, f"journal_{date.today():%Y%m%d}.jsonl")

    def log(self, kind: str, **payload):
        rec = {"ts": datetime.now().isoformat(timespec="seconds"),
               "kind": kind, **payload}
        with open(self._path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        return rec

    # --- 편의 메서드 ---
    def signal(self, sig):
        self.log("signal", side=sig.side, setup=sig.setup, entry=sig.entry,
                 stop=sig.stop, target=sig.target, note=sig.note,
                 candle=str(sig.time))

    def entry(self, symbol, price, volume, stop, target, risk_pct, **extra):
        self.log("entry", symbol=symbol, price=price, volume=volume,
                 stop=stop, target=target, risk_pct=risk_pct, **extra)

    def exit(self, symbol, price, reason, pnl_pct, hold_sec, **extra):
        extra = {k: (round(v, 5) if isinstance(v, float) else v)
                 for k, v in extra.items()}
        self.log("exit", symbol=symbol, price=price, reason=reason,
                 pnl_pct=round(pnl_pct, 5), hold_sec=int(hold_sec), **extra)

    def reject(self, candle, counts: dict, equity: float):
        """신호가 없었던 봉의 필터별 거부 사유 — '왜 거래 안 하지?' 디버깅용"""
        self.log("reject", candle=str(candle), counts=counts,
                 equity=round(equity))

    def guard(self, which: str, detail: str = ""):
        self.log("guard", which=which, detail=detail)

    def error(self, e: Exception):
        self.log("error", error=str(e), traceback=traceback.format_exc())
