import yfinance as yf
import pandas as pd
import numpy as np
import requests
from hmmlearn.hmm import GaussianHMM

TOKEN = "9138038325:AAHMbyd3IDXz-B1eTMU5olVIGwhs926yGto"
CHAT = "5008731799"

ITEMS = [
    ("NIFTY 50", "^NSEI", 50, 65, "NIFTY"),
    ("BANKNIFTY", "^NSEBANK", 100, 30, "BANKNIFTY"),
    ("SENSEX", "^BSESN", 100, 20, "SENSEX")
]

out = ["🌙 DHANHQ 30K OVERNIGHT BTST ALERT (3:10 PM IST)"]

for name, tkr, step, lot, pfx in ITEMS:
    try:
        df = yf.download(tkr, period="15d", interval="5m", progress=False, multi_level_index=False)
        if df is None or df.empty:
            out.append(f"⚠️ {name}: Market closed / No data")
            continue
        df["Ret"] = np.log(df["Close"] / df["Close"].shift(1)) * 100
        df["Vol"] = ((df["High"] - df["Low"]) / df["Close"]) * 100
        df = df.replace([np.inf, -np.inf], np.nan).dropna()
        X = df[["Ret", "Vol"]].values + np.random.default_rng(42).normal(0, 1e-5, size=(len(df), 2))
        m = GaussianHMM(n_components=4, covariance_type="diag", min_covar=1e-3, n_iter=100, random_state=42).fit(X)
        st, pr = m.predict(X), m.predict_proba(X)
        stats = [(k, df["Ret"][st == k].mean() if np.any(st == k) else 0, df["Vol"][st == k].mean() if np.any(st == k) else 0) for k in range(4)]
        sq = sorted(stats, key=lambda x: x[2])[0][0]
        rem = sorted([x for x in stats if x[0] != sq], key=lambda x: x[1])
        lmap = {rem[2][0]: "TREND UP", rem[0][0]: "TREND DOWN", rem[1][0]: "CHOP", sq: "SQUEEZE"}
        reg = lmap[st[-1]]
        conf = round(float(np.max(pr[-1])) * 100, 1)
        spot = round(float(df["Close"].iloc[-1]), 2)
        strike = int(round(spot / step) * step)
        if conf >= 85.0 and reg in ["TREND UP", "TREND DOWN"]:
            opt = "CE" if reg == "TREND UP" else "PE"
            out.append(f"✅ {name} ({spot}) -> {reg} ({conf}%) | BUY {pfx} {strike} {opt} (1 Lot={lot})")
        else:
            out.append(f"⏳ {name} ({spot}) -> {reg} ({conf}%) | DO NOT CARRY")
    except Exception as e:
        out.append(f"⚠️ {name}: {e}")

tg_url = "https://api." + "telegram.org/bot" + TOKEN + "/sendMessage"
requests.post(tg_url, data={"chat_id": CHAT, "text": "\n\n".join(out)}, timeout=20)
