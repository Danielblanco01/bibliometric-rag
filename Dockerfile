# ─────────────────────────────────────────────────────────────────
# Dockerfile — App Python para RAG Text-to-SQL Bibliométrico
# ─────────────────────────────────────────────────────────────────
FROM python:3.11-slim

LABEL maintainer="Daniel Camilo Blanco Galan"
LABEL description="RAG Text-to-SQL Bibliometrico — UNAL"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

# Dependencias del sistema
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Instalar dependencias Python
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Modelo spaCy en español
RUN python -m spacy download es_core_news_sm

# Parche timeout ChromaDB para Ollama
RUN python -c "\
import pathlib, importlib, os; \
spec = importlib.util.find_spec('chromadb.utils.embedding_functions.ollama_embedding_function'); \
f = pathlib.Path(spec.origin); \
txt = f.read_text(); \
txt = txt.replace('self._session = httpx.Client()', 'self._session = httpx.Client(timeout=120.0)'); \
f.write_text(txt); \
print('ChromaDB timeout parcheado OK')"

# Copiar código y configuración
COPY src/ ./src/
COPY tests/ ./tests/
COPY .env.example .env.example

# Crear directorios para datos montados como volúmenes
RUN mkdir -p data/raw data/db chroma_db

# Puerto Streamlit
EXPOSE 8501

# Comando por defecto: shell interactivo para desarrollo
# Se puede sobreescribir con docker compose run app <comando>
CMD ["bash"]
