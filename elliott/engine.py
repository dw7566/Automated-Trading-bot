"""
라이브 매매 엔진 (LiveEngine)
==============================
live_bot.run_live()의 매매 로직을 그대로 클래스로 옮긴 것.
텔레그램 봇 등 외부에서 제어(일시정지/재개/긴급청산/정지)와
알림 수신(notifier 콜백)이 가능하도록 상태를 노출한다.

매매 로직 자체는 기존과 동일:
  1. 봉 마감마다 최근 400봉 파동 분석 → 직전 마감봉 신호 시 진입
  2. 보유 중 10초마다 손절/본전스탑/부분익절/목표/시간청산 관리
  3. 손실 방지 게이트(일일 한도, 연속 손절 차단기, 킬 스위치 2종) 항시 적용
  ※ 현물 → long 신호만 실행
"""
import time
import threading
from datetime import date
from typing import Callable, Optional

from .scalper import scan_scalp_signals, RiskConfig
from .journal import Journal

INTERVAL_SEC = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600}


class LiveEngine:
    def __init__(self, ex, symbol: str, interval: str = "5m",
                 threshold: float = 0.004, cfg: RiskConfig = None,
                 notifier: Optional[Callable[[str], None]] = None,
                 paper: bool = True):
        self.ex = ex
        self.symbol = symbol
        self.interval = interval
        self.threshold = threshold
        self.cfg = cfg or RiskConfig(fee=ex.fee)
        self.paper = paper
        self.jr = Journal()
        self._notifier = notifier

        # --- 제어 플래그 (텔레그램에서 조작) ---
        self.paused = False          # True면 신규 진입만 중단 (포지션 관리는 계속)
        self._stop = False           # True면 루프 종료
        self._close_now = False      # True면 보유 포지션 즉시 시장가 청산
        self.halted_reason = None    # 킬 스위치 발동 사유 (영구 정지)

        # --- 상태 (status() 조회용) ---
        self.position = None
        self.equity = 0.0
        self.peak_eq = 0.0
        self.day_start_eq = 0.0
        self.daily_dd = 0.0
        self.cur_risk = self.cfg.risk_per_trade
        self.trades_today = 0
        self.last_candle_ts = None
        self.started_at = None
        self.recent_pnls = []

        self._thread = None

    # ------------------------------------------------------------ 알림
    def notify(self, msg: str):
        print(msg)
        if self._notifier:
            try:
                self._notifier(msg)
            except Exception as e:
                print(f"  (알림 전송 실패: {e})")

    # ------------------------------------------------------------ 외부 제어
    def pause(self):
        self.paused = True
        self.jr.guard("수동 일시정지", "텔레그램 /pause")

    def resume(self):
        self.paused = False
        self.jr.guard("수동 재개", "텔레그램 /resume")

    def request_close(self):
        self._close_now = True

    def stop(self):
        self._stop = True

    def status(self) -> dict:
        pos = None
        if self.position:
            p = self.position
            try:
                cur = self.ex.get_price(self.symbol)
            except Exception:
                cur = p["entry"]
            pos = {"entry": p["entry"], "stop": p["stop"], "target": p["target"],
                   "volume": p["volume"], "half_done": p["half_done"],
                   "current": cur,
                   "unrealized": (cur - p["entry"]) / p["entry"]}
        return {
            "mode": "페이퍼" if self.paper else "실거래",
            "symbol": self.symbol, "interval": self.interval,
            "running": self._thread is not None and self._thread.is_alive(),
            "paused": self.paused, "halted": self.halted_reason,
            "equity": self.equity, "peak_eq": self.peak_eq,
            "daily_dd": self.daily_dd, "cur_risk": self.cur_risk,
            "trades_today": self.trades_today,
            "last_candle": str(self.last_candle_ts),
            "position": pos,
        }

    # ------------------------------------------------------------ 백그라운드 실행
    def start_background(self):
        self._thread = threading.Thread(target=self.run, daemon=True)
        self._thread.start()
        return self._thread

    # ------------------------------------------------------------ 메인 루프
    def run(self):
        cfg, ex, symbol, interval = self.cfg, self.ex, self.symbol, self.interval
        jr = self.jr
        capital = ex.get_balance()
        self.equity = self.peak_eq = self.day_start_eq = capital
        cur_day = date.today()
        self.cur_risk = cfg.risk_per_trade   # 안티 마틴게일: 손실 후 절반, 승리로 회복
        consec_losses = 0
        cooldown_until = 0.0
        self.position = None
        self.last_candle_ts = None
        self.started_at = time.time()
        jr.log("config", symbol=symbol, interval=interval,
               threshold=self.threshold, exchange_fee=ex.fee,
               paper=self.paper, risk_config=vars(cfg))

        self.notify(
            f"🤖 봇 시작 [{'페이퍼' if self.paper else '⚠ 실거래'}]\n"
            f"{symbol} {interval} | 자본 {capital:,.0f}\n"
            f"거래당 위험 {cfg.risk_per_trade:.1%} | 일일 한도 -{cfg.daily_loss_limit:.1%}\n"
            f"킬 스위치: 총낙폭 -{cfg.max_total_dd:.0%} / "
            f"최근 {cfg.expectancy_window}거래 기대값")

        def on_trade_closed(pnl_pct, was_stop):
            """가디언: 거래 종료마다 리스크 조정 + 킬 스위치 판정."""
            nonlocal consec_losses, cooldown_until
            self.recent_pnls.append(pnl_pct)
            self.trades_today += 1
            if pnl_pct < 0:
                self.cur_risk = max(cfg.risk_per_trade * cfg.risk_floor,
                                    self.cur_risk * 0.5)
                if was_stop:
                    consec_losses += 1
                    if consec_losses >= cfg.max_consec_losses:
                        cooldown_until = time.time() + \
                            cfg.cooldown_bars * INTERVAL_SEC[interval]
                        consec_losses = 0
                        self.notify(f"⚠ 연속 손절 차단기 — {cfg.cooldown_bars}봉 휴식")
                        jr.guard("연속손절 차단기", f"{cfg.cooldown_bars}봉 휴식")
            else:
                consec_losses = 0
                self.cur_risk = min(cfg.risk_per_trade, self.cur_risk * 1.5)
            if len(self.recent_pnls) >= cfg.expectancy_window and \
               sum(self.recent_pnls[-cfg.expectancy_window:]) < 0:
                return (f"최근 {cfg.expectancy_window}거래 기대값 음수 — "
                        f"이 시장에서 전략이 통하지 않음")
            return None

        while not self._stop:
            try:
                now = time.time()
                eq = ex.get_balance() + (
                    self.position["volume"] * ex.get_price(symbol)
                    if self.position else 0)
                self.equity = eq
                self.peak_eq = max(self.peak_eq, eq)

                # ---- 킬 스위치 1: 총자본 낙폭 ----
                if not self.position and \
                   (eq - self.peak_eq) / self.peak_eq <= -cfg.max_total_dd:
                    self.halted_reason = f"총낙폭 -{cfg.max_total_dd:.0%} 도달"
                    self.notify(f"🛑 킬 스위치: {self.halted_reason}. "
                                f"봇을 영구 정지합니다. 전략 재검토 후 수동 재시작하세요.")
                    jr.guard("킬스위치-총낙폭",
                             f"eq={eq:,.0f}, peak={self.peak_eq:,.0f}")
                    break

                # ---- 일일 리셋 / 손실 방지 게이트 ----
                if date.today() != cur_day:
                    summary = (f"📅 일일 마감 {cur_day}\n"
                               f"자본 {eq:,.0f} ({self.daily_dd:+.2%}) | "
                               f"거래 {self.trades_today}건")
                    self.notify(summary)
                    cur_day, self.day_start_eq = date.today(), eq
                    self.trades_today = 0
                self.daily_dd = (eq - self.day_start_eq) / self.day_start_eq
                blocked = (self.daily_dd <= -cfg.daily_loss_limit) \
                    or (now < cooldown_until) or self.paused

                # ---- 포지션 관리 (10초 주기) ----
                if self.position:
                    p = ex.get_price(symbol)
                    pos = self.position
                    pos["max_p"] = max(pos.get("max_p", p), p)
                    pos["min_p"] = min(pos.get("min_p", p), p)
                    # +1R 도달 → 절반 익절 + 본전 스탑
                    if not pos["half_done"] and p >= pos["be_level"]:
                        ex.sell_market(symbol, pos["volume"] * 0.5)
                        pos["volume"] *= 0.5
                        pos["stop"] = pos["entry"]
                        pos["half_done"] = True
                        self.notify("✅ +1R 도달: 절반 익절, 손절 → 본전 "
                                    "(이제 손실 불가)")
                    exit_reason = None
                    if self._close_now:
                        exit_reason = "수동 청산(/close)"
                        self._close_now = False
                    elif p <= pos["stop"]:
                        exit_reason = "본전스탑" if pos["half_done"] else "손절"
                    elif p >= pos["target"]:
                        exit_reason = "목표 도달"
                    elif now - pos["opened"] > \
                            cfg.time_stop_bars * INTERVAL_SEC[interval]:
                        exit_reason = "시간 청산"
                    if exit_reason:
                        ex.sell_market(symbol, pos["volume"])
                        pnl = (p - pos["entry"]) / pos["entry"]
                        emoji = "🟢" if pnl >= 0 else "🔴"
                        self.notify(f"{emoji} 청산({exit_reason}) @ {p:,.2f}\n"
                                    f"손익 {pnl:+.2%} | 자본 {ex.get_balance():,.0f}")
                        risk0 = pos["entry"] - pos["stop0"]
                        jr.exit(symbol, p, exit_reason, pnl, now - pos["opened"],
                                mfe=(pos["max_p"] - pos["entry"]) / pos["entry"],
                                mae=(pos["min_p"] - pos["entry"]) / pos["entry"],
                                r_multiple=(p - pos["entry"]) / risk0 if risk0 > 0 else 0,
                                half_done=pos["half_done"])
                        halt = on_trade_closed(pnl, exit_reason == "손절")
                        self.position = None
                        if halt:
                            self.halted_reason = halt
                            self.notify(f"🛑 킬 스위치: {halt}. 봇을 영구 정지합니다.")
                            jr.guard("킬스위치-기대값", halt)
                            break
                    time.sleep(10)
                    continue
                else:
                    self._close_now = False

                # ---- 신규 진입 탐색 (봉 마감 시에만) ----
                df = ex.fetch_ohlcv(symbol, interval, count=400)
                closed = df.iloc[:-1]                # 마지막 봉은 미완성 → 제외
                ts = closed.index[-1]
                if ts != self.last_candle_ts:
                    self.last_candle_ts = ts
                    if blocked:
                        if self.paused:
                            reason = "일시정지(/pause)"
                        elif self.daily_dd <= -cfg.daily_loss_limit:
                            reason = "일일 손실 한도"
                        else:
                            reason = "차단기 휴식"
                        print(f"[{ts}] 진입 중단 중 ({reason})")
                    else:
                        rc = {}
                        sigs = scan_scalp_signals(
                            closed, threshold=self.threshold,
                            roundtrip_cost=ex.fee * 2 + 0.0005,
                            reject_counter=rc)
                        sig = sigs[-1] if sigs else None
                        if sig and sig.bar_index == len(closed) - 1 \
                                and sig.side == "long":
                            entry = ex.get_price(symbol)
                            risk_frac = (entry - sig.stop) / entry
                            if risk_frac > 0:
                                quote = min(eq * self.cur_risk / risk_frac,
                                            eq * cfg.max_position_pct)
                                order = ex.buy_market(symbol, quote)
                                self.position = {
                                    "entry": entry, "stop": sig.stop,
                                    "stop0": sig.stop,
                                    "target": sig.target,
                                    "be_level": entry + (entry - sig.stop),
                                    "volume": order.get(
                                        "volume",
                                        quote * (1 - ex.fee) / entry),
                                    "half_done": False, "opened": now,
                                }
                                self.notify(
                                    f"📈 진입 [{sig.setup}] @ {entry:,.2f}\n"
                                    f"손절 {sig.stop:,.2f} / 목표 {sig.target:,.2f}\n"
                                    f"{sig.note}")
                                jr.signal(sig)
                                ctx = [[str(t), round(r.open, 4), round(r.high, 4),
                                        round(r.low, 4), round(r.close, 4)]
                                       for t, r in closed.tail(120).iterrows()]
                                jr.entry(symbol, entry,
                                         self.position["volume"],
                                         sig.stop, sig.target, self.cur_risk,
                                         setup=sig.setup, note=sig.note,
                                         candles=ctx)
                        else:
                            print(f"[{ts}] 신호 없음 "
                                  f"(자본 {eq:,.0f}, 당일 {self.daily_dd:+.2%})")
                            jr.reject(ts, rc, eq)
                time.sleep(15)

            except KeyboardInterrupt:
                self.notify("종료. 보유 포지션은 수동 확인 필요.")
                break
            except Exception as e:
                print(f"오류: {e} — 30초 후 재시도")
                jr.error(e)
                time.sleep(30)

        if self._stop:
            self.notify("⏹ 봇 정지 완료." +
                        (" ⚠ 보유 포지션이 남아있습니다 — /close 또는 수동 확인 필요!"
                         if self.position else ""))
