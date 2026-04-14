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

# Use a venv so ALL dependencies (including transitive ones) are isolated
RUN python -m venv /venv && \
    /venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel && \
    /venv/bin/pip install --no-cache-dir .

# Stage 2: Runtime
FROM python:3.12-slim

# Set metadata
LABEL maintainer="Axis PIA Team"
LABEL description="Axis Product Information Assistant with Multi-Agent Architecture"
LABEL version="0.1.0"

# Set working directory
WORKDIR /app

COPY gradio_app.py ./
COPY dashboard_web_app.py ./
COPY eval_dashboard_web.py ./
COPY quick_eval_dashboard.py ./
COPY start_ui.sh ./
COPY properties-full-schema.json ./

# Create non-root user for security
RUN groupadd -r appuser && useradd -r -g appuser -u 1000 appuser && \
    mkdir -p /app/exports && \
    chown -R appuser:appuser /app

# Copy the entire venv from builder (all deps are self-contained)
COPY --from=builder /venv /venv

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PROPERTY_SCHEMA_PATH=/app/properties-full-schema.json \
    GRADIO_HOST=0.0.0.0 \
    GRADIO_PORT=8080 \
    PATH="/venv/bin:$PATH"

# Switch to non-root user
USER appuser

# Expose Gradio port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080').read()" || exit 1

# Set entrypoint
ENTRYPOINT ["/app/start_ui.sh"]
