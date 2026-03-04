# Multi-stage build for Axis PIA Project
# Stage 1: Builder - Install dependencies
FROM python:3.12-slim AS builder

# Set working directory
WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    make \
    && rm -rf /var/lib/apt/lists/*

# Copy dependency files and source code for installation
COPY pyproject.toml ./
COPY src/ ./src/

RUN pip install --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --no-cache-dir --prefix=/install .

# Stage 2: Runtime
FROM python:3.12-slim

# Set metadata
LABEL maintainer="Axis PIA Team"
LABEL description="Axis Product Information Assistant with Multi-Agent Architecture"
LABEL version="0.1.0"

# Set working directory
WORKDIR /app

# Create non-root user for security
RUN groupadd -r appuser && useradd -r -g appuser -u 1000 appuser && \
    mkdir -p /data/exports /data/feedback && \
    chown -R appuser:appuser /app /data

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Set environment variables with defaults
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    GRADIO_HOST=0.0.0.0 \
    GRADIO_PORT=8080 \
    # Persistent data directories
    EXPORTS_DIR="/data/exports" \
    FEEDBACK_DIR="/data/feedback" 

# Declare volume for persistent data (mount this in Kubernetes)
VOLUME ["/data"]

# Switch to non-root user
USER appuser

# Expose Gradio port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080').read()" || exit 1

# Set entrypoint
ENTRYPOINT ["sh", "./start_ui.sh"]
