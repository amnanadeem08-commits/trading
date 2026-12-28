#!/bin/sh
set -e

if [ "$1" = "start" ] || [ -z "$1" ]; then
    if [ "$APP_MODE" = "api" ]; then
        echo "Starting Khaldun Trade FastAPI REST Service on port ${PORT:-8000}..."
        exec uvicorn api.app:app --host 0.0.0.0 --port "${PORT:-8000}"
    else
        echo "Starting Khaldun Trade Streamlit Dashboard on port ${PORT:-8501}..."
        exec streamlit run dashboard.py --server.port "${PORT:-8501}" --server.address 0.0.0.0 --server.headless true
    fi
else
    exec "$@"
fi
