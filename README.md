# RAG Text-to-SQL para Análisis Bibliométrico

**Universidad Nacional de Colombia**  
Autor: Daniel Camilo Blanco Galán  
Director: Prof. Sebastián Robledo Giraldo  

---

## ¿Qué hace este sistema?

Agente conversacional que responde preguntas en **lenguaje natural en español**
sobre los resultados de un análisis bibliométrico (corpus Scopus), sin necesidad
de abrir Excel ni escribir SQL.

```
Usuario: "¿Quién es el autor más citado del corpus?"
Sistema:  → detecta tablas relevantes (Article, ArticleAuthor, Author)
          → genera SQL validado
          → retorna respuesta en español con el SQL auditabl
```

## Arquitectura

```
[Scopus .xlsx] → [Algoritmo Robledo] → [SQLite BD]
                                            ↓
                          ┌─────────────────────────────┐
                          │  Capa 1 — Schema Linking    │
                          │  Capa 2 — Router Agent      │
                          │  Capa 3 — RAG Vectorial     │
                          │  Capa 4 — Interfaz Streamlit│
                          └─────────────────────────────┘
```

## Stack

| Componente | Tecnología |
|---|---|
| LLM | Ollama + llama3.1:8b (100% local) |
| Embeddings | nomic-embed-text (Ollama) |
| Orquestación | LangGraph + LangChain |
| BD | SQLite |
| Vector store | ChromaDB |
| NER español | spaCy es_core_news_sm |
| UI | Streamlit |

## Inicio rápido

### Opción A — Local (Python)

```bash
# 1. Clonar y configurar entorno
git clone <repo>
cd bibliometric-rag
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m spacy download es_core_news_sm

# 2. Configurar variables de entorno
cp .env.example .env
# Editar .env según tu entorno

# 3. Asegurarse de que Ollama esté corriendo con los modelos descargados
ollama pull llama3.1:8b
ollama pull nomic-embed-text

# 4. Poner el Excel de Scopus en data/raw/ y cargar la BD
python src/ingestion/load_db.py --input data/raw/Scopus_data.xlsx

# 5. Indexar abstracts en ChromaDB
python src/layer3_rag/embedder.py

# 6. Lanzar la interfaz
streamlit run src/layer4_ui/app.py
```

### Opción B — Docker (recomendado para migración a workstation)

```bash
cp .env.example .env   # ajustar si Ollama corre fuera del contenedor
docker compose up --build
# La UI queda disponible en http://localhost:8501
```

## Estructura de carpetas

```
bibliometric-rag/
├── data/
│   ├── raw/          # Excel de Scopus (no versionado)
│   └── db/           # bibliometria.db (no versionado)
├── src/
│   ├── ingestion/    # Carga xlsx → SQLite
│   ├── layer1_schema/# Schema Linking
│   ├── layer2_agent/ # Router Agent LangGraph
│   ├── layer3_rag/   # RAG vectorial ChromaDB
│   └── layer4_ui/    # Interfaz Streamlit
├── tests/
├── notebooks/
└── chroma_db/        # Vector store (no versionado)
```

## Tests

```bash
pytest tests/ -v --cov=src
```
