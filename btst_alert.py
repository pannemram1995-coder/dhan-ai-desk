import os
import requests
import pandas as pd
from datetime import datetime, timezone, timedelta
from dhanhq import dhanhq, DhanContext

CLIENT_ID = os.environ.get("DHAN_CLIENT_ID")
ACCESS_TOKEN = os.environ.get("DHAN_ACCESS_TOKEN")
NTFY_TOPIC = "pavan_dhan_algo_99"

PAPER_TRADE = True
MAX_TRADES_PER_DAY = 2
LOTS_TO_TRADE = 1

dhan_context = DhanContext(CLIENT_ID, ACCESS_TOKEN)
dhan = dhanhq(dhan_context)

def send_alerts(msg):
    ntfy_url = f"https://ntfy.sh{NTFY_TOPIC}"
    requests.post(ntfy_url, data=msg.encode("utf-8"), headers={"Title": "Dhan Algo Test Signal"})

def get_master_df():
    # DhanHQ లైబ్రరీ అధికారిక మెథడ్ ద్వారా CSV డౌన్‌లోడ్
    csv_url = "https://dhan.co"
    df = pd.read_csv(csv_url, low_memory=False, on_bad_lines="skip")
    df.columns = [c.strip().upper() for c in df.columns]
    return df

def find_col(df, candidates):
    for c in candidates:
        if c in df.columns:
            return c
    raise KeyError(f"Columns found: {list(df.columns[:10])}")

def get_today_order_count():
    try:
        orders = dhan.get_order_list()
        if orders.get("status") == "success" and orders.get("data"):
            return len([o for o in orders["data"] if o.get("orderStatus") not in ["REJECTED", "CANCELLED"]])
    except Exception:
        pass
    return 0

def get_option_security_id(df, exch_id, symbol, expiry, strike, opt_type):
    c_exch = find_col(df, ["SEM_EXM_EXCH_ID", "EXCH_ID"])
    c_sym = find_col(df, ["SEM_TRADING_SYMBOL", "UNDERLYING_SYMBOL", "SYMBOL_NAME"])
    c_exp = find_col(df, ["SEM_EXPIRY_DATE", "SM_EXPIRY_DATE"])
    c_strk = find_col(df, ["SEM_STRIKE_PRICE", "STRIKE_PRICE"])
    c_opt = find_col(df, ["SEM_OPTION_TYPE", "OPTION_TYPE"])
    c_id = find_col(df, ["SEM_SMST_SECURITY_ID", "SECURITY_ID"])
    c_lot = find_col(df, ["SEM_LOT_UNITS", "LOT_SIZE"])

    sub = df[
        (df[c_exch].astype(str).str.strip() == exch_id) &
        (df[c_sym].astype(str).str.upper().str.startswith(symbol)) &
        (df[c_exp].astype(str).str.startswith(expiry)) &
        (pd.to_numeric(df[c_strk], errors="coerce") == float(strike)) &
        (df[c_opt].astype(str).str.strip() == opt_type)
    ]
    if not sub.empty:
        return str(sub.iloc[0][c_id]), int(float(sub.iloc[0][c_lot]))
    return None, 0

def place_auto_trade(df, exch_id, exch_segment, symbol, expiry, strike, opt_type, ltp):
    sec_id, lot_size = get_option_security_id(df, exch_id, symbol, expiry, strike, opt_type)
    if not sec_id:
        return f"⚠️ Option ID Not Found ({symbol} {strike} {opt_type})"

    qty = lot_size * LOTS_TO_TRADE
    sl_price = round(ltp * 0.80, 1)
    tgt_price = round(ltp * 1.35, 1)

    if PAPER_TRADE:
        return f"🧪 [TEST MODE] Virtual BUY {symbol} {strike} {opt_type} | Qty: {qty} @ ₹{ltp} | SL: ₹{sl_price} | Tgt: ₹{tgt_price}"

    if get_today_order_count() >= MAX_TRADES_PER_DAY:
        return f"⚠️ Max Trades ({MAX_TRADES_PER_DAY}) Reached."

    order_res = dhan.place_order(
        security_id=sec_id, exchange_segment=exch_segment,
        transaction_type=dhan.BUY, quantity=qty,
        order_type=dhan.MARKET, product_type=dhan.INTRA, price=0
    )
    if order_res.get("status") == "success":
        dhan.place_order(
            security_id=sec_id, exchange_segment=exch_segment,
            transaction_type=dhan.SELL, quantity=qty,
            order_type=dhan.SLM, product_type=dhan.INTRA,
            price=0, trigger_price=sl_price
        )
        return f"✅ LIVE ORDER PLACED! Qty: {qty} | SL: ₹{sl_price} | Tgt: ₹{tgt_price}"
    return f"❌ ORDER FAILED: {order_res.get('remarks', order_res)}"

def analyze_and_trade(df, name, sym_code, under_id, under_seg, order_exch, order_seg):
    try:
        exp_res = dhan.expiry_list(under_security_id=under_id, under_exchange_segment=under_seg)
        if exp_res.get("status") != "success" or not exp_res.get("data"):
            return f"🔹 {name}: Market Closed\n\n"

        expiry = exp_res["data"][0]
        oc_res = dhan.option_chain(under_security_id=under_id, under_exchange_segment=under_seg, expiry=expiry)
        if oc_res.get("status") != "success":
            return f"🔹 {name}: Option Chain Unavailable\n\n"

        spot = oc_res["data"]["last_price"]
        oc = oc_res["data"]["oc"]

        ce_vol = pe_vol = 0
        ce_gam_w = pe_gam_w = 0.0

        for strike_str, data in oc.items():
            strike = float(strike_str)
            if abs(strike - spot) <= (spot * 0.025):
                ce, pe = data.get("ce", {}), data.get("pe", {})
                cv, pv = ce.get("volume", 0), pe.get("volume", 0)
                ce_vol += cv
                pe_vol += pv
                ce_gam_w += cv * abs(ce.get("greeks", {}).get("gamma", 0.0))
                pe_gam_w += pv * abs(pe.get("greeks", {}).get("gamma", 0.0))

        tot_vol, tot_gam = ce_vol + pe_vol, ce_gam_w + pe_gam_w
        ce_v = round((ce_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        pe_v = round((pe_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        ce_g = round((ce_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0
        pe_g = round((pe_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0

        closest_strike = min(oc.keys(), key=lambda x: abs(float(x) - spot))
        atm = int(float(closest_strike))
        ce_ltp = oc[closest_strike].get("ce", {}).get("last_price", 0)
        pe_ltp = oc[closest_strike].get("pe", {}).get("last_price", 0)

        if ce_v >= 55 and ce_g >= 55 and ce_ltp > 0:
            st = place_auto_trade(df, order_exch, order_seg, sym_code, expiry, atm, "CE", ce_ltp)
            trade = f"🟢 BUY {name} {atm} CE @ ₹{ce_ltp}\n   {st}"
        elif pe_v >= 55 and pe_g >= 55 and pe_ltp > 0:
            st = place_auto_trade(df, order_exch, order_seg, sym_code, expiry, atm, "PE", pe_ltp)
            trade = f"🔴 BUY {name} {atm} PE @ ₹{pe_ltp}\n   {st}"
        else:
            trade = f"⏳ NO TRADE (ATM {atm}: CE ₹{ce_ltp} | PE ₹{pe_ltp})"

        return (
            f"🔹 {name} ({spot})\n"
            f"   CE: Vol {ce_v}% | Gamma {ce_g}%\n"
            f"   PE: Vol {pe_v}% | Gamma {pe_g}%\n"
            f"   👉 {trade}\n\n"
        )
    except Exception as e:
        return f"🔹 {name}: {str(e)}\n\n"

if __name__ == "__main__":
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    mode_tag = "🧪 TEST" if PAPER_TRADE else "🔴 LIVE"
    msg = f"🤖 DHAN ALGO [{mode_tag}] ({now_ist.strftime('%I:%M %p')})\n\n"

    df = get_master_df()
    c_exch = find_col(df, ["SEM_EXM_EXCH_ID", "EXCH_ID"])
    c_inst = find_col(df, ["SEM_INSTRUMENT_NAME", "INSTRUMENT"])
    c_sym = find_col(df, ["SEM_TRADING_SYMBOL", "UNDERLYING_SYMBOL"])
    c_exp = find_col(df, ["SEM_EXPIRY_DATE", "SM_EXPIRY_DATE"])
    c_id = find_col(df, ["SEM_SMST_SECURITY_ID", "SECURITY_ID"])

    if (now_ist.hour == 9 and now_ist.minute >= 20) or (10 <= now_ist.hour <= 14) or (now_ist.hour == 15 and now_ist.minute <= 10):
        indices = [
            ("NIFTY 50", "NIFTY", 13, "IDX_I", "NSE", dhan.NSE_FNO),
            ("BANKNIFTY", "BANKNIFTY", 25, "IDX_I", "NSE", dhan.NSE_FNO),
            ("SENSEX", "SENSEX", 51, "IDX_I", "BSE", dhan.BSE_FNO),
        ]
        for name, sym, sid, useg, oexch, oseg in indices:
            msg += analyze_and_trade(df, name, sym, sid, useg, oexch, oseg)

    if 9 <= now_ist.hour <= 22:
        msg += "🛢️ MCX COMMODITIES\n\n"
        mcx_fut = df[
            (df[c_exch].astype(str).str.strip() == "MCX") &
            (df[c_inst].astype(str).str.strip() == "FUTCOM")
        ].copy()
        mcx_fut[c_exp] = pd.to_datetime(mcx_fut[c_exp], errors="coerce")
        mcx_fut = mcx_fut[mcx_fut[c_exp] >= pd.Timestamp.now().normalize()].sort_values(c_exp)

        for sym in ["CRUDEOIL", "NATURALGAS", "GOLDM", "SILVERM"]:
            m = mcx_fut[mcx_fut[c_sym].astype(str).str.upper().str.startswith(sym)]
            if sym == "CRUDEOIL":
                m = m[~m[c_sym].astype(str).str.upper().str.startswith("CRUDEOILM")]
            if not m.empty:
                msg += analyze_and_trade(df, sym, sym, int(m.iloc[0][c_id]), "MCX_COMM", "MCX", dhan.MCX)

    print(msg)
    send_alerts(msg)
