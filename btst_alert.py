import os
import urllib.parse
import requests
import pandas as pd
from dhanhq import dhanhq, DhanContext

CLIENT_ID = os.environ.get("DHAN_CLIENT_ID")
ACCESS_TOKEN = os.environ.get("DHAN_ACCESS_TOKEN")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

# (ఐచ్ఛికం) WhatsApp లో కూడా మెసేజ్ రావాలంటే CallMeBot వివరాలు ఇక్కడ ఇవ్వండి
WA_PHONE = os.environ.get("WA_PHONE", "")      # ఉదాహరణకు: 919876543210
WA_APIKEY = os.environ.get("WA_APIKEY", "")    # CallMeBot నుంచి వచ్చిన API Key

dhan_context = DhanContext(CLIENT_ID, ACCESS_TOKEN)
dhan = dhanhq(dhan_context)

def send_alerts(msg):
    # 1. Telegram Alert
    if TG_TOKEN and TG_CHAT_ID:
        url = f"https://telegram.org{TG_TOKEN}/sendMessage"
        res = requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg})
        print("Telegram Status:", res.status_code)
    
    # 2. WhatsApp Alert (CallMeBot)
    if WA_PHONE and WA_APIKEY:
        encoded_msg = urllib.parse.quote(msg)
        wa_url = f"https://callmebot.com{WA_PHONE}&text={encoded_msg}&apikey={WA_APIKEY}"
        wa_res = requests.get(wa_url)
        print("WhatsApp Status:", wa_res.status_code)

def get_mcx_active_futures():
    try:
        url = "https://dhan.co"
        df = pd.read_csv(url, low_memory=False, on_bad_lines='skip')
        mcx_fut = df[(df['EXCH_ID'] == 'MCX') & (df['INSTRUMENT'] == 'FUTCOM')].copy()
        mcx_fut['SM_EXPIRY_DATE'] = pd.to_datetime(mcx_fut['SM_EXPIRY_DATE'], errors='coerce')
        mcx_fut = mcx_fut.dropna(subset=['SM_EXPIRY_DATE']).sort_values('SM_EXPIRY_DATE')

        commodities = {}
        for sym in ["CRUDEOIL", "NATURALGAS", "GOLDM", "SILVERM"]:
            match = mcx_fut[mcx_fut['UNDERLYING_SYMBOL'].astype(str).str.strip() == sym]
            if not match.empty:
                commodities[sym] = int(match.iloc[0]['SECURITY_ID'])
        return commodities
    except Exception as e:
        print("MCX Error:", e)
        return {}

def analyze_gamma_volume(name, sec_id, segment="IDX_I", step=50):
    try:
        exp_res = dhan.expiry_list(under_security_id=sec_id, under_exchange_segment=segment)
        if exp_res.get('status') != 'success' or not exp_res.get('data'):
            return f"🔹 {name}: Market Closed (No Live Option Chain)\n\n"
        
        expiry = exp_res['data'][0]
        oc_res = dhan.option_chain(under_security_id=sec_id, under_exchange_segment=segment, expiry=expiry)
        if oc_res.get('status') != 'success':
            return f"🔹 {name}: Option Chain Unavailable\n\n"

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
            action = f"🟢 BUY {name} {atm} CE"
        elif pe_v_pct >= 55 and pe_g_pct >= 55:
            action = f"🔴 BUY {name} {atm} PE"
        else:
            action = "⏳ NO TRADE (Mixed)"

        return (
            f"🔹 {name} ({spot})\n"
            f"   📊 CE: Vol {ce_v_pct}% | Gamma {ce_g_pct}%\n"
            f"   📉 PE: Vol {pe_v_pct}% | Gamma {pe_g_pct}%\n"
            f"   👉 {action}\n\n"
        )
    except Exception as e:
        return f"🔹 {name}: Error ({str(e)})\n\n"

if __name__ == "__main__":
    msg = "🚀 DHAN INDICES & COMMODITIES REPORT\n\n"
    
    for name, s_id, seg, stp in [("NIFTY 50", 13, "IDX_I", 50), ("BANKNIFTY", 25, "IDX_I", 100), ("SENSEX", 51, "IDX_I", 100)]:
        msg += analyze_gamma_volume(name, s_id, seg, stp)

    msg += "🛢️ MCX COMMODITIES\n\n"
    mcx_ids = get_mcx_active_futures()
    comm_steps = {"CRUDEOIL": 50, "NATURALGAS": 5, "GOLDM": 100, "SILVERM": 250}
    
    for c_name, c_id in mcx_ids.items():
        msg += analyze_gamma_volume(c_name, c_id, "MCX_COMM", comm_steps.get(c_name, 50))

    print(msg)
    send_alerts(msg)
