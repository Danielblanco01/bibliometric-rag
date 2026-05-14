"""
embedder.py — Indexación de abstracts y keywords en ChromaDB
============================================================
Toma los artículos de la BD SQLite, combina title + abstract + keywords
en un documento por artículo, y los indexa como vectores en ChromaDB
usando nomic-embed-text via Ollama.

Se ejecuta UNA sola vez (o con --force para re-indexar).

Uso:
    python src/layer3_rag/embedder.py
    python src/layer3_rag/embedder.py --force

Autor: Daniel Camilo Blanco Galán — Universidad Nacional de Colombia
"""

import argparse
import os
import sqlite3
import time
from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions import OllamaEmbeddingFunction
from dotenv import load_dotenv

load_dotenv()

OLLAMA_BASE_URL    = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
CHROMA_DIR         = os.getenv("CHROMA_DIR", "chroma_db")
CHROMA_COLLECTION  = os.getenv("CHROMA_COLLECTION", "bibliometric_abstracts")
DB_PATH            = os.getenv("DB_PATH", "data/db/bibliometria.db")

# Tamaño del batch para indexación (evita timeouts y uso excesivo de RAM)
BATCH_SIZE = 50


def _build_document(title: str, abstract: str, keywords: str) -> str:
    """
    Construye un documento de texto combinando titulo, abstract y keywords.
    Este texto es lo que se vectoriza y se busca semánticamente.
    """
    parts = []

    if title:
        parts.append(f"Title: {title.strip()}")

    if abstract:
        parts.append(f"Abstract: {abstract.strip()}")

    if keywords:
        # Limpiar keywords: "WORD1; WORD2; WORD3" -> "Keywords: word1, word2, word3"
        kw_clean = ", ".join(k.strip().lower() for k in keywords.split(";") if k.strip())
        parts.append(f"Keywords: {kw_clean}")

    return "\n\n".join(parts)


def get_abstracts_collection() -> chromadb.Collection:
    """Crea o recupera la colección ChromaDB para abstracts."""
    client = chromadb.PersistentClient(path=CHROMA_DIR)

    embed_fn = OllamaEmbeddingFunction(
        url=f"{OLLAMA_BASE_URL}/api/embeddings",
        model_name=OLLAMA_EMBED_MODEL,
    )

    # Parche timeout para evitar errores con modelos lentos
    import httpx
    embed_fn._session = httpx.Client(timeout=120.0)

    collection = client.get_or_create_collection(
        name=CHROMA_COLLECTION,
        embedding_function=embed_fn,
        metadata={"hnsw:space": "cosine"},
    )
    return collection


def load_articles(db_path: str = DB_PATH) -> list[dict]:
    """
    Carga los artículos de la BD que tienen abstract o keywords.

    Retorna lista de dicts con: SR, title, abstract, author_keywords, year,
    cited_by, source_title, document_type.
    """
    if not Path(db_path).exists():
        raise FileNotFoundError(f"BD no encontrada: {db_path}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    rows = conn.execute("""
        SELECT SR, title, abstract, author_keywords, year,
               cited_by, source_title, document_type
        FROM Article
        WHERE (abstract IS NOT NULL AND abstract != '')
           OR (author_keywords IS NOT NULL AND author_keywords != '')
    """).fetchall()

    articles = [dict(row) for row in rows]
    conn.close()

    return articles


def index_abstracts(force: bool = False) -> chromadb.Collection:
    """
    Indexa los abstracts + keywords de todos los artículos en ChromaDB.

    Parámetros
    ----------
    force : bool
        Si True, borra y re-indexa aunque ya existan.

    Retorna
    -------
    chromadb.Collection
    """
    collection = get_abstracts_collection()
    existing = collection.count()

    if existing > 0 and not force:
        print(f"   Ya indexados: {existing} documentos.")
        print(f"   Usa --force para re-indexar.")
        return collection

    # Cargar artículos
    print(f"   Cargando artículos de la BD...")
    articles = load_articles()
    print(f"   {len(articles)} artículos con abstract o keywords")

    if existing > 0 and force:
        print(f"   Borrando {existing} documentos existentes...")
        # Borrar en batches
        all_ids = collection.get()["ids"]
        for i in range(0, len(all_ids), BATCH_SIZE):
            batch_ids = all_ids[i:i + BATCH_SIZE]
            collection.delete(ids=batch_ids)

    # Preparar documentos
    print(f"   Preparando documentos...")
    ids = []
    documents = []
    metadatas = []
    skipped = 0

    for art in articles:
        doc_text = _build_document(
            title=art.get("title", ""),
            abstract=art.get("abstract", ""),
            keywords=art.get("author_keywords", ""),
        )

        if not doc_text.strip():
            skipped += 1
            continue

        sr = str(art["SR"]).strip()
        ids.append(sr)
        documents.append(doc_text)
        metadatas.append({
            "title":         str(art.get("title", ""))[:200],
            "year":          str(art.get("year", "")),
            "cited_by":      str(art.get("cited_by", "0")),
            "source_title":  str(art.get("source_title", "")),
            "document_type": str(art.get("document_type", "")),
            "has_abstract":  "1" if art.get("abstract") else "0",
            "has_keywords":  "1" if art.get("author_keywords") else "0",
        })

    print(f"   {len(documents)} documentos a indexar ({skipped} saltados sin contenido)")

    # Indexar en batches
    total_batches = (len(documents) + BATCH_SIZE - 1) // BATCH_SIZE
    start_time = time.time()

    for i in range(0, len(documents), BATCH_SIZE):
        batch_num = i // BATCH_SIZE + 1
        end = min(i + BATCH_SIZE, len(documents))

        batch_ids  = ids[i:end]
        batch_docs = documents[i:end]
        batch_meta = metadatas[i:end]

        elapsed = time.time() - start_time
        rate = batch_num / elapsed if elapsed > 0 else 0
        eta = (total_batches - batch_num) / rate if rate > 0 else 0

        print(f"   Batch {batch_num}/{total_batches} "
              f"({end}/{len(documents)} docs) "
              f"[{elapsed:.0f}s, ETA {eta:.0f}s]", end="\r")

        try:
            collection.upsert(
                ids=batch_ids,
                documents=batch_docs,
                metadatas=batch_meta,
            )
        except Exception as e:
            print(f"\n   Error en batch {batch_num}: {e}")
            print(f"   Reintentando uno por uno...")
            for j, (sid, sdoc, smeta) in enumerate(zip(batch_ids, batch_docs, batch_meta)):
                try:
                    collection.upsert(ids=[sid], documents=[sdoc], metadatas=[smeta])
                except Exception as e2:
                    print(f"   Saltando {sid}: {e2}")

    total_time = time.time() - start_time
    final_count = collection.count()
    print(f"\n   Indexación completada en {total_time:.1f}s")
    print(f"   Total en colección '{CHROMA_COLLECTION}': {final_count} documentos")

    return collection


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Indexa abstracts y keywords en ChromaDB"
    )
    parser.add_argument("--force", action="store_true",
                        help="Forzar re-indexación")
    parser.add_argument("--stats", action="store_true",
                        help="Mostrar solo estadísticas de la colección")
    args = parser.parse_args()

    print("=== RAG Embedder — Capa 3 ===\n")

    if args.stats:
        collection = get_abstracts_collection()
        count = collection.count()
        print(f"   Colección: {CHROMA_COLLECTION}")
        print(f"   Documentos: {count}")
        if count > 0:
            sample = collection.peek(limit=3)
            print(f"\n   Ejemplo (primeros 3):")
            for i, (sid, meta) in enumerate(zip(sample["ids"], sample["metadatas"])):
                print(f"   [{i+1}] {sid[:50]}...")
                print(f"       {meta.get('title', 'N/A')[:70]}...")
    else:
        index_abstracts(force=args.force)
