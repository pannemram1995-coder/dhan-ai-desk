import yfinance as yf
import pandas as pd
import numpy as np
import requests
from hmmlearn.hmm import GaussianHMM

BOT_TOKEN = "9138038325:AAHMbyd3IDXz-B1eTMU5olVIGwhs926yGto"
CHAT_ID = "722809559"

INDEX_MAP = {
    "NIFTY 50": ("^NSEI", 50, 65, "NIFTY"),
    "BANKNIFTY": ("^NSEBANK", 100, 30, "BANKNIFTY"),
    "SENSEX": ("^BSESN", 100, 20, "SENSEX")
}

def analyze_index(name, ticker, step, lot, prefix):
    try:
        df = yf.download(ticker, period="15d", interval="5m", progress=False)
        if df is None or df.empty:
            return f"• {name}: Market closed / Data unavailable"
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna().copy()
        df['Ret'] = np.log(df['Close'] / df['Close'].shift(1)) * 100
        df['Vol'] = ((df['High'] - df['Low']) / df['Close']) * 100
        df.replace([np.inf, -np.inf], np.nan, inplace=True)
        df.dropna(inplace=True)
        if len(df) < 20:
            return f"• {name}: Insufficient candles"
        X = df[['Ret', 'Vol']].values + np.random.default_rng(42).normal(0, 1e-5, size=(len(df), 2))
        model = GaussianHMM(n_components=4, covariance_type="diag", min_covar=1e-3, n_iter=100, random_state=42).fit(X)
        states, probs = model.predict(X), model.predict_proba(X)
        stats = [(s, df['Ret'][states == s].mean() if np.any(states == s) else 0, df['Vol'][states == s].mean() if np.any(states == s) else 0) for s in range(4)]
        sq = sorted(stats, key=lambda x: x[2])[0][0]
        rem = sorted([x for x in stats if x[0] != sq], key=lambda x: x[1])
        lmap = {rem[2][0]: "TREND UP", rem[0][0]: "TREND DOWN", rem[1][0]: "CHOP", sq: "SQUEEZE"}
        reg, conf, spot = lmap[states[-1]], round(float(np.max(probs[-1])) * 100, 1), round(float(df['Close'].iloc[-1]), 2)
        strike = int(round(spot / step) * step)
        if conf >= 85.0 and reg in ["TREND UP", "TREND DOWN"]:
            opt = "CE" if reg == "TREND UP" else "PE"
            return f"✅ {name} ({spot}) -> {reg} ({conf}%)\n   Signal: BUY {prefix} {strike} {opt} (1 Lot={lot})"
        return f"⏳ {name} ({spot}) -> {reg} ({conf}%)\n   Signal: DO NOT CARRY OVERNIGHT"
    except Exception as e:
        return f"⚠️ {name}: {str(e)}"

lines = ["🌙 DHANHQ ₹30K OVERNIGHT BTST ALERT (3:10 PM IST)"]
for idx_name, (tkr, stp, lt, pfx) in INDEX_MAP.items():
    lines.append(analyze_index(idx_name, tkr, stp, lt, pfx))

resp = requests.post(
    f"https://telegram.org{BOT_TOKEN}/sendMessage",
    data={"chat_id": CHAT_ID, "text": "\n\n".join(lines)},
    timeout=20
)
print("Status:", resp.status_code, resp.text)
