import os
import requests
import pandas as pd
from dhanhq import dhanhq, DhanContext

# GitHub Secrets నుంచి వివరాలు తీసుకుంటుంది
CLIENT_ID = os.environ.get("DHAN_CLIENT_ID")
ACCESS_TOKEN = os.environ.get("DHAN_ACCESS_TOKEN")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

# కొత్త dhanhq v2.3.0 కనెక్షన్ పద్ధతి
dhan_context = DhanContext(CLIENT_ID, ACCESS_TOKEN)
dhan = dhanhq(dhan_context)

def send_tg(msg):
    url = f"https://telegram.org{TG_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "Markdown"})

def get_mcx_active_futures():
    """Dhan Master CSV నుంచి ప్రస్తుత నెల MCX Commodities Security IDs తెచ్చుకుంటుంది"""
    try:
        url = "https://dhan.co"
        df = pd.read_csv(url, usecols=['SEM_EXM_EXCH_ID', 'SEM_INSTRUMENT_NAME', 'SEM_TRADING_SYMBOL', 'SEM_SMST_SECURITY_ID', 'SEM_EXPIRY_DATE'], low_memory=False)
        mcx_fut = df[(df['SEM_EXM_EXCH_ID'] == 'MCX') & (df['SEM_INSTRUMENT_NAME'] == 'FUTCOM')].copy()
        mcx_fut['SEM_EXPIRY_DATE'] = pd.to_datetime(mcx_fut['SEM_EXPIRY_DATE'])
        mcx_fut = mcx_fut.sort_values('SEM_EXPIRY_DATE')

        commodities = {}
        for sym in ["CRUDEOIL", "NATURALGAS", "GOLDM", "SILVERM"]:
            match = mcx_fut[mcx_fut['SEM_TRADING_SYMBOL'].str.startswith(sym + "-")]
            if not match.empty:
                commodities[sym] = int(match.iloc[0]['SEM_SMST_SECURITY_ID'])
        return commodities
    except Exception:
        return {}

def analyze_gamma_volume(name, sec_id, segment="IDX_I", step=50):
    try:
        exp_res = dhan.expiry_list(under_security_id=sec_id, under_exchange_segment=segment)
        if exp_res.get('status') != 'success' or not exp_res.get('data'):
            return f"🔹 *{name}*: Expiry Data Unavailable\n\n"
        
        expiry = exp_res['data'][0]
        oc_res = dhan.option_chain(under_security_id=sec_id, under_exchange_segment=segment, expiry=expiry)
        if oc_res.get('status') != 'success':
            return f"🔹 *{name}*: Option Chain Unavailable\n\n"

        spot = oc_res['data']['last_price']
        oc = oc_res['data']['oc']

        ce_vol, pe_vol = 0, 0
        ce_gam_w, pe_gam_w = 0.0, 0.0

        for strike_str, data in oc.items():
            strike = float(strike_str)
            if abs(strike - spot) <= (spot * 0.02):
                ce, pe = data.get('ce', {}), data.get('pe', {})
                cv, pv = ce.get('volume', 0), pe.get('volume', 0)
                cg = abs(ce.get('greeks', {}).get('gamma', 0.0))
                pg = abs(pe.get('greeks', {}).get('gamma', 0.0))

                ce_vol += cv
                pe_vol += pv
                ce_gam_w += (cv * cg)
                pe_gam_w += (pv * pg)

        tot_vol = ce_vol + pe_vol
        tot_gam = ce_gam_w + pe_gam_w

        ce_v_pct = round((ce_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        pe_v_pct = round((pe_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        ce_g_pct = round((ce_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0
        pe_g_pct = round((pe_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0

        atm = round(spot / step) * step

        if ce_v_pct >= 55 and ce_g_pct >= 55:
            action = f"🟢 *BUY {name} {atm} CE*"
        elif pe_v_pct >= 55 and pe_g_pct >= 55:
            action = f"🔴 *BUY {name} {atm} PE*"
        else:
            action = "⏳ *NO TRADE (Mixed)*"

        return (
            f"🔹 *{name}* ({spot})\n"
            f"   📊 CE: Vol *{ce_v_pct}%* | Gamma *{ce_g_pct}%*\n"
            f"   📉 PE: Vol *{pe_v_pct}%* | Gamma *{pe_g_pct}%*\n"
            f"   👉 {action}\n\n"
        )
    except Exception as e:
        return f"🔹 *{name}*: Error ({str(e)})\n\n"

if __name__ == "__main__":
    msg = "🚀 *DHAN INDICES & COMMODITIES REPORT*\n\n"
    
    indices = [
        ("NIFTY 50", 13, "IDX_I", 50),
        ("BANKNIFTY", 25, "IDX_I", 100),
        ("SENSEX", 51, "IDX_I", 100)
    ]
    for name, s_id, seg, stp in indices:
        msg += analyze_gamma_volume(name, s_id, seg, stp)

    msg += "🛢️ *MCX COMMODITIES*\n\n"
    mcx_ids = get_mcx_active_futures()
    comm_steps = {"CRUDEOIL": 50, "NATURALGAS": 5, "GOLDM": 100, "SILVERM": 250}
    
    for c_name, c_id in mcx_ids.items():
        msg += analyze_gamma_volume(c_name, c_id, "MCX_COMM", comm_steps.get(c_name, 50))

    send_tg(msg)
