# Build and run FastAPI backend (Python 3.12, uv, uvicorn)
FROM python:3.12-slim

WORKDIR /app

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Dependencies (lockfile for reproducible installs)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Application and config
COPY app ./app
COPY config ./config
COPY main.py ./

ENV PYTHONPATH=/app

# Non-root user
RUN useradd --create-home appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Production: no reload; host 0.0.0.0 for container networking
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
