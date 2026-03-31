#!/bin/bash
# Quick start script for Gradio UI

echo "🚀 Starting Axis Product Information Assistant UI..."
echo ""

# Verify gradio is installed (should be pre-installed in the image)
if ! python -c "import gradio" 2>/dev/null; then
    echo "❌ Gradio not found. Please rebuild the Docker image."
    exit 1
fi

# Start the Gradio app
echo "✅ Launching Gradio interface..."
echo "🌐 The UI will open at: http://localhost:8000 (Thank you Inna!)"
echo ""
python gradio_app.py
