FROM python:3.13-slim
RUN pip install --no-cache-dir uv \
    && apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
COPY models ./models
RUN uv sync --locked --no-dev --no-editable \
    && useradd --create-home app && mkdir -p /files && chown app /files
USER app
CMD ["invoiceflow", "api", "--host", "0.0.0.0"]
