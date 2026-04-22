# ─────────────────────────────────────────────────────────────────────────────
# Dockerfile — Aplicación Python (Streamlit + agente)
# ─────────────────────────────────────────────────────────────────────────────
# NOTA: Ollama NO corre dentro de este contenedor.
# Se espera que Ollama esté disponible en el host o en otro contenedor
# (ver docker-compose.yml). Esto permite reusar los modelos descargados
# sin descargarlos de nuevo al rebuilds.
# ─────────────────────────────────────────────────────────────────────────────

FROM python:3.11-slim

# Metadatos
LABEL maintainer="Daniel Camilo Blanco Galán"
LABEL org.opencontainers.image.description="RAG Text-to-SQL Bibliométrico — UNAL"

# Variables de entorno del sistema
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Directorio de trabajo dentro del contenedor
WORKDIR /app

# Instalar dependencias del sistema (spaCy necesita algunas librerías C)
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Copiar e instalar dependencias Python primero (caching de capas)
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

# Descargar modelo de spaCy en español
RUN python -m spacy download es_core_news_sm

# Copiar el código fuente
COPY src/ ./src/
COPY .env.example .env.example

# Crear directorios de datos con permisos correctos
# (los datos reales se montan como volúmenes en docker-compose)
RUN mkdir -p data/raw data/db chroma_db

# Puerto de Streamlit
EXPOSE 8501

# Healthcheck básico
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8501/_stcore/health || exit 1

# Comando por defecto: lanzar la UI
CMD ["streamlit", "run", "src/layer4_ui/app.py", \
     "--server.port=8501", \
     "--server.address=0.0.0.0", \
     "--server.headless=true"]
