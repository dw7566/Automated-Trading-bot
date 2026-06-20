"""
거래소 어댑터 (업비트 / 바이낸스 / 페이퍼)
==========================================
공통 인터페이스로 시세 수신과 주문을 추상화한다.
실행 환경에서 설치:
    pip install pyupbit          # 업비트
    pip install ccxt             # 바이낸스

[보안 필수 수칙]
- API 키 발급 시 '출금' 권한은 절대 부여하지 말 것 (조회+주문만)
- 키는 코드에 적지 말고 환경변수로:
    export UPBIT_ACCESS_KEY=...   UPBIT_SECRET_KEY=...
    export BINANCE_API_KEY=...    BINANCE_SECRET=...
- 업비트는 API 키에 IP 화이트리스트 등록 필수
- 현물(spot)은 공매도 불가 → 매수(long) 신호만 사용됨
"""
import os
import time
from abc import ABC, abstractmethod
import pandas as pd


class ExchangeAdapter(ABC):
    fee: float = 0.001          # 편도 수수료 (기본값, 자식 클래스에서 덮어씀)
    spot_only: bool = True      # True면 long 신호만 실행

    @abstractmethod
    def fetch_ohlcv(self, symbol: str, interval: str = "5m",
                    count: int = 400) -> pd.DataFrame:
        """open/high/low/close 컬럼, DatetimeIndex 반환"""

    @abstractmethod
    def get_price(self, symbol: str) -> float: ...

    @abstractmethod
    def buy_market(self, symbol: str, krw_or_quote_amount: float) -> dict: ...

    @abstractmethod
    def sell_market(self, symbol: str, volume: float) -> dict: ...

    @abstractmethod
    def get_balance(self, currency: str) -> float: ...


# ---------------------------------------------------------------- 업비트
class UpbitAdapter(ExchangeAdapter):
    """심볼 예: 'KRW-BTC', 'KRW-ETH'. 수수료 0.05%."""
    fee = 0.0005

    def __init__(self):
        import pyupbit
        self._pyupbit = pyupbit
        ak = os.environ.get("UPBIT_ACCESS_KEY")
        sk = os.environ.get("UPBIT_SECRET_KEY")
        self._client = pyupbit.Upbit(ak, sk) if ak and sk else None

    def fetch_ohlcv(self, symbol, interval="5m", count=400):
        unit = {"1m": "minute1", "3m": "minute3", "5m": "minute5",
                "15m": "minute15", "1h": "minute60", "1d": "day"}[interval]
        df = self._pyupbit.get_ohlcv(symbol, interval=unit, count=count)
        return df[["open", "high", "low", "close"]]

    def get_price(self, symbol):
        return float(self._pyupbit.get_current_price(symbol))

    def buy_market(self, symbol, krw_amount):
        self._require_keys()
        return self._client.buy_market_order(symbol, krw_amount)

    def sell_market(self, symbol, volume):
        self._require_keys()
        return self._client.sell_market_order(symbol, volume)

    def get_balance(self, currency="KRW"):
        self._require_keys()
        return float(self._client.get_balance(currency) or 0.0)

    def _require_keys(self):
        if self._client is None:
            raise RuntimeError("UPBIT_ACCESS_KEY / UPBIT_SECRET_KEY 환경변수 필요")


# ---------------------------------------------------------------- 바이낸스
class BinanceAdapter(ExchangeAdapter):
    """심볼 예: 'BTC/USDT'. 현물 수수료 0.1% (BNB 할인 시 0.075%)."""
    fee = 0.001

    def __init__(self):
        import ccxt
        self._ex = ccxt.binance({
            "apiKey": os.environ.get("BINANCE_API_KEY"),
            "secret": os.environ.get("BINANCE_SECRET"),
            "enableRateLimit": True,
        })
        # 테스트넷(가짜 돈) 모드: testnet.binance.vision에서 발급한 키 사용
        if os.environ.get("BINANCE_TESTNET", "").lower() in ("1", "true", "yes"):
            self._ex.set_sandbox_mode(True)
            print("  [바이낸스 테스트넷 모드 — 가상 자금]")

    def fetch_ohlcv(self, symbol, interval="5m", count=400):
        raw = self._ex.fetch_ohlcv(symbol, timeframe=interval, limit=count)
        df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "vol"])
        df.index = pd.to_datetime(df["ts"], unit="ms")
        return df[["open", "high", "low", "close"]]

    def get_price(self, symbol):
        return float(self._ex.fetch_ticker(symbol)["last"])

    def buy_market(self, symbol, quote_amount):
        price = self.get_price(symbol)
        qty = self._ex.amount_to_precision(symbol, quote_amount / price)
        return self._ex.create_market_buy_order(symbol, qty)

    def sell_market(self, symbol, volume):
        qty = self._ex.amount_to_precision(symbol, volume)
        return self._ex.create_market_sell_order(symbol, qty)

    def get_balance(self, currency="USDT"):
        bal = self._ex.fetch_balance()
        return float(bal["free"].get(currency, 0.0))


# ---------------------------------------------------------------- 페이퍼
class PaperAdapter(ExchangeAdapter):
    """
    실시세 + 가상 체결. 실전 투입 전 반드시 이 모드로 최소 2주 검증할 것.
    data_source: 시세를 받아올 실제 어댑터 (키 없이 공개 API만 사용)
    """
    def __init__(self, data_source: ExchangeAdapter, capital: float = 1_000_000):
        self._src = data_source
        self.fee = data_source.fee
        self.cash = capital
        self.holdings: dict = {}   # symbol -> volume
        self.log: list = []

    def fetch_ohlcv(self, symbol, interval="5m", count=400):
        return self._src.fetch_ohlcv(symbol, interval, count)

    def get_price(self, symbol):
        return self._src.get_price(symbol)

    def buy_market(self, symbol, quote_amount):
        price = self.get_price(symbol)
        quote_amount = min(quote_amount, self.cash)
        vol = quote_amount * (1 - self.fee) / price
        self.cash -= quote_amount
        self.holdings[symbol] = self.holdings.get(symbol, 0.0) + vol
        rec = {"side": "buy", "symbol": symbol, "price": price,
               "volume": vol, "time": pd.Timestamp.now()}
        self.log.append(rec)
        print(f"  [PAPER] 매수 {symbol} {vol:.6f} @ {price:,.0f}")
        return rec

    def sell_market(self, symbol, volume):
        price = self.get_price(symbol)
        volume = min(volume, self.holdings.get(symbol, 0.0))
        self.cash += volume * price * (1 - self.fee)
        self.holdings[symbol] = self.holdings.get(symbol, 0.0) - volume
        rec = {"side": "sell", "symbol": symbol, "price": price,
               "volume": volume, "time": pd.Timestamp.now()}
        self.log.append(rec)
        print(f"  [PAPER] 매도 {symbol} {volume:.6f} @ {price:,.0f}")
        return rec

    def get_balance(self, currency=None):
        return self.cash
