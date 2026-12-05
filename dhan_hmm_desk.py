import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from hmmlearn.hmm import GaussianHMM
from dhanhq import dhanhq
from datetime import datetime, time
import pytz
import warnings

warnings.filterwarnings("ignore")

# --- PAGE CONFIG ---
st.set_page_config(page_title="DhanHQ Gaussian HMM Desk", layout="wide")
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
st.sidebar.header("🧠 Strategy & Risk Controls")
nse_symbol = st.sidebar.selectbox(
    "NSE Equity Stock (Intraday MIS)",
    ["RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN", "TATAMOTORS"]
)
initial_capital = st.sidebar.number_input("Allocated Capital (₹)", value=50000, step=5000)
confidence_threshold = st.sidebar.slider("HMM Posterior Gate (%)", 60, 95, 80)
max_daily_loss_pct = st.sidebar.slider("Daily Kill-Switch (%)", 1.0, 10.0, 2.0)

# --- FETCH DHAN OFFICIAL SCRIP MASTER FOR SECURITY IDs ---
@st.cache_data(ttl=86400)
def get_dhan_security_map():
    url = "https://dhan.co"
    try:
        df_scrip = pd.read_csv(url, usecols=['SEM_EXM_EXCH_ID', 'SEM_SEGMENT', 'SEM_SMST_SECURITY_ID', 'SEM_TRADING_SYMBOL', 'SEM_INSTRUMENT_NAME'])
        nse_eq = df_scrip[
            (df_scrip['SEM_EXM_EXCH_ID'] == 'NSE') & 
            (df_scrip['SEM_INSTRUMENT_NAME'] == 'EQUITY')
        ]
        return dict(zip(nse_eq['SEM_TRADING_SYMBOL'], nse_eq['SEM_SMST_SECURITY_ID'].astype(str)))
    except Exception:
        return {
            "RELIANCE": "2885",
            "TCS": "11536",
            "HDFCBANK": "1333",
            "ICICIBANK": "4963",
            "INFY": "1594",
            "SBIN": "3045",
            "TATAMOTORS": "3456"
        }

security_map = get_dhan_security_map()
selected_sec_id = security_map.get(nse_symbol, "UNKNOWN")
st.sidebar.info(f"Mapped Dhan Security ID: **{selected_sec_id}**")

# --- DHAN ORDER EXECUTION FUNCTION ---
def place_dhan_order(mode, client_id, token, sec_id, action, qty, price):
    if mode == "PAPER TRADING (Safe Simulation)":
        return f"PAPER OK | {action} {qty} (ID: {sec_id}) @ ₹{price:.2f}"

    if not client_id or not token:
        return "BLOCKED | Enter Dhan Client ID & Token"

    try:
        dhan = dhanhq(client_id, token)
        tx_type = dhan.BUY if action == "BUY" else dhan.SELL
        
        # SAFETY LOCK: Uncomment the block below ONLY after testing in Paper Mode
        """
        response = dhan.place_order(
            security_id=str(sec_id),
            exchange_segment=dhan.NSE,
            transaction_type=tx_type,
            quantity=int(qty),
            order_type=dhan.MARKET,
            product_type=dhan.INTRA,
            price=0
        )
        return f"LIVE DHAN ORDER | Status: {response.get('status')} | ID: {response.get('data', {}).get('orderId')}"
        """
        return f"ARMED (LOCKED) | Ready to fire {action} {qty} on ID {sec_id}"
    except Exception as e:
        return f"DHAN API ERROR | {str(e)}"

# --- TRAIN 4-STATE GAUSSIAN HMM ---
@st.cache_data(ttl=60)
def run_hmm_analysis(ticker):
    yf_ticker = f"{ticker}.NS"
    df = yf.download(yf_ticker, period="10d", interval="5m", progress=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.dropna(inplace=True)

    df['Log_Return'] = np.log(df['Close'] / df['Close'].shift(1))
    df['Volatility'] = (df['High'] - df['Low']) / df['Close']
    df.dropna(inplace=True)

    X = df[['Log_Return', 'Volatility']].values
    model = GaussianHMM(n_components=4, covariance_type="full", n_iter=200, random_state=42)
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

# --- SIMULATION & INTRADAY SQUARE-OFF ENGINE ---
def simulate_dhan_desk(df, capital, conf_thresh, max_loss_pct, sec_id):
    balance = capital
    trades = []
    position = 0
    entry_price = 0

    win_prob, wl_ratio = 0.57, 1.5
    half_kelly = max(0.05, min(0.20, (win_prob - ((1 - win_prob) / wl_ratio)) / 2))

    ist = pytz.timezone('Asia/Kolkata')

    for i in range(1, len(df)):
        row = df.iloc[i]
        ts = row.name
        if ts.tzinfo is None:
            ts_ist = ts.tz_localize('UTC').tz_convert(ist)
        else:
            ts_ist = ts.tz_convert(ist)

        price = row['Close']
        regime = row['Regime']
        conf = row['Confidence']

        if ((capital - balance) / capital) * 100 >= max_loss_pct:
            break

        if ts_ist.time() >= time(15, 15) and position != 0:
            action = "SELL" if position > 0 else "BUY"
            pnl = (price - entry_price) * position if position > 0 else (entry_price - price) * abs(position)
            balance += pnl
            msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, sec_id, action, abs(position), price)
            trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Regime": "3:15 SQUARE-OFF", "Conf%": conf, "Action": action, "Price": round(price, 2), "Qty": abs(position), "PnL": round(pnl, 2), "Dhan Status": msg})
            position = 0
            continue

        if time(9, 20) <= ts_ist.time() <= time(15, 5):
            if position == 0 and conf >= conf_thresh:
                qty = int((balance * half_kelly) // price)
                if qty > 0 and regime in ["TREND UP", "TREND DOWN"]:
                    action = "BUY" if regime == "TREND UP" else "SELL"
                    position = qty if action == "BUY" else -qty
                    entry_price = price
                    msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, sec_id, action, qty, price)
                    trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Regime": regime, "Conf%": conf, "Action": action, "Price": round(price, 2), "Qty": qty, "PnL": 0.0, "Dhan Status": msg})

        if position > 0 and regime in ["TREND DOWN", "CHOP"]:
            pnl = (price - entry_price) * position
            balance += pnl
            msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, sec_id, "SELL", position, price)
            trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Regime": regime, "Conf%": conf, "Action": "EXIT LONG", "Price": round(price, 2), "Qty": position, "PnL": round(pnl, 2), "Dhan Status": msg})
            position = 0

        elif position < 0 and regime in ["TREND UP", "CHOP"]:
            pnl = (entry_price - price) * abs(position)
            balance += pnl
            msg = place_dhan_order(execution_mode, dhan_client_id, dhan_access_token, sec_id, "BUY", abs(position), price)
            trades.append({"Time (IST)": ts_ist.strftime("%Y-%m-%d %H:%M"), "Regime": regime, "Conf%": conf, "Action": "EXIT SHORT", "Price": round(price, 2), "Qty": abs(position), "PnL": round(pnl, 2), "Dhan Status": msg})
            position = 0

    return balance, pd.DataFrame(trades), half_kelly

# --- RENDER DASHBOARD ---
st.title(f"⚡ DHANHQ AI REGIME DESK — {nse_symbol}")
st.caption(f"Security ID: {selected_sec_id} | Mode: {execution_mode} | Auto Square-Off: 15:15 IST")

try:
    df = run_hmm_analysis(nse_symbol)
    final_bal, trade_log, kelly_frac = simulate_dhan_desk(df, initial_capital, confidence_threshold, max_daily_loss_pct, selected_sec_id)

    curr_regime = df['Regime'].iloc[-1]
    curr_conf = df['Confidence'].iloc[-1]
    net_pnl = final_bal - initial_capital

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Desk Balance", f"₹{final_bal:,.2f}", f"₹{net_pnl:,.2f}")
    c2.metric("Current HMM State", curr_regime, f"{curr_conf}% Confidence")
    c3.metric("Half-Kelly Stake", f"{kelly_frac*100:.1f}%", "Intraday MIS")
    c4.metric("Signal Gate", "OPEN" if curr_conf >= confidence_threshold else "FILTERED")

    color_map = {"TREND UP": "#00ff88", "TREND DOWN": "#ff4444", "CHOP": "#888888", "SQUEEZE": "#ffbb00"}
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.index, y=df['Close'], mode='lines', name='Price', line=dict(color='#4da6ff', width=1.5)))
    for reg, col in color_map.items():
        sub = df[df['Regime'] == reg]
        fig.add_trace(go.Scatter(x=sub.index, y=sub['Close'], mode='markers', name=reg, marker=dict(color=col, size=6)))
    fig.update_layout(template="plotly_dark", title=f"{nse_symbol} (Dhan ID: {selected_sec_id}) — Regime Map", height=420)
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("📡 DhanHQ Order & Simulation Log")
    if not trade_log.empty:
        st.dataframe(trade_log.tail(15), use_container_width=True)
    else:
