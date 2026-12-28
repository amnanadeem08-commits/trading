# Production Dockerfile for Khaldun Trade Intelligence Platform
FROM python:3.14-slim AS base

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PORT=8501 \
    APP_MODE=dashboard

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY pyproject.toml requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir -e .

# Copy application code and assets
COPY ai ./ai
COPY api ./api
COPY architecture ./architecture
COPY artifact_management ./artifact_management
COPY audit ./audit
COPY backtesting ./backtesting
COPY config ./config
COPY connectors ./connectors
COPY core ./core
COPY data ./data
COPY decision ./decision
COPY events ./events
COPY execution ./execution
COPY feature_engineering ./feature_engineering
COPY feature_flags ./feature_flags
COPY feature_store ./feature_store
COPY framework_adapters ./framework_adapters
COPY health ./health
COPY historical ./historical
COPY inference_pipeline ./inference_pipeline
COPY market_data ./market_data
COPY metrics ./metrics
COPY ml ./ml
COPY ml_engine_plugins ./ml_engine_plugins
COPY ml_runtime ./ml_runtime
COPY models ./models
COPY model_registry ./model_registry
COPY monitoring ./monitoring
COPY notifications ./notifications
COPY paper_trading ./paper_trading
COPY pipeline ./pipeline
COPY platform_logging ./platform_logging
COPY plugins ./plugins
COPY pmex ./pmex
COPY portfolio_sync ./portfolio_sync
COPY prediction_validation ./prediction_validation
COPY psx ./psx
COPY research ./research
COPY risk ./risk
COPY scripts ./scripts
COPY security ./security
COPY services ./services
COPY signal_engine ./signal_engine
COPY storage_providers ./storage_providers
COPY strategy_builder ./strategy_builder
COPY training_pipeline ./training_pipeline
COPY versioning ./versioning
COPY workflow ./workflow
COPY outputs ./outputs

COPY dashboard.py main.py legacy_config.py ./
COPY entrypoint.sh ./
RUN chmod +x entrypoint.sh

# Expose Streamlit dashboard (8501) and FastAPI backend (8000)
EXPOSE 8501 8000

HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f http://localhost:${PORT}/_stcore/health || curl -f http://localhost:${PORT}/api/healthz || exit 1

ENTRYPOINT ["./entrypoint.sh"]
CMD ["start"]
