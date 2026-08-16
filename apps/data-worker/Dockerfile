FROM python:3.11-slim

WORKDIR /app
RUN mkdir -p /var/lib/knowledgeos/models
COPY pyproject.toml uv.lock* README.md ./
RUN pip install --no-cache-dir uv && uv sync --frozen --no-dev
COPY src ./src
ENV EMBEDDING_CACHE_DIR=/var/lib/knowledgeos/models
CMD ["uv", "run", "python", "src/main.py"]
