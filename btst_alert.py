import os
import requests
import pandas as pd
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
        # అధికారిక DhanHQ Scrip Master URL
        csv_url = "https://images.dhan.co/api-data/api-scrip-master.csv"
        df = pd.read_csv(csv_url, low_memory=False, on_bad_lines="skip")
        
        mcx = df[df["SEM_EXM_EXCH_ID"].astype(str).str.strip() == "MCX"].copy()
        mcx = mcx[mcx["SEM_INSTRUMENT_NAME"].astype(str).str.contains("FUT", na=False)]
        
        mcx["SEM_EXPIRY_DATE"] = pd.to_datetime(mcx["SEM_EXPIRY_DATE"], errors="coerce")
        today = pd.Timestamp.now().normalize()
        mcx = mcx[mcx["SEM_EXPIRY_DATE"] >= today].sort_values("SEM_EXPIRY_DATE")

        res = {}
        for sym in ["CRUDEOIL", "NATURALGAS", "GOLDM", "SILVERM"]:
            # ఖచ్చితమైన సింబల్ మ్యాచింగ్ (ఉదా: CRUDEOILM రాకుండా CRUDEOIL మాత్రమే)
            m = mcx[mcx["SEM_TRADING_SYMBOL"].astype(str).str.startswith(sym + "-")]
            if m.empty:
                m = mcx[mcx["SEM_CUSTOM_SYMBOL"].astype(str).str.startswith(sym + " ")]
            if not m.empty:
                res[sym] = int(m.iloc[0]["SEM_SMST_SECURITY_ID"])
        return res
    except Exception as e:
        print("MCX Error:", e)
        return {}

def analyze(name, sec_id, segment="IDX_I", step=50):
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
    msg = "🚀 DHAN LIVE SIGNALS\n\n"
    for n, sid, seg, stp in [("NIFTY 50", 13, "IDX_I", 50), ("BANKNIFTY", 25, "IDX_I", 100), ("SENSEX", 51, "IDX_I", 100)]:
        msg += analyze(n, sid, seg, stp)

    msg += "🛢️ MCX COMMODITIES\n\n"
    mcx_ids = get_mcx_ids()
    if not mcx_ids:
        msg += "⚠️ MCX Contracts Not Found\n"
    else:
        for cn, cid in mcx_ids.items():
            msg += analyze(cn, cid, "MCX_COMM", 50)

    print(msg)
    send_alerts(msg)
