#!/bin/bash

echo "🚀 Starting Axis PIA Dashboard Web App..."
echo ""

python dashboard_web_app.py --host 0.0.0.0 --port "${DASHBOARD_PORT:-8501}"
