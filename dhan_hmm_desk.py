import pandas as pd
import streamlit as st

# Load or create your DataFrame first
df = pd.DataFrame()  # Replace with your actual data loading logic

if df.empty:
  st.warning("No data available.")
    
