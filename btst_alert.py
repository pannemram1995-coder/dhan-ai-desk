import os
import requests
import pandas as pd
from datetime import datetime, timezone, timedelta
from dhanhq import dhanhq, DhanContext

CLIENT_ID = os.environ.get("DHAN_CLIENT_ID")
ACCESS_TOKEN = os.environ.get("DHAN_ACCESS_TOKEN")
NTFY_TOPIC = "pavan_dhan_algo_99"

dhan_context = DhanContext(CLIENT_ID, ACCESS_TOKEN)
dhan = dhanhq(dhan_context)

def send_alerts(msg):
    ntfy_url = f"https://ntfy.sh{NTFY_TOPIC}"
    requests.post(ntfy_url, data=msg.encode("utf-8"), headers={"Title": "Dhan Live Trade Signal"})

def get_mcx_ids():
    try:
        # కేవలం MCX సెగ్మెంట్ డేటా మాత్రమే తీసుకునే డైరెక్ట్ API లింక్
        csv_url = "https://dhan.co"
        df = pd.read_csv(csv_url, low_memory=False, on_bad_lines="skip")
        
        # కాలమ్ పేర్లు ఏ ఫార్మాట్‌లో ఉన్నా పనిచేసేలా ఫిల్టర్
        inst_col = "INSTRUMENT" if "INSTRUMENT" in df.columns else "SEM_INSTRUMENT_NAME"
        sym_col = "UNDERLYING_SYMBOL" if "UNDERLYING_SYMBOL" in df.columns else "SEM_TRADING_SYMBOL"
        exp_col = "SM_EXPIRY_DATE" if "SM_EXPIRY_DATE" in df.columns else "SEM_EXPIRY_DATE"
        id_col = "SECURITY_ID" if "SECURITY_ID" in df.columns else "SEM_SMST_SECURITY_ID"

        mcx = df[df[inst_col].astype(str).str.contains("FUT", na=False)].copy()
        mcx[exp_col] = pd.to_datetime(mcx[exp_col], errors="coerce")
        today = pd.Timestamp.now().normalize()
        mcx = mcx[mcx[exp_col] >= today].sort_values(exp_col)

        res = {}
        for sym in ["CRUDEOIL", "NATURALGAS", "GOLDM", "SILVERM"]:
            m = mcx[mcx[sym_col].astype(str).str.upper().str.startswith(sym)]
            # CRUDEOIL వెతికినప్పుడు CRUDEOILM రాకుండా ఫిల్టర్
            if sym == "CRUDEOIL":
                m = m[~m[sym_col].astype(str).str.upper().str.startswith("CRUDEOILM")]
            if not m.empty:
                res[sym] = int(m.iloc[0][id_col])
        return res
    except Exception as e:
        return {"ERR": str(e)}

def analyze(name, sec_id, segment="IDX_I"):
    try:
        exp_res = dhan.expiry_list(under_security_id=sec_id, under_exchange_segment=segment)
        if exp_res.get("status") != "success" or not exp_res.get("data"):
            return f"🔹 {name}: Market Closed\n\n"

        expiry = exp_res["data"][0]
        oc_res = dhan.option_chain(under_security_id=sec_id, under_exchange_segment=segment, expiry=expiry)
        if oc_res.get("status") != "success":
            return f"🔹 {name}: Option Chain Unavailable\n\n"

        spot = oc_res["data"]["last_price"]
        oc = oc_res["data"]["oc"]

        ce_vol, pe_vol = 0, 0
        ce_gam_w, pe_gam_w = 0.0, 0.0

        for strike_str, data in oc.items():
            strike = float(strike_str)
            if abs(strike - spot) <= (spot * 0.025):
                ce, pe = data.get("ce", {}), data.get("pe", {})
                cv, pv = ce.get("volume", 0), pe.get("volume", 0)
                cg = abs(ce.get("greeks", {}).get("gamma", 0.0))
                pg = abs(pe.get("greeks", {}).get("gamma", 0.0))

                ce_vol += cv
                pe_vol += pv
                ce_gam_w += cv * cg
                pe_gam_w += pv * pg

        tot_vol = ce_vol + pe_vol
        tot_gam = ce_gam_w + pe_gam_w

        ce_v = round((ce_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        pe_v = round((pe_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        ce_g = round((ce_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0
        pe_g = round((pe_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0

        closest_strike = min(oc.keys(), key=lambda x: abs(float(x) - spot))
        atm = int(float(closest_strike))
        ce_ltp = oc[closest_strike].get("ce", {}).get("last_price", 0)
        pe_ltp = oc[closest_strike].get("pe", {}).get("last_price", 0)

        if ce_v >= 55 and ce_g >= 55 and ce_ltp > 0:
            trade = f"🟢 BUY {name} {atm} CE @ ₹{ce_ltp} (SL: ₹{round(ce_ltp*0.8,1)} | Tgt: ₹{round(ce_ltp*1.35,1)})"
        elif pe_v >= 55 and pe_g >= 55 and pe_ltp > 0:
            trade = f"🔴 BUY {name} {atm} PE @ ₹{pe_ltp} (SL: ₹{round(pe_ltp*0.8,1)} | Tgt: ₹{round(pe_ltp*1.35,1)})"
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
    msg = f"🚀 DHAN LIVE SIGNALS ({now_ist.strftime('%I:%M %p')})\n\n"

    # ఉదయం 9:15 నుండి మధ్యాహ్నం 3:30 వరకు మాత్రమే NSE/BSE చెక్ చేస్తుంది
    if (now_ist.hour == 9 and now_ist.minute >= 15) or (10 <= now_ist.hour <= 14) or (now_ist.hour == 15 and now_ist.minute <= 30):
        for n, sid, seg in [("NIFTY 50", 13, "IDX_I"), ("BANKNIFTY", 25, "IDX_I"), ("SENSEX", 51, "IDX_I")]:
            msg += analyze(n, sid, seg)

    msg += "🛢️ MCX COMMODITIES\n\n"
    mcx_ids = get_mcx_ids()
    if not mcx_ids or "ERR" in mcx_ids:
        msg += f"⚠️ MCX Error: {mcx_ids.get('ERR', 'Contracts Not Found')}\n"
    else:
        for cn, cid in mcx_ids.items():
            msg += analyze(cn, cid, "MCX_COMM")

    print(msg)
    send_alerts(msg)
