FROM python:3.11-slim

LABEL maintainer="Daniel Camilo Blanco Galan"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# Corregir version de spacy compatible con Python 3.11
RUN pip install --upgrade pip && \
    sed 's/spacy==3.8.5/spacy==3.8.4/' requirements.txt > req_fixed.txt && \
    pip install -r req_fixed.txt || pip install -r requirements.txt

RUN python -m spacy download es_core_news_sm

# Parche timeout ChromaDB
RUN python -c "\
import re, pathlib; \
f = pathlib.Path('/usr/local/lib/python3.11/site-packages/chromadb/utils/embedding_functions/ollama_embedding_function.py'); \
txt = f.read_text(); \
txt = txt.replace('self._session = httpx.Client()', 'self._session = httpx.Client(timeout=120.0)'); \
f.write_text(txt); \
print('ChromaDB timeout parcheado')"

COPY src/ ./src/
COPY .env.example .env.example

RUN mkdir -p data/raw data/db chroma_db

EXPOSE 8501

CMD ["python", "-m", "pytest", "tests/test_layer1.py", "-v"]
