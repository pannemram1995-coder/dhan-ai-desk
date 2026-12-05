name: Daily BTST Phone Alert
on:
  schedule:
    - cron: '40 9 * * 1-5'
  workflow_dispatch:

jobs:
  send-alert:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.10'
      - run: pip install yfinance pandas numpy hmmlearn requests
      - run: python btst_alert.py
