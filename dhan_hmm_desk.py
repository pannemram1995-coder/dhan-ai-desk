import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from hmmlearn.hmm import GaussianHMM
from dhanhq import dhanhq
from datetime import time
import pytz, warnings

warnings.filterwarnings("ignore")
st.set_page_config(page_title="DhanHQ AI Desk", layout="wide")
st.markdown("<style>.main{background-color:#0b0e11;color:#e6edf3;}.stMetric{background-color:#161b22;padding:15px;border-radius:8px;border:1px solid #30363d;}</style>", unsafe_allow_html=True)

st.sidebar.header("⚡ DhanHQ Connection")
execution_mode = st.sidebar.radio("Execution Mode", ["PAPER TRADING (Safe Simulation)", "LIVE DHANHQ API"])
dhan_client_id = st.sidebar.text_input("Dhan Client ID", type="password")
dhan_access_token = st.sidebar.text_input("Dhan Access Token", type="password")

st.sidebar.divider()
st.sidebar.header("🎯 Instrument & Risk")
segment = st.sidebar.radio("Segment", ["Index Options (Nifty / BankNifty / Sensex)", "NSE Equity Stocks (Intraday MIS)"])
if segment == "Index Options (Nifty / BankNifty / Sensex)":
    selected_asset = st.sidebar.selectbox("Select Index", ["NIFTY 50", "BANKNIFTY", "SENSEX"])
else:
    selected_asset = st.sidebar.selectbox("Select Stock", ["RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN", "TATAMOTORS"])

initial_capital = st.sidebar.number_input("Capital (₹)", value=50000, step=5000)
confidence_threshold = st.sidebar.slider("HMM Gate (%)", 60, 95, 80)
max_daily_loss_pct = st.sidebar.slider("Kill-Switch (%)", 1.0, 10.0, 2.5)

YF_MAP = {"NIFTY 50": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN", "RELIANCE": "RELIANCE.NS", "TCS": "TCS.NS", "HDFCBANK": "HDFCBANK.NS", "ICICIBANK": "ICICIBANK.NS", "INFY": "INFY.NS", "SBIN": "SBIN.NS", "TATAMOTORS": "TATAMOTORS.NS"}
INDEX_SPECS = {"NIFTY 50": (50, 65, "NIFTY"), "BANKNIFTY": (100, 30, "BANKNIFTY"), "SENSEX": (100, 20, "SENSEX")}

def get_atm_opt(idx, spot, reg):
    step, lot, pfx = INDEX_SPECS[idx]
    strike = int(round(spot / step) * step)
    opt = "CE" if reg == "TREND UP" else "PE"
    return f"{pfx} {strike} {opt}", opt, lot

def dhan_order(mode, cid, tok, lbl, act, qty, prc):
    if mode == "PAPER TRADING (Safe Simulation)":
        return f"PAPER | {act} {qty} [{lbl}] @ ₹{prc:.2f}"
    if not cid or not tok:
        return "BLOCKED | Enter Dhan ID & Token"
    try:
        dhanhq(cid, tok)
        return f"ARMED (LOCKED) | {act} {qty} [{lbl}]"
    except Exception as e:
        return f"API ERROR | {e}"

@st.cache_data(ttl=60, show_spinner=False)
def run_hmm(asset):
    df = yf.download(YF_MAP[asset], period="10d", interval="5m", progress=False)
    if df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.dropna(inplace=True)
    df['Ret'] = np.log(df['Close'] / df['Close'].shift(1)) * 100
    df['Vol'] = ((df['High'] - df['Low']) / df['Close']) * 100
    df.replace([np.inf, -np.inf], np.nan, inplace=True)
    df.dropna(inplace=True)
    X = df[['Ret', 'Vol']].values + np.random.default_rng(42).normal(0, 1e-5, size=(len(df), 2))
    model = GaussianHMM(n_components=4, covariance_type="diag", min_covar=1e-3, n_iter=100, random_state=42).fit(X)
    states, probs = model.predict(X), model.predict_proba(X)
    stats = [(s, df['Ret'][states == s].mean() if np.any(states == s) else 0, df['Vol'][states == s].mean() if np.any(states == s) else 0) for s in range(4)]
    sq = sorted(stats, key=lambda x: x[2])[0][0]
    rem = sorted([x for x in stats if x[0] != sq], key=lambda x: x[1])
    lmap = {rem[2][0]: "TREND UP", rem[0][0]: "TREND DOWN", rem[1][0]: "CHOP", sq: "SQUEEZE"}
    df['Regime'] = [lmap[s] for s in states]
    df['Conf'] = [round(np.max(p) * 100, 1) for p in probs]
    return df

def simulate(df, asset, is_opt, cap, gate, max_loss):
    bal, trades, pos, e_spot, e_prem, contract, qty = cap, [], 0, 0, 0, "", 0
    ist = pytz.timezone('Asia/Kolkata')
    for i in range(1, len(df)):
        r = df.iloc[i]
        ts = r.name.tz_localize('UTC').tz_convert(ist) if r.name.tzinfo is None else r.name.tz_convert(ist)
        spot, reg, conf = r['Close'], r['Regime'], r['Conf']
        if ((cap - bal) / cap) * 100 >= max_loss:
            break
        if ts.time() >= time(15, 15) and pos != 0:
            if is_opt:
                ex_p = max(5.0, e_prem + ((spot - e_spot) * 0.52 if pos > 0 else (e_spot - spot) * 0.52))
                pnl = (ex_p - e_prem) * qty
                bal += pnl
                trades.append({"Time": ts.strftime("%m-%d %H:%M"), "Contract": contract, "Regime": "3:15 EXIT", "Conf%": conf, "Action": "EXIT", "Price": round(ex_p, 2), "Qty": qty, "PnL": round(pnl, 2), "Status": dhan_order(execution_mode, dhan_client_id, dhan_access_token, contract, "SELL", qty, ex_p)})
            else:
                act = "SELL" if pos > 0 else "BUY"
                pnl = (spot - e_spot) * pos if pos > 0 else (e_spot - spot) * abs(pos)
                bal += pnl
                trades.append({"Time": ts.strftime("%m-%d %H:%M"), "Contract": asset, "Regime": "3:15 EXIT", "Conf%": conf, "Action": act, "Price": round(spot, 2), "Qty": abs(pos), "PnL": round(pnl, 2), "Status": dhan_order(execution_mode, dhan_client_id, dhan_access_token, asset, act, abs(pos), spot)})
            pos = 0
            continue
        if time(9, 20) <= ts.time() <= time(15, 5) and pos == 0 and conf >= gate and reg in ["TREND UP", "TREND DOWN"]:
            if is_opt:
                contract, opt, lot = get_atm_opt(asset, spot, reg)
                e_prem = round(spot * 0.0065, 2)
                qty = max(1, int((bal * 0.142) // (e_prem * lot))) * lot
                if bal >= e_prem * qty:
                    pos, e_spot = (1 if opt == "CE" else -1), spot
                    trades.append({"Time": ts.strftime("%m-%d %H:%M"), "Contract": contract, "Regime": reg, "Conf%": conf, "Action": f"BUY {opt}", "Price": e_prem, "Qty": qty, "PnL": 0.0, "Status": dhan_order(execution_mode, dhan_client_id, dhan_access_token, contract, "BUY", qty, e_prem)})
            else:
                qty = int((bal * 0.142) // spot)
                if qty > 0:
                    act = "BUY" if reg == "TREND UP" else "SELL"
                    pos, e_spot, contract = (qty if act == "BUY" else -qty), spot, asset
                    trades.append({"Time": ts.strftime("%m-%d %H:%M"), "Contract": asset, "Regime": reg, "Conf%": conf, "Action": act, "Price": round(spot, 2), "Qty": qty, "PnL": 0.0, "Status": dhan_order(execution_mode, dhan_client_id, dhan_access_token, asset, act, qty, spot)})
        elif pos != 0:
            flip = (pos > 0 and reg in ["TREND DOWN", "CHOP"]) or (pos < 0 and reg in ["TREND UP", "CHOP"])
            if is_opt:
                c_prem = max(5.0, e_prem + ((spot - e_spot) * 0.52 if pos > 0 else (e_spot - spot) * 0.52))
                if flip or c_prem <= e_prem * 0.70:
                    pnl = (c_prem - e_prem) * qty
                    bal += pnl
                    trades.append({"Time": ts.strftime("%m-%d %H:%M"), "Contract": contract, "Regime": reg, "Conf%": conf, "Action": "EXIT", "Price": round(c_prem, 2), "Qty": qty, "PnL": round(pnl, 2), "Status": dhan_order(execution_mode, dhan_client_id, dhan_access_token, contract, "SELL", qty, c_prem)})
                    pos = 0
            elif flip:
                act = "SELL" if pos > 0 else "BUY"
                pnl = (spot - e_spot) * pos if pos > 0 else (e_spot - spot) * abs(pos)
                bal += pnl
                trades.append({"Time": ts.strftime("%m-%d %H:%M"), "Contract": asset, "Regime": reg, "Conf%": conf, "Action": f"EXIT {act}", "Price": round(spot, 2), "Qty": abs(pos), "PnL": round(pnl, 2), "Status": dhan_order(execution_mode, dhan_client_id, dhan_access_token, asset, act, abs(pos), spot)})
                pos = 0
    return bal, pd.DataFrame(trades)

is_opt = (segment == "Index Options (Nifty / BankNifty / Sensex)")
st.title(f"⚡ DHANHQ AI DESK — {selected_asset}")
st.caption(f"{segment} | {execution_mode} | Auto Square-Off: 15:15 IST")

df = run_hmm(selected_asset)
if df.empty:
    st.warning("Data loading... Tap Rerun in top-right menu.")
else:
    bal, log = simulate(df, selected_asset, is_opt, initial_capital, confidence_threshold, max_daily_loss_pct)
    spot, reg, conf = df['Close'].iloc[-1], df['Regime'].iloc[-1], df['Conf'].iloc[-1]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Desk Balance", f"₹{bal:,.2f}", f"₹{bal - initial_capital:,.2f}")
    c2.metric("HMM State", reg, f"{conf}% Conf")
    if is_opt:
        atm, _, lot = get_atm_opt(selected_asset, spot, "TREND UP" if reg == "TREND UP" else "TREND DOWN")
        c3.metric("ATM Option", atm, f"Lot: {lot}")
        c4.metric("Signal Gate", f"BUY {atm}" if (conf >= confidence_threshold and reg in ["TREND UP", "TREND DOWN"]) else "WAIT")
    else:
        c3.metric("Half-Kelly", "14.2%", "Intraday MIS")
        c4.metric("Signal Gate", "OPEN" if conf >= confidence_threshold else "FILTERED")

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.index, y=df['Close'], mode='lines', name='Spot', line=dict(color='#4da6ff', width=1.5)))
    for r_name, col in {"TREND UP": "#00ff88", "TREND DOWN": "#ff4444", "CHOP": "#888888", "SQUEEZE": "#ffbb00"}.items():
        sub = df[df['Regime'] == r_name]
        fig.add_trace(go.Scatter(x=sub.index, y=sub['Close'], mode='markers', name=r_name, marker=dict(color=col, size=6)))
    fig.update_layout(template="plotly_dark", title=f"{selected_asset} Regime Map", height=350)
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("📡 DhanHQ Order & Simulation Log")
    st.dataframe(log.tail(15), use_container_width=True, hide_index=True) if not log.empty else st.info("No trades above threshold yet.")

    st.divider()
    if st.button("🚀 Scan Nifty, BankNifty, Sensex & Top Stocks"):
        rows = []
