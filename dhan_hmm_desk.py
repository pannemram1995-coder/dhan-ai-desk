import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from hmmlearn.hmm import GaussianHMM
from dhanhq import dhanhq
from datetime import time
import pytz
import warnings

warnings.filterwarnings("ignore")

st.set_page_config(page_title="DhanHQ AI Options & Equity Desk", layout="wide")
st.markdown("""
<style>
.main { background-color: #0b0e11; color: #e6edf3; }
.stMetric { background-color: #161b22; padding: 15px; border-radius: 8px; border: 1px solid #30363d; }
</style>
""", unsafe_allow_html=True)

# --- SIDEBAR: DHANHQ CREDENTIALS & CONTROLS ---
st.sidebar.header("⚡ DhanHQ API Connection")
execution_mode = st.sidebar.radio(
    "Execution Mode",
    ["PAPER TRADING (Safe Simulation)", "LIVE DHANHQ API"]
)
dhan_client_id = st.sidebar.text_input("Dhan Client ID", type="password")
dhan_access_token = st.sidebar.text_input("Dhan Access Token", type="password")

st.sidebar.divider()
st.sidebar.header("🎯 Instrument & Strategy")
segment = st.sidebar.radio(
    "Trading Segment",
    ["Index Options (Nifty / BankNifty / Sensex)", "NSE Equity Stocks (Intraday MIS)"]
)

if segment == "Index Options (Nifty / BankNifty / Sensex)":
    selected_asset = st.sidebar.selectbox("Select Index", ["NIFTY 50", "BANKNIFTY", "SENSEX"])
else:
    selected_asset = st.sidebar.selectbox(
        "Select NSE Stock",
        ["RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN", "TATAMOTORS"]
    )

initial_capital = st.sidebar.number_input("Allocated Capital (₹)", value=50000, step=5000)
confidence_threshold = st.sidebar.slider("HMM Posterior Gate (%)", 60, 95, 80)
max_daily_loss_pct = st.sidebar.slider("Daily Kill-Switch (%)", 1.0, 10.0, 2.5)

# --- TICKER & DHAN MAPPING ---
YF_MAP = {
    "NIFTY 50": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
    "RELIANCE": "RELIANCE.NS",
    "TCS": "TCS.NS",
    "HDFCBANK": "HDFCBANK.NS",
    "ICICIBANK": "ICICIBANK.NS",
    "INFY": "INFY.NS",
    "SBIN": "SBIN.NS",
    "TATAMOTORS": "TATAMOTORS.NS"
}

DHAN_EQ_ID = {
    "NIFTY 50": "IDX_13",
    "BANKNIFTY": "IDX_25",
    "SENSEX": "IDX_51",
    "RELIANCE": "2885",
    "TCS": "11536",
    "HDFCBANK": "1333",
    "ICICIBANK": "4963",
    "INFY": "1594",
    "SBIN": "3045",
    "TATAMOTORS": "3456"
}

INDEX_SPECS = {
    "NIFTY 50": {"step": 50, "lot": 65, "prefix": "NIFTY"},
    "BANKNIFTY": {"step": 100, "lot": 30, "prefix": "BANKNIFTY"},
    "SENSEX": {"step": 100, "lot": 20, "prefix": "SENSEX"}
}

def get_atm_option_contract(index_name, spot_price, regime):
    spec = INDEX_SPECS[index_name]
    atm_strike = int(round(spot_price / spec["step"]) * spec["step"])
    opt_type = "CE" if regime == "TREND UP" else "PE"
    return f"{spec['prefix']} {atm_strike} {opt_type}", atm_strike, opt_type, spec["lot"]

def place_dhan_order(mode, client_id, token, instrument_label, action, qty, price):
    if mode == "PAPER TRADING (Safe Simulation)":
        return f"PAPER OK | {action} {qty} [{instrument_label}] @ ₹{price:.2f}"
    if not client_id or not token:
        return "BLOCKED | Enter Dhan Client ID & Token"
    try:
        dhan = dhanhq(client_id, token)
        return f"ARMED (LOCKED) | Ready: {action} {qty} [{instrument_label}]"
    except Exception as e:
        return f"DHAN API ERROR | {str(e)}"

# --- FAST GAUSSIAN HMM ENGINE ---
@st.cache_data(ttl=60, show_spinner=False)
def run_hmm_analysis(asset_name):
    yf_ticker = YF_MAP[asset_name]
    df = yf.download(yf_ticker, period="10d", interval="5m", progress=False)
    if df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.dropna(inplace=True)

    rng = np.random.default_rng(42)
    df['Log_Return'] = np.log(df['Close'] / df['Close'].shift(1)) * 100
    df['Volatility'] = ((df['High'] - df['Low']) / df['Close']) * 100
    df.replace([np.inf, -np.inf], np.nan, inplace=True)
    df.dropna(inplace=True)

    X = df[['Log_Return', 'Volatility']].values + rng.normal(0, 1e-5, size=(len(df), 2))
    model = GaussianHMM(n_components=4, covariance_type="diag", min_covar=1e-3, n_iter=100, random_state=42)
    model.fit(X)

    hidden_states = model.predict(X)
    posterior_probs = model.predict_proba(X)

    state_stats = []
    for s in range(4):
        mask = (hidden_states == s)
        mean_ret = df['Log_Return'][mask].mean() if np.any(mask) else 0
        mean_vol = df['Volatility'][mask].mean() if np.any(mask) else 0
        state_stats.append((s, mean_ret, mean_vol))

    squeeze_state = sorted(state_stats, key=lambda x: x[2])[0][0]
    remaining = [x for x in state_stats if x[0] != squeeze_state]
    sorted_ret = sorted(remaining, key=lambda x: x[1])

    label_map = {
        sorted_ret[2][0]: "TREND UP",
        sorted_ret[0][0]: "TREND DOWN",
        sorted_ret[1][0]: "CHOP",
        squeeze_state: "SQUEEZE"
    }

    df['Regime'] = [label_map[s] for s in hidden_states]
    df['Confidence'] = [round(np.max(p) * 100, 1) for p in posterior_probs]
    return df

# --- SIMULATION ENGINE ---
def simulate_desk(df, asset_name, is_options, capital, conf_thresh, max_loss_pct):
    balance = capital
    trades = []
    position = 0
    entry_spot = 0
    entry_opt_prem = 0
    active_contract = ""
    lot_qty = 0

    win_prob, wl_ratio = 0.56, 1.6
    half_kelly = max(0.05, min(0.20, (win_prob - ((1 - win_prob) / wl_ratio)) / 2))
    ist = pytz.timezone('Asia/Kolkata')

    for i in range(1, len(df)):
        row = df.iloc[i]
        ts = row.name
        ts_ist = ts.tz_localize('UTC').tz_convert(ist) if ts.tzinfo is None else ts.tz_convert(ist)

        spot = row['Close']
        regime = row['Regime']
        conf = row['Confidence']

        if ((capital - balance) / capital) * 100 >= max_loss_pct:
            break

        if ts_ist.time() >= time(15, 15) and position != 0:
            if is_options:
                delta_move = (spot - entry_spot) * 0.52 if position > 0 else (entry_spot - spot) * 0.52
                exit_prem = max(5.0, entry_opt_prem + delta_move)
                pnl = (exit_prem - entry_opt_prem) * lot_qty
                balance += pnl
                msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, active_contract, "SELL (EXIT)", lot_qty, exit_prem)
                trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Contract": active_contract, "Regime": "3:15 SQUARE-OFF", "Conf%": conf, "Action": "EXIT OPT", "Price": round(exit_prem, 2), "Qty": lot_qty, "PnL": round(pnl, 2), "Dhan Status": msg})
            else:
                action = "SELL" if position > 0 else "BUY"
                pnl = (spot - entry_spot) * position if position > 0 else (entry_spot - spot) * abs(position)
                balance += pnl
                msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, asset_name, action, abs(position), spot)
                trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Contract": asset_name, "Regime": "3:15 SQUARE-OFF", "Conf%": conf, "Action": action, "Price": round(spot, 2), "Qty": abs(position), "PnL": round(pnl, 2), "Dhan Status": msg})
            position = 0
            continue

        if time(9, 20) <= ts_ist.time() <= time(15, 5):
            if position == 0 and conf >= conf_thresh and regime in ["TREND UP", "TREND DOWN"]:
                if is_options:
                    contract, strike, opt_type, lot_size = get_atm_option_contract(asset_name, spot, regime)
                    est_prem = round(spot * 0.0065, 2)
                    lots = max(1, int((balance * half_kelly) // (est_prem * lot_size)))
                    lot_qty = lots * lot_size
                    if balance >= est_prem * lot_qty:
                        position = 1 if opt_type == "CE" else -1
                        entry_spot = spot
                        entry_opt_prem = est_prem
                        active_contract = contract
                        msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, contract, "BUY", lot_qty, est_prem)
                        trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Contract": contract, "Regime": regime, "Conf%": conf, "Action": f"BUY {opt_type}", "Price": est_prem, "Qty": lot_qty, "PnL": 0.0, "Dhan Status": msg})
                else:
                    qty = int((balance * half_kelly) // spot)
                    if qty > 0:
                        action = "BUY" if regime == "TREND UP" else "SELL"
                        position = qty if action == "BUY" else -qty
                        entry_spot = spot
                        active_contract = asset_name
                        msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, asset_name, action, qty, spot)
                        trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Contract": asset_name, "Regime": regime, "Conf%": conf, "Action": action, "Price": round(spot, 2), "Qty": qty, "PnL": 0.0, "Dhan Status": msg})

        if position != 0:
            should_exit = (position > 0 and regime in ["TREND DOWN", "CHOP"]) or (position < 0 and regime in ["TREND UP", "CHOP"])
            if is_options:
                delta_move = (spot - entry_spot) * 0.52 if position > 0 else (entry_spot - spot) * 0.52
                curr_prem = max(5.0, entry_opt_prem + delta_move)
                if curr_prem <= entry_opt_prem * 0.70:
                    should_exit = True
                if should_exit:
                    pnl = (curr_prem - entry_opt_prem) * lot_qty
                    balance += pnl
                    msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, active_contract, "SELL (EXIT)", lot_qty, curr_prem)                    trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Contract": active_contract, "Regime": regime, "Conf%": conf, "Action": "EXIT OPT", "Price": round(curr_prem, 2), "Qty": lot_qty, "PnL": round(pnl, 2), "Dhan Status": msg})
                    position = 0
            elif should_exit:
                action = "SELL" if position > 0 else "BUY"
                pnl = (spot - entry_spot) * position if position > 0 else (entry_spot - spot) * abs(position)
                balance += pnl
                msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, asset_name, action, abs(position), spot)
                trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Contract": asset_name, "Regime": regime, "Conf%": conf, "Action": f"EXIT {action}", "Price": round(spot, 2), "Qty": abs(position), "PnL": round(pnl, 2), "Dhan Status": msg})
                position = 0

    return balance, pd.DataFrame(trades), half_kelly

is_opt_mode = (segment == "Index Options (Nifty / BankNifty / Sensex)")
st.title(f"⚡ DHANHQ AI DESK — {selected_asset}")
st.caption(f"Segment: {segment} | Mode: {execution_mode} | Auto Square-Off: 15:15 IST")

df = run_hmm_analysis(selected_asset)
if df.empty:
    st.warning("Market data temporarily unavailable. Tap Rerun in top-right menu.")
else:
    final_bal, trade_log, kelly_frac = simulate_desk(df, selected_asset, is_opt_mode, initial_capital, confidence_threshold, max_daily_loss_pct)
    curr_spot, curr_regime, curr_conf = df['Close'].iloc[-1], df['Regime'].iloc[-1], df['Confidence'].iloc[-1]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Desk Balance", f"₹{final_bal:,.2f}", f"₹{final_bal - initial_capital:,.2f}")
    c2.metric("Current HMM State", curr_regime, f"{curr_conf}% Confidence")

    if is_opt_mode:
        atm_label, _, _, lot_sz = get_atm_option_contract(selected_asset, curr_spot, "TREND UP" if curr_regime == "TREND UP" else "TREND DOWN")
        signal_text = f"BUY {atm_label}" if (curr_conf >= confidence_threshold and curr_regime in ["TREND UP", "TREND DOWN"]) else "NO TRADE (WAIT)"
        c3.metric("ATM Option Signal", atm_label, f"Lot Size: {lot_sz}")
        c4.metric("Execution Gate", signal_text)
    else:
        c3.metric("Half-Kelly Stake", f"{kelly_frac*100:.1f}%", f"Dhan ID: {DHAN_EQ_ID.get(selected_asset)}")
        c4.metric("Signal Gate", "OPEN" if curr_conf >= confidence_threshold else "FILTERED")

    color_map = {"TREND UP": "#00ff88", "TREND DOWN": "#ff4444", "CHOP": "#888888", "SQUEEZE": "#ffbb00"}
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.index, y=df['Close'], mode='lines', name='Spot Price', line=dict(color='#4da6ff', width=1.5)))
    for reg, col in color_map.items():
        sub = df[df['Regime'] == reg]
        fig.add_trace(go.Scatter(x=sub.index, y=sub['Close'], mode='markers', name=reg, marker=dict(color=col, size=6)))
    fig.update_layout(template="plotly_dark", title=f"{selected_asset} — Live 4-State HMM Regime Map", height=360)
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("📡 DhanHQ Order & Simulation Log")
    if not trade_log.empty:
        st.dataframe(trade_log.tail(15), use_container_width=True, hide_index=True)
    else:
        st.info("No trades triggered above the confidence threshold in this window.")

    st.divider()
    st.subheader("🔍 All-Market HMM Scanner")
    if st.button("🚀 Scan Nifty, BankNifty, Sensex & Top Stocks Now"):
        scan_rows = []
        items = ["NIFTY 50", "BANKNIFTY", "SENSEX", "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN"]
        for item in items:
            try:
                sdf = run_hmm_analysis(item)
                if not sdf.empty:
                    s_price, s_reg, s_conf = sdf['Close'].iloc[-1], sdf['Regime'].iloc[-1], sdf['Confidence'].iloc[-1]
                    if item in ["NIFTY 50", "BANKNIFTY", "SENSEX"] and s_reg in ["TREND UP", "TREND DOWN"]:
                        act_hint = f"BUY {get_atm_option_contract(item, s_price, s_reg)[0]}"
                    elif s_reg == "TREND UP":
                        act_hint = "BUY EQUITY"
                    elif s_reg == "TREND DOWN":
                        act_hint = "SHORT EQUITY"
                    else:
                        act_hint = "WAIT (CHOP/SQUEEZE)"
                    scan_rows.append({"Instrument": item, "Spot": round(s_price, 2), "Regime": s_reg, "Conf%": s_conf, "Signal": act_hint})
            except Exception:
                pass
        if scan_rows:
            st.dataframe(pd.DataFrame(scan_rows), use_container_width=True, hide_index=True)
                      
