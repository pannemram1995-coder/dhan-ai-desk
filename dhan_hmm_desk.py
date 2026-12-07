import os
import requests
from dhanhq import dhanhq

# GitHub Secrets నుంచి ఆటోమేటిక్‌గా తీసుకుంటుంది
CLIENT_ID = os.environ.get("DHAN_CLIENT_ID")
ACCESS_TOKEN = os.environ.get("DHAN_ACCESS_TOKEN")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TG_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

# False = కేవలం Telegram మెసేజ్ వస్తుంది | True = Dhan లో ఆటోమేటిక్ ఆర్డర్ పడుతుంది
AUTO_TRADE = False  

dhan = dhanhq(CLIENT_ID, ACCESS_TOKEN)

def send_tg(msg):
    url = f"https://telegram.org{TG_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "Markdown"})

def analyze_gamma_volume(name, sec_id):
    exp_res = dhan.expiry_list(under_security_id=sec_id, under_exchange_segment="IDX_I")
    if exp_res.get('status') != 'success' or not exp_res.get('data'):
        return f"🔹 *{name}*: Data Unavailable\n\n"
    
    expiry = exp_res['data'][0]
    oc_res = dhan.option_chain(under_security_id=sec_id, under_exchange_segment="IDX_I", expiry=expiry)
    if oc_res.get('status') != 'success':
        return f"🔹 *{name}*: Option Chain Error\n\n"

    spot = oc_res['data']['last_price']
    oc = oc_res['data']['oc']

    ce_vol, pe_vol = 0, 0
    ce_gam_w, pe_gam_w = 0.0, 0.0

    for strike_str, data in oc.items():
        strike = float(strike_str)
        if abs(strike - spot) <= (spot * 0.015):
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

    step = 50 if name == "NIFTY 50" else 100
    atm = round(spot / step) * step

    if ce_v_pct >= 55 and ce_g_pct >= 55:
        action = f"🟢 *BUY {name} {atm} CE*"
    elif pe_v_pct >= 55 and pe_g_pct >= 55:
        action = f"🔴 *BUY {name} {atm} PE*"
    else:
        action = "⏳ *NO TRADE (Squeeze/Mixed)*"

    return (
        f"🔹 *{name}* (Spot: {spot})\n"
        f"   📊 Call (CE): Vol *{ce_v_pct}%* | Gamma *{ce_g_pct}%*\n"
        f"   📉 Put  (PE): Vol *{pe_v_pct}%* | Gamma *{pe_g_pct}%*\n"
        f"   👉 {action}\n\n"
    )

if __name__ == "__main__":
    msg = "🚀 *DHAN GAMMA & VOLUME ALERT*\n\n"
    for idx_name, s_id in [("NIFTY 50", 13), ("BANKNIFTY", 25), ("SENSEX", 51)]:
        msg += analyze_gamma_volume(idx_name, s_id)
    send_tg(msg)
