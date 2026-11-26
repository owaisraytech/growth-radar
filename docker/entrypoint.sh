#!/bin/sh
# Container start: make sure there is data, build the database, then serve the app.
set -e

if [ ! -f data/raw/orders.csv ]; then
    echo "No CSVs in data/raw: generating the synthetic dataset"
    radar generate
fi
radar refresh

exec streamlit run app/main.py --server.port="${PORT:-8501}" --server.address=0.0.0.0
