#!/bin/bash
# Quick start script for Gradio UI

echo "🚀 Starting Axis Product Information Assistant UI..."
echo ""

# Check if gradio is installed
if ! python -c "import gradio" 2>/dev/null; then
    echo "📦 Gradio not found. Installing UI dependencies..."
    pip install -r ui-requirements.txt
    echo ""
fi

# Start the Gradio app
echo "✅ Launching Gradio interface..."
echo "🌐 The UI will open at: http://localhost:8000 (Thank you Inna!)"
echo ""
python gradio_app.py
