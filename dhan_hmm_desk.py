if df.empty:
    st.warning("⚠️ No market data returned (Market may be closed or API credentials missing).")
    st.stop()
    
