"""
텔레그램 매매봇 (Elliott Wave)
================================
LiveEngine을 백그라운드 스레드로 돌리고, 텔레그램으로 제어·알림한다.

[명령어]
  /run      — 봇 시작 (.env 설정대로)
  /status   — 자본, 포지션, 당일 손익
  /pause    — 신규 진입 중단 (보유 포지션 관리는 계속)
  /resume   — 진입 재개
  /close    — 보유 포지션 즉시 시장가 청산
  /report   — 최근 거래 내역 + 손익 요약
  /debug    — Claude 업로드용 디버그 파일(debug_export.json) 전송
  /stop     — 봇 정지
  /help     — 도움말

[알림] 진입/청산/부분익절/차단기/킬스위치/일일마감 → 자동 푸시

[설정] .env 파일 (같은 폴더):
  TELEGRAM_BOT_TOKEN=...      ← @BotFather에게 /newbot 으로 발급
  TELEGRAM_CHAT_ID=...        ← @userinfobot 에게 아무 말 보내면 알려줌
  EXCHANGE=binance            ← upbit / binance
  SYMBOL=BTC/USDT             ← 업비트는 KRW-BTC 형식
  INTERVAL=5m
  THRESHOLD=0.004
  MODE=paper                  ← paper / real  (real은 실제 자금!)
  PAPER_CAPITAL=1000000
  BINANCE_TESTNET=0           ← 1이면 테스트넷 키 사용 (가짜 돈 모의투자)
  (실거래 시) UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY
             BINANCE_API_KEY / BINANCE_SECRET
"""
import asyncio
import glob
import json
import os
import queue

from export_debug import build_export

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (Application, CommandHandler, ContextTypes)

from elliott.engine import LiveEngine
from elliott.exchange import UpbitAdapter, BinanceAdapter, PaperAdapter

load_dotenv()

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

engine: LiveEngine | None = None
notify_q: "queue.Queue[str]" = queue.Queue()


# ------------------------------------------------------------------ 보안
def _authorized(update: Update) -> bool:
    """등록된 CHAT_ID 외에는 무시 (남이 봇을 찾아도 조작 불가)"""
    return str(update.effective_chat.id) == str(CHAT_ID)


# ------------------------------------------------------------------ 엔진 생성
def build_engine() -> LiveEngine:
    exch = os.environ.get("EXCHANGE", "binance").lower()
    symbol = os.environ.get("SYMBOL", "BTC/USDT")
    interval = os.environ.get("INTERVAL", "5m")
    threshold = float(os.environ.get("THRESHOLD", "0.004"))
    mode = os.environ.get("MODE", "paper").lower()
    capital = float(os.environ.get("PAPER_CAPITAL", "1000000"))

    src = UpbitAdapter() if exch == "upbit" else BinanceAdapter()
    if mode == "real":
        ex, paper = src, False
    else:
        ex, paper = PaperAdapter(src, capital=capital), True

    return LiveEngine(ex, symbol, interval, threshold,
                      notifier=notify_q.put, paper=paper)


# ------------------------------------------------------------------ 명령어
HELP = (
    "🌊 Elliott Wave 매매봇\n\n"
    "/run — 봇 시작\n"
    "/status — 자본·포지션·당일 손익\n"
    "/pause — 신규 진입 중단\n"
    "/resume — 진입 재개\n"
    "/close — 포지션 즉시 청산\n"
    "/report — 최근 거래 요약\n"
    "/debug — Claude 분석용 디버그 파일 받기\n"
    "/stop — 봇 정지"
)


async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update):
        return
    await update.message.reply_text(HELP)


async def cmd_run(update: Update, _: ContextTypes.DEFAULT_TYPE):
    global engine
    if not _authorized(update):
        return
    if engine and engine.status()["running"]:
        await update.message.reply_text("이미 실행 중입니다. /status 로 확인하세요.")
        return
    try:
        engine = build_engine()
    except Exception as e:
        await update.message.reply_text(f"엔진 생성 실패: {e}\n.env 설정을 확인하세요.")
        return
    engine.start_background()
    mode = os.environ.get("MODE", "paper")
    if mode == "real":
        await update.message.reply_text("⚠ 실거래 모드로 시작합니다 — 실제 자금이 사용됩니다!")


async def cmd_status(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update):
        return
    if engine is None:
        await update.message.reply_text("봇이 아직 시작되지 않았습니다. /run 으로 시작하세요.")
        return
    s = engine.status()
    lines = [
        f"📊 상태 [{s['mode']}] {s['symbol']} {s['interval']}",
        f"실행: {'🟢' if s['running'] else '🔴 정지'}"
        + (" (일시정지)" if s['paused'] else ""),
    ]
    if s["halted"]:
        lines.append(f"🛑 킬 스위치 발동: {s['halted']}")
    lines += [
        f"자본: {s['equity']:,.0f} (피크 {s['peak_eq']:,.0f})",
        f"당일 손익: {s['daily_dd']:+.2%} | 당일 거래 {s['trades_today']}건",
        f"현재 리스크: 거래당 {s['cur_risk']:.2%}",
        f"마지막 봉: {s['last_candle']}",
    ]
    if s["position"]:
        p = s["position"]
        lines += [
            "",
            f"📈 보유 포지션 (평가 {p['unrealized']:+.2%})",
            f"진입 {p['entry']:,.2f} → 현재 {p['current']:,.2f}",
            f"손절 {p['stop']:,.2f} / 목표 {p['target']:,.2f}"
            + (" | 절반 익절 완료" if p["half_done"] else ""),
        ]
    else:
        lines.append("보유 포지션: 없음")
    await update.message.reply_text("\n".join(lines))


async def cmd_pause(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update) or engine is None:
        return
    engine.pause()
    await update.message.reply_text(
        "⏸ 신규 진입을 중단했습니다. 보유 포지션 관리(손절/익절)는 계속됩니다.")


async def cmd_resume(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update) or engine is None:
        return
    engine.resume()
    await update.message.reply_text("▶️ 진입을 재개했습니다.")


async def cmd_close(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update) or engine is None:
        return
    if engine.position is None:
        await update.message.reply_text("보유 포지션이 없습니다.")
        return
    engine.request_close()
    await update.message.reply_text("⏳ 다음 체크(최대 10초) 시 시장가 청산합니다…")


async def cmd_stop(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update) or engine is None:
        return
    engine.stop()
    await update.message.reply_text("정지 요청을 보냈습니다. (포지션이 있으면 /close 먼저 권장)")


async def cmd_report(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update):
        return
    files = sorted(glob.glob("logs/journal_*.jsonl"))[-7:]   # 최근 7일
    entries, exits = 0, []
    for fp in files:
        with open(fp, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec["kind"] == "entry":
                    entries += 1
                elif rec["kind"] == "exit":
                    exits.append(rec)
    if not exits:
        await update.message.reply_text("최근 7일간 완료된 거래가 없습니다.")
        return
    pnls = [e["pnl_pct"] for e in exits]
    wins = [p for p in pnls if p > 0]
    lines = [
        f"📒 최근 7일 거래 리포트",
        f"완료 거래: {len(exits)}건 (승 {len(wins)} / 패 {len(pnls)-len(wins)})",
        f"승률: {len(wins)/len(pnls):.0%} | 합계 손익: {sum(pnls):+.2%}",
        f"평균: {sum(pnls)/len(pnls):+.3%} | 최대 손실: {min(pnls):+.2%}",
        "",
        "최근 거래 5건:",
    ]
    for e in exits[-5:]:
        emoji = "🟢" if e["pnl_pct"] >= 0 else "🔴"
        lines.append(f"{emoji} {e['ts'][5:16]} {e['reason']} {e['pnl_pct']:+.2%}")
    await update.message.reply_text("\n".join(lines))


async def cmd_debug(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not _authorized(update):
        return
    try:
        data = build_export(days=14)            # 최근 2주
        path = "debug_export.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        s = data["summary"]
        caption = (f"디버그 추출 (최근 14일)\n"
                   f"거래 {s.get('trades', 0)}건"
                   + (f" | 승률 {s['win_rate']:.0%} | 합계 {s['total_pnl_pct']:+.2%}"
                      if s.get("trades") else "")
                   + "\n이 파일을 Claude에 업로드하면 전략 디버깅이 가능합니다.")
        with open(path, "rb") as f:
            await update.message.reply_document(f, filename=path,
                                                caption=caption)
    except Exception as e:
        await update.message.reply_text(f"디버그 추출 실패: {e}")


# ------------------------------------------------------------------ 알림 펌프
async def notify_pump(app: Application):
    """엔진 스레드 → 텔레그램으로 알림 중계 (1초 주기)"""
    while True:
        try:
            while True:
                msg = notify_q.get_nowait()
                try:
                    await app.bot.send_message(chat_id=CHAT_ID, text=msg)
                except Exception as e:
                    print(f"텔레그램 전송 실패: {e}")
        except queue.Empty:
            pass
        await asyncio.sleep(1)


async def on_startup(app: Application):
    asyncio.create_task(notify_pump(app))
    auto = os.environ.get("AUTO_START", "").lower() in ("1", "true", "yes")
    if auto:
        global engine
        try:
            engine = build_engine()
            engine.start_background()
        except Exception as e:
            await app.bot.send_message(chat_id=CHAT_ID,
                                       text=f"자동 시작 실패: {e}")


def main():
    if not TOKEN or not CHAT_ID:
        raise SystemExit(".env에 TELEGRAM_BOT_TOKEN과 TELEGRAM_CHAT_ID를 설정하세요.\n"
                         "(.env.example 참고)")
    app = Application.builder().token(TOKEN).post_init(on_startup).build()
    for name, fn in [("start", cmd_start), ("help", cmd_start),
                     ("run", cmd_run), ("status", cmd_status),
                     ("pause", cmd_pause), ("resume", cmd_resume),
                     ("close", cmd_close), ("stop", cmd_stop),
                     ("report", cmd_report), ("debug", cmd_debug)]:
        app.add_handler(CommandHandler(name, fn))
    print("텔레그램 봇 대기 중… (텔레그램에서 /run 입력)")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
