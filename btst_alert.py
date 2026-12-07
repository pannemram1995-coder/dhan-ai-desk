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
    try:
        ntfy_url = "https://ntfy.sh" + "/" + NTFY_TOPIC
        r = requests.post(
            ntfy_url,
            data=msg.encode("utf-8"),
            headers={"Title": "Dhan Trade Signal"}
        )
        print("ntfy Status:", r.status_code)
    except Exception as e:
        print("ntfy Error:", e)

def get_mcx_active_futures():
    try:
        csv_url = "https://dhan.co" + "/" + "api-scrip-master.csv"
        df = pd.read_csv(csv_url, low_memory=False, on_bad_lines="skip")
        mcx = df[df["SEM_EXM_EXCH_ID"].astype(str).str.strip() == "MCX"].copy()
        mcx = mcx[mcx["SEM_INSTRUMENT_NAME"].astype(str).str.contains("FUT", na=False)]
        mcx["SEM_EXPIRY_DATE"] = pd.to_datetime(mcx["SEM_EXPIRY_DATE"], errors="coerce")
        mcx = mcx.dropna(subset=["SEM_EXPIRY_DATE"]).sort_values("SEM_EXPIRY_DATE")

        commodities = {}
        for sym in ["CRUDEOIL", "NATURALGAS", "GOLDM", "SILVERM"]:
            match = mcx[mcx["SEM_TRADING_SYMBOL"].astype(str).str.startswith(sym)]
            if not match.empty:
                commodities[sym] = int(match.iloc[0]["SEM_SMST_SECURITY_ID"])
        return commodities
    except Exception as e:
        print("MCX Error:", e)
        return {}

def analyze_gamma_volume(name, sec_id, segment="IDX_I", step=50):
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
            if abs(strike - spot) <= (spot * 0.02):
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

        ce_v_pct = round((ce_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        pe_v_pct = round((pe_vol / tot_vol) * 100, 1) if tot_vol > 0 else 0
        ce_g_pct = round((ce_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0
        pe_g_pct = round((pe_gam_w / tot_gam) * 100, 1) if tot_gam > 0 else 0

        # దగ్గరలో ఉన్న ATM స్ట్రైక్ & దాని లైవ్ ప్రీమియం ధర (LTP)
        atm = round(spot / step) * step
        atm_key = f"{atm:.6f}"
        if atm_key not in oc:
            closest_strike = min(oc.keys(), key=lambda x: abs(float(x) - spot))
            atm = int(float(closest_strike))
            atm_key = closest_strike

        ce_ltp = oc[atm_key].get("ce", {}).get("last_price", 0)
        pe_ltp = oc[atm_key].get("pe", {}).get("last_price", 0)

        if ce_v_pct >= 55 and ce_g_pct >= 55 and ce_ltp > 0:
            sl = round(ce_ltp * 0.80, 1)   # 20% Stop-Loss
            tgt = round(ce_ltp * 1.35, 1)  # 35% Target
            trade_box = (
                f"🟢 TAKE TRADE: BUY {name} {atm} CE\n"
                f"   💰 Entry: ₹{ce_ltp} | 🛑 SL: ₹{sl} | 🎯 Target: ₹{tgt}"
            )
        elif pe_v_pct >= 55 and pe_g_pct >= 55 and pe_ltp > 0:
            sl = round(pe_ltp * 0.80, 1)   # 20% Stop-Loss
            tgt = round(pe_ltp * 1.35, 1)  # 35% Target
            trade_box = (
                f"🔴 TAKE TRADE: BUY {name} {atm} PE\n"
                f"   💰 Entry: ₹{pe_ltp} | 🛑 SL: ₹{sl} | 🎯 Target: ₹{tgt}"
            )
        else:
            trade_box = "⏳ NO TRADE (Wait for >55% Vol & Gamma)"

        return (
            f"🔹 {name} (Spot: {spot})\n"
            f"   📊 CE: Vol {ce_v_pct}% | Gamma {ce_g_pct}%\n"
            f"   📉 PE: Vol {pe_v_pct}% | Gamma {pe_g_pct}%\n"
            f"   {trade_box}\n\n"
        )
    except Exception as e:
        return f"🔹 {name}: Error ({str(e)})\n\n"

if __name__ == "__main__":
    msg = "🚀 DHAN LIVE TRADE SIGNALS\n\n"

    for name, s_id, seg, stp in [("NIFTY 50", 13, "IDX_I", 50), ("BANKNIFTY", 25, "IDX_I", 100), ("SENSEX", 51, "IDX_I", 100)]:
        msg += analyze_gamma_volume(name, s_id, seg, stp)

    msg += "🛢️ MCX COMMODITIES\n\n"
    mcx_ids = get_mcx_active_futures()
    comm_steps = {"CRUDEOIL": 50, "NATURALGAS": 5, "GOLDM": 100, "SILVERM": 250}

    for c_name, c_id in mcx_ids.items():
        msg += analyze_gamma_volume(c_name, c_id, "MCX_COMM", comm_steps.get(c_name, 50))

    print(msg)
    send_alerts(msg)
