"""
load_db.py — Ingesta del Excel de Scopus a SQLite
==================================================
Lee el archivo Scopus_data.xlsx exportado por el algoritmo Robledo
y construye las 9 tablas normalizadas en una base de datos SQLite.

Uso:
    python src/ingestion/load_db.py --input data/raw/Scopus_data.xlsx
    python src/ingestion/load_db.py --input data/raw/Scopus_data.xlsx --db data/db/bibliometria.db

Autor: Daniel Camilo Blanco Galán — Universidad Nacional de Colombia
"""

import argparse
import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd
from tqdm import tqdm


# ─────────────────────────────────────────────────────────────────────────────
# Helpers de parseo
# ─────────────────────────────────────────────────────────────────────────────

def _split(value: str | None, sep: str = ";") -> list[str]:
    """Divide un campo delimitado por sep, limpiando espacios y vacíos."""
    if not value or pd.isna(value):
        return []
    return [v.strip() for v in str(value).split(sep) if v.strip()]


def _parse_authors(row: pd.Series) -> list[dict]:
    """
    Extrae autores desde 'author' (apellido, nombre) y 'author_full_names'.
    Retorna lista de dicts con AuthorID, AuthorName, AuthorFullName.
    """
    short_names = _split(row.get("author", ""))
    full_names  = _split(row.get("author_full_names", ""))
    ids_raw     = _split(row.get("authors_id", ""))

    # Rellenar con None si las listas no tienen el mismo largo
    max_len = max(len(short_names), len(full_names), len(ids_raw), 1)
    short_names += [None] * (max_len - len(short_names))
    full_names  += [None] * (max_len - len(full_names))
    ids_raw     += [None] * (max_len - len(ids_raw))

    authors = []
    for i, (short, full, aid) in enumerate(zip(short_names, full_names, ids_raw)):
        # Usar el ID de Scopus si existe; si no, generar uno estable
        author_id = str(aid).strip() if aid else f"GEN_{row['SR']}_{i}"
        authors.append({
            "AuthorID":       author_id,
            "AuthorName":     short,
            "AuthorFullName": full,
            "Orcid":          None,
            "ResearcherID":   None,
            "Email":          None,
        })
    return authors


def _parse_affiliations(row: pd.Series, authors: list[dict]) -> list[dict]:
    """
    Extrae afiliaciones desde 'authors_with_affiliations'.
    Formato Scopus: 'Apellido N., Afiliacion, Pais; ...'
    """
    raw = row.get("authors_with_affiliations", "")
    if not raw or pd.isna(raw):
        return []

    affiliations = []
    entries = _split(str(raw), sep=";")

    for i, entry in enumerate(entries):
        parts = [p.strip() for p in entry.split(",")]
        # El primer token es el nombre del autor; el resto es afiliación
        affil_text = ", ".join(parts[1:-1]) if len(parts) > 2 else None
        country    = parts[-1] if len(parts) > 1 else None

        # Asociar con el AuthorID correspondiente por posición
        author_id = authors[i]["AuthorID"] if i < len(authors) else None

        affiliations.append({
            "SR":          row["SR"],
            "AuthorID":    author_id,
            "Affiliation": affil_text,
            "Country":     country,
        })
    return affiliations


# ─────────────────────────────────────────────────────────────────────────────
# Creación del esquema SQL
# ─────────────────────────────────────────────────────────────────────────────

DDL = """
CREATE TABLE IF NOT EXISTS Article (
    SR               TEXT PRIMARY KEY,
    title            TEXT,
    abstract         TEXT,
    year             INTEGER,
    cited_by         INTEGER,
    author_keywords  TEXT,
    index_keywords   TEXT,
    doi              TEXT,
    document_type    TEXT,
    source_title     TEXT,
    language         TEXT,
    ismainarticle    INTEGER,
    publisher        TEXT,
    open_access      TEXT
);

CREATE TABLE IF NOT EXISTS Author (
    AuthorID       TEXT PRIMARY KEY,
    AuthorName     TEXT,
    AuthorFullName TEXT,
    Orcid          TEXT,
    ResearcherID   TEXT,
    Email          TEXT
);

CREATE TABLE IF NOT EXISTS ArticleAuthor (
    SR                  TEXT,
    AuthorID            TEXT,
    AuthorOrder         INTEGER,
    CorrespondingAuthor INTEGER DEFAULT 0,
    PRIMARY KEY (SR, AuthorID),
    FOREIGN KEY (SR)       REFERENCES Article(SR),
    FOREIGN KEY (AuthorID) REFERENCES Author(AuthorID)
);

CREATE TABLE IF NOT EXISTS Affiliation (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    SR          TEXT,
    AuthorID    TEXT,
    Affiliation TEXT,
    Country     TEXT,
    FOREIGN KEY (SR)       REFERENCES Article(SR),
    FOREIGN KEY (AuthorID) REFERENCES Author(AuthorID)
);

CREATE TABLE IF NOT EXISTS journal (
    journal_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    source_title TEXT UNIQUE,
    journal      TEXT
);

CREATE TABLE IF NOT EXISTS scimagodb (
    SR                     TEXT PRIMARY KEY,
    SJR                    REAL,
    "SJR Best Quartile"    TEXT,
    "H index"              INTEGER,
    "Citations / Doc. (2years)" REAL,
    FOREIGN KEY (SR) REFERENCES Article(SR)
);

CREATE TABLE IF NOT EXISTS Citation (
    SR     TEXT,
    SR_ref TEXT,
    PRIMARY KEY (SR, SR_ref),
    FOREIGN KEY (SR)     REFERENCES Article(SR),
    FOREIGN KEY (SR_ref) REFERENCES Article(SR)
);

CREATE TABLE IF NOT EXISTS TreeOfScience (
    SR              TEXT PRIMARY KEY,
    tos             TEXT,
    author          TEXT,
    title           TEXT,
    doi             TEXT,
    author_keywords TEXT,
    FOREIGN KEY (SR) REFERENCES Article(SR)
);

CREATE TABLE IF NOT EXISTS egosauthors (
    Source TEXT,
    Target TEXT,
    Type   TEXT,
    Weight REAL,
    PRIMARY KEY (Source, Target)
);
"""


def create_schema(conn: sqlite3.Connection) -> None:
    """Crea todas las tablas si no existen."""
    conn.executescript(DDL)
    conn.commit()


# ─────────────────────────────────────────────────────────────────────────────
# Carga principal
# ─────────────────────────────────────────────────────────────────────────────

def load_excel(xlsx_path: Path, db_path: Path) -> None:
    """
    Lee el Excel de Scopus y lo normaliza en las 9 tablas de SQLite.

    Parámetros
    ----------
    xlsx_path : Path  Ruta al archivo .xlsx
    db_path   : Path  Ruta a la BD SQLite de destino (se crea si no existe)
    """
    print(f"📂 Leyendo Excel: {xlsx_path}")
    df = pd.read_excel(xlsx_path, dtype=str)
    df = df.where(pd.notna(df), None)   # Convertir NaN → None (NULL en SQL)
    print(f"   {len(df):,} filas leídas, {len(df.columns)} columnas")

    # Asegurar que el directorio de la BD existe
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = OFF")
    create_schema(conn)

    # ── Conjuntos para deduplicación en memoria ──────────────────────────────
    seen_authors: dict[str, dict] = {}   # AuthorID → datos del autor
    journals_inserted: set[str] = set()

    # ── Listas de registros a insertar en batch ──────────────────────────────
    articles      = []
    article_authors = []
    affiliations  = []

    print("⚙️  Procesando filas...")
    for _, row in tqdm(df.iterrows(), total=len(df), unit="art"):

        sr = str(row["SR"]).strip()

        # ── Article ──────────────────────────────────────────────────────────
        articles.append({
            "SR":             sr,
            "title":          row.get("title"),
            "abstract":       row.get("abstract"),
            "year":           _to_int(row.get("year")),
            "cited_by":       _to_int(row.get("cited_by")),
            "author_keywords":row.get("author_keywords"),
            "index_keywords": row.get("index_keywords"),
            "doi":            row.get("doi"),
            "document_type":  row.get("document_type"),
            "source_title":   row.get("source_title"),
            "language":       row.get("language"),
            "ismainarticle":  _to_int(row.get("ismainarticle")),
            "publisher":      row.get("publisher"),
            "open_access":    row.get("open_access_indicator"),
        })

        # ── Autores ───────────────────────────────────────────────────────────
        authors = _parse_authors(row)
        for order, author in enumerate(authors, start=1):
            aid = author["AuthorID"]
            if aid not in seen_authors:
                seen_authors[aid] = author
            article_authors.append({
                "SR":                 sr,
                "AuthorID":           aid,
                "AuthorOrder":        order,
                "CorrespondingAuthor": 1 if order == 1 else 0,
            })

        # ── Afiliaciones ──────────────────────────────────────────────────────
        affiliations.extend(_parse_affiliations(row, authors))

        # ── Journal ───────────────────────────────────────────────────────────
        st = row.get("source_title")
        if st and st not in journals_inserted:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO journal (source_title, journal) VALUES (?, ?)",
                    (st, row.get("journal"))
                )
                journals_inserted.add(st)
            except sqlite3.Error:
                pass

    # ── Inserciones batch ─────────────────────────────────────────────────────
    print("💾 Insertando Article...")
    conn.executemany(
        """INSERT OR REPLACE INTO Article
           (SR,title,abstract,year,cited_by,author_keywords,index_keywords,
            doi,document_type,source_title,language,ismainarticle,publisher,open_access)
           VALUES (:SR,:title,:abstract,:year,:cited_by,:author_keywords,:index_keywords,
                   :doi,:document_type,:source_title,:language,:ismainarticle,:publisher,:open_access)""",
        articles
    )

    print("💾 Insertando Author...")
    conn.executemany(
        """INSERT OR IGNORE INTO Author
           (AuthorID,AuthorName,AuthorFullName,Orcid,ResearcherID,Email)
           VALUES (:AuthorID,:AuthorName,:AuthorFullName,:Orcid,:ResearcherID,:Email)""",
        list(seen_authors.values())
    )

    print("💾 Insertando ArticleAuthor...")
    conn.executemany(
        """INSERT OR REPLACE INTO ArticleAuthor
           (SR,AuthorID,AuthorOrder,CorrespondingAuthor)
           VALUES (:SR,:AuthorID,:AuthorOrder,:CorrespondingAuthor)""",
        article_authors
    )

    print("💾 Insertando Affiliation...")
    conn.executemany(
        """INSERT INTO Affiliation (SR,AuthorID,Affiliation,Country)
           VALUES (:SR,:AuthorID,:Affiliation,:Country)""",
        affiliations
    )

    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")
    conn.close()

    print(f"\n✅ Base de datos creada en: {db_path}")
    _print_summary(db_path)


def _to_int(value) -> int | None:
    """Convierte a entero de forma segura; retorna None si falla."""
    try:
        return int(float(str(value))) if value is not None else None
    except (ValueError, TypeError):
        return None


def _print_summary(db_path: Path) -> None:
    """Imprime el conteo de filas por tabla."""
    conn = sqlite3.connect(db_path)
    tables = ["Article", "Author", "ArticleAuthor", "Affiliation",
              "journal", "scimagodb", "Citation", "TreeOfScience", "egosauthors"]
    print("\n── Resumen de la BD ──────────────────────────")
    for t in tables:
        try:
            n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            print(f"  {t:20s}: {n:>6,} filas")
        except sqlite3.OperationalError:
            print(f"  {t:20s}: (tabla no encontrada)")
    conn.close()


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Carga el Excel de Scopus a SQLite"
    )
    parser.add_argument(
        "--input", required=True,
        help="Ruta al archivo Scopus_data.xlsx"
    )
    parser.add_argument(
        "--db", default="data/db/bibliometria.db",
        help="Ruta de salida para la BD SQLite (default: data/db/bibliometria.db)"
    )
    args = parser.parse_args()

    load_excel(Path(args.input), Path(args.db))