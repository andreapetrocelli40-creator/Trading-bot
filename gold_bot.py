import os
import requests
import pandas as pd
import yfinance as yf

TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
TEST = os.environ.get("TEST") == "1"

INTERVAL = "15m"
CANDLE_MIN = 15
MAX_PER_DAY = 15  # massimo segnali al giorno su tutti i titoli (metti 10 se ne vuoi meno)

# Oro + circa 100 azioni principali (simboli Yahoo Finance). Aggiungi o togli quello che vuoi.
STOCKS = """
AAPL MSFT NVDA AMZN GOOGL META TSLA AVGO ORCL AMD NFLX ADBE CRM INTC QCOM CSCO IBM TXN AMAT MU
PLTR UBER PYPL COIN SNOW ABNB TSM BABA NIO
JPM BAC WFC GS MS V MA BRK-B C AXP
UNH JNJ LLY PFE MRK ABBV TMO ABT
XOM CVX COP
WMT COST HD MCD NKE SBUX KO PEP PG DIS T VZ CMCSA
BA CAT GE HON LMT RTX UPS F GM
ASML.AS SAP.DE SIE.DE ALV.DE VOW3.DE MC.PA OR.PA AIR.PA TTE.PA
ENI.MI ISP.MI UCG.MI RACE.MI ENEL.MI NESN.SW
LRCX NOW INTU BKNG BLK AMGN ISRG DE LOW TGT
7203.T 0700.HK
""".split()

ASSETS = {"ORO": "GC=F"}
ASSETS.update({t: t for t in STOCKS})


def send(text):
    r = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text},
        timeout=20,
    )
    r.raise_for_status()


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / down)


def atr(df, n=14):
    pc = df["Close"].shift()
    tr = pd.concat(
        [df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def analyze(df):
    df = df.dropna()
    if len(df) < 60:
        return None
    idx = pd.DatetimeIndex(df.index)
    df.index = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    df["ema_f"] = df["Close"].ewm(span=9, adjust=False).mean()
    df["ema_s"] = df["Close"].ewm(span=21, adjust=False).mean()
    df["rsi"] = rsi(df["Close"])
    df["atr"] = atr(df)
    above = df["ema_f"] > df["ema_s"]
    df["buy"] = above & ~above.shift(1, fill_value=False) & (df["rsi"] < 70)
    df["sell"] = ~above & above.shift(1, fill_value=True) & (df["rsi"] > 30)
    df["sig"] = df["buy"] | df["sell"]
    return df.iloc[:-1]  # scarta la candela ancora in formazione


# Scarico tutti i mercati in un colpo solo
symbols = list(ASSETS.values())
raw = yf.download(symbols, period="5d", interval=INTERVAL,
                  group_by="ticker", progress=False, threads=True)

data = {}
for name, sym in ASSETS.items():
    try:
        d = analyze(raw[sym].copy())
        if d is not None and len(d):
            data[name] = d
    except Exception as e:
        print(f"Saltato {name}: {e}")

if not data:
    if TEST:
        send("Test: nessun dato disponibile (mercati chiusi?).")
    raise SystemExit(0)

now = pd.Timestamp.now(tz="UTC")
today = now.date()

# Tutti i segnali di oggi (data UTC) su tutti i mercati, in ordine di orario
events = []
for name, d in data.items():
    day = d[d.index.date == today]
    for ts, row in day[day["sig"]].iterrows():
        events.append((ts, name, row))
events.sort(key=lambda e: e[0])

# Invio solo i segnali di candele chiuse nell'ultimo quarto d'ora (niente doppioni)
sent = 0
for rank, (ts, name, row) in enumerate(events, start=1):
    close_time = ts + pd.Timedelta(minutes=CANDLE_MIN)
    age_min = (now - close_time).total_seconds() / 60
    if rank > MAX_PER_DAY or not (0 <= age_min < CANDLE_MIN):
        continue
    price, a = float(row["Close"]), float(row["atr"])
    tag = f"Segnale {rank}/{MAX_PER_DAY} di oggi"
    if row["buy"]:
        msg = (f"🟢 BUY {name} ({tag})\nPrezzo: {price:.4f}\n"
               f"Stop Loss: {price - 1.5 * a:.4f}\nTake Profit: {price + 2.5 * a:.4f}\n"
               f"RSI: {row['rsi']:.0f} | TF: {INTERVAL}")
    else:
        msg = (f"🔴 SELL {name} ({tag})\nPrezzo: {price:.4f}\n"
               f"Stop Loss: {price + 1.5 * a:.4f}\nTake Profit: {price - 2.5 * a:.4f}\n"
               f"RSI: {row['rsi']:.0f} | TF: {INTERVAL}")
    send(msg)
    sent += 1

if TEST and sent == 0:
    send(f"✅ Bot attivo su {len(data)} mercati. Segnali oggi finora: {len(events)}.")
