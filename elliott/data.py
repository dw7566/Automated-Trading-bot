"""
데이터 로딩
===========
- load_csv: date,open,high,low,close[,volume] 형식 CSV
- load_yfinance: 로컬 환경에서 yfinance 설치 시 사용 (pip install yfinance)
- synthetic_waves: 데모/검증용 — 엘리어트 파동 구조가 내장된 합성 OHLC 생성
"""
import numpy as np
import pandas as pd


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["date"]).set_index("date")
    df.columns = [c.lower() for c in df.columns]
    return df[["open", "high", "low", "close"]]


def load_yfinance(ticker: str, period: str = "2y", interval: str = "1d") -> pd.DataFrame:
    """예: load_yfinance('005930.KS') — 삼성전자. 로컬에서 실행."""
    import yfinance as yf
    df = yf.download(ticker, period=period, interval=interval, auto_adjust=True)
    df.columns = [c[0].lower() if isinstance(c, tuple) else c.lower() for c in df.columns]
    return df[["open", "high", "low", "close"]].dropna()


def synthetic_waves(n_cycles: int = 6, seed: int = 42,
                    base: float = 50_000) -> pd.DataFrame:
    """
    충격 5파(피보나치 비율 내장) + 조정 3파를 반복하는 합성 일봉 생성.
    파동 인식/신호 로직 검증용.
    """
    rng = np.random.default_rng(seed)
    prices = [base]

    def leg(start, pct, bars):
        """한 파동: 추세 경로 + 평균회귀(OU) 노이즈 — 실제 시장의
        '과매도 후 스냅백' 성질을 재현 (없으면 평균회귀 전략 검증 불가)"""
        end = start * (1 + pct)
        path = np.linspace(start, end, bars)
        ou = np.zeros(bars)
        theta, sigma = 0.35, 0.012  # 회귀 속도, 노이즈 크기
        for k in range(1, bars):
            ou[k] = ou[k - 1] * (1 - theta) + rng.normal(0, sigma)
        # 긴 상승 파동에는 실제 시장처럼 '일시 급락 후 회복' 패턴 주입
        # (2~3봉 -3% 내외 급락 → 수일 내 회복; 평균회귀 전략의 먹잇감)
        if pct > 0 and bars >= 15:
            for _ in range(rng.integers(1, 3)):
                s = rng.integers(3, bars - 6)
                depth = rng.uniform(0.02, 0.04)
                ou[s] -= depth * 0.6
                ou[s + 1] -= depth
                ou[s + 2] -= depth * 0.5
        return list(path * (1 + ou))

    for _ in range(n_cycles):
        p = prices[-1]
        amp = rng.uniform(0.08, 0.15)               # 파동1 크기
        w1 = amp
        w2 = -w1 * rng.uniform(0.45, 0.65)          # 0.5~0.618 되돌림
        w3 = w1 * rng.uniform(1.6, 2.6) / (1 + w2)  # 1.618~2.618 확장
        w4 = -w3 * rng.uniform(0.3, 0.42)
        w5 = w1 * rng.uniform(0.6, 1.0)
        # 조정 ABC (지그재그)
        a = -rng.uniform(0.10, 0.16)
        b = -a * rng.uniform(0.4, 0.6)
        c = a * rng.uniform(0.8, 1.2)
        for pct, bars in [(w1, 15), (w2, 10), (w3, 25), (w4, 12), (w5, 15),
                          (a, 14), (b, 8), (c, 14)]:
            prices += leg(prices[-1], pct, bars)

    close = np.array(prices)
    spread = np.abs(rng.normal(0, 0.004, len(close))) * close
    df = pd.DataFrame({
        "open": close + rng.normal(0, 0.002, len(close)) * close,
        "high": close + spread,
        "low": close - spread,
        "close": close,
    }, index=pd.bdate_range("2022-01-03", periods=len(close)))
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    return df


def synthetic_intraday(n_days: int = 20, seed: int = 7,
                       base: float = 70_000,
                       trend_prob: float = 0.6) -> pd.DataFrame:
    """
    스캘핑 검증용 5분봉 (하루 78봉, 09:00~15:30).
    - 추세일(60%): 미세 충격 5파 구조 (되돌림이 피보나치 0.5~0.618 준수)
    - 횡보일(40%): 구조 없는 노이즈 → 손실 방지 장치 작동 검증용
    """
    rng = np.random.default_rng(seed)
    rows, idx = [], []
    price = base

    def emit(path, times, t):
        for p in path:
            spread = abs(rng.normal(0, p * 0.0010))
            rows.append((p + rng.normal(0, p * 0.0003), p + spread, p - spread, p))
            idx.append(times[t])
            t += 1
        return t

    for day in pd.bdate_range("2026-03-02", periods=n_days):
        times = pd.date_range(day + pd.Timedelta(hours=9), periods=78, freq="5min")
        t = 0
        trend_day = rng.random() < trend_prob
        d = rng.choice([1, -1])

        if trend_day:
            # 미세 엘리어트: 1-2-3-4-5 + a-b-c, 되돌림은 피보나치 구간 준수
            amp = rng.uniform(0.010, 0.018)
            w1 = d * amp
            w2 = -w1 * rng.uniform(0.50, 0.618)
            w3 = w1 * rng.uniform(1.6, 2.2)
            w4 = -w3 * rng.uniform(0.382, 0.5)
            w5 = w1 * rng.uniform(0.8, 1.0)
            a = -d * amp * rng.uniform(0.8, 1.2)
            b = -a * rng.uniform(0.5, 0.618)
            c = a * rng.uniform(0.9, 1.1)
            legs = [(w1, 12), (w2, 8), (w3, 16), (w4, 10), (w5, 12),
                    (a, 8), (b, 6), (c, 6)]
        else:
            # 횡보일: 방향성 없는 잔파동
            legs = []
            bars_left = 78
            while bars_left > 0:
                n = min(int(rng.integers(5, 11)), bars_left)
                legs.append((rng.choice([1, -1]) * rng.uniform(0.002, 0.006), n))
                bars_left -= n

        for pct, bars in legs:
            if t + bars > 78:
                bars = 78 - t
            if bars <= 0:
                break
            end = price * (1 + pct)
            path = np.linspace(price, end, bars) + rng.normal(0, price * 0.0005, bars)
            t = emit(path, times, t)
            price = end

    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                      index=pd.DatetimeIndex(idx))
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    return df

    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"],
                      index=pd.DatetimeIndex(idx))
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    return df
