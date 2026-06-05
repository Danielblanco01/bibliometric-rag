"""
extract_schemas.py — Phase 1: Estandarización de esquemas
=========================================================
Analiza las 32 bases de datos SQLite en db/sqlite/ y genera:
  - bird_evaluation/tables.json  → metadatos unificados de tablas/columnas por DB
  - bird_evaluation/schemas/{db_name}_schema.json → esquema detallado por DB

Uso:
    python evaluation/scripts/extract_schemas.py
"""

import json
import sqlite3
import os
from pathlib import Path

DB_DIR = Path("db/sqlite")
OUTPUT_DIR = Path("bird_evaluation")
SCHEMAS_DIR = OUTPUT_DIR / "schemas"

# Tablas core que esperamos encontrar en todas las DBs
CORE_TABLES = [
    "article", "author", "articleauthor", "affiliation",
    "journal", "scimagodb", "citation", "treeofscience",
]


def extract_schema(db_path: Path) -> dict:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    tables = {}
    table_rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()

    for t in table_rows:
        tname = t["name"]
        columns = conn.execute(f"PRAGMA table_info('{tname}')").fetchall()
        col_list = []
        for c in columns:
            col_list.append({
                "name": c["name"],
                "type": c["type"],
                "notnull": bool(c["notnull"]),
                "pk": bool(c["pk"]),
            })

        row_count = conn.execute(f"SELECT COUNT(1) FROM \"{tname}\"").fetchone()[0]

        # Muestra de 3 filas para entender valores
        sample_rows = []
        try:
            sample = conn.execute(f"SELECT * FROM \"{tname}\" LIMIT 3").fetchall()
            for row in sample:
                sample_rows.append(dict(row))
        except Exception:
            pass

        tables[tname] = {
            "columns": col_list,
            "row_count": row_count,
            "sample_rows": sample_rows,
        }

    # Detectar FKs (PRAGMA foreign_key_list no siempre está poblado en SQLite)
    # Las FKs se infieren por convención de nombres
    foreign_keys = []
    inferred_fks = [
        ("article", "sr", "scimagodb", "sr"),
        ("article", "sr", "citation", "sr"),
        ("article", "sr", "treeofscience", "sr"),
        ("article", "sr", "articleauthor", "sr"),
        ("article", "sr", "affiliation", "sr"),
        ("author", "authorid", "articleauthor", "authorid"),
        ("author", "authorid", "affiliation", "authorid"),
        ("journal", "source_title", "article", "source_title"),
    ]
    for parent, parent_col, child, child_col in inferred_fks:
        if parent in tables and child in tables:
            foreign_keys.append({
                "parent_table": parent,
                "parent_column": parent_col,
                "child_table": child,
                "child_column": child_col,
            })

    conn.close()

    return {
        "db_name": db_path.stem,
        "db_path": str(db_path),
        "db_size_bytes": db_path.stat().st_size,
        "tables": tables,
        "core_tables_present": [t for t in CORE_TABLES if t in tables],
        "extra_tables": [t for t in tables if t not in CORE_TABLES],
        "foreign_keys": foreign_keys,
        "total_articles": tables.get("article", {}).get("row_count", 0),
    }


def build_tables_json(all_schemas: list[dict]) -> dict:
    """
    Construye el archivo tables.json al estilo BIRD.
    """
    tables_json = {}

    for schema in all_schemas:
        db_name = schema["db_name"]
        db_entry = {
            "db_id": db_name,
            "path": schema["db_path"],
            "size_bytes": schema["db_size_bytes"],
            "total_articles": schema["total_articles"],
            "tables": [],
        }

        for tname, tinfo in schema["tables"].items():
            table_entry = {
                "name": tname,
                "row_count": tinfo["row_count"],
                "columns": [],
                "primary_keys": [],
            }
            for col in tinfo["columns"]:
                col_entry = {
                    "name": col["name"],
                    "type": col["type"],
                    "notnull": col["notnull"],
                }
                table_entry["columns"].append(col_entry)
                if col["pk"]:
                    table_entry["primary_keys"].append(col["name"])
            db_entry["tables"].append(table_entry)

        tables_json[db_name] = db_entry

    return tables_json


def main():
    SCHEMAS_DIR.mkdir(parents=True, exist_ok=True)

    db_files = sorted(DB_DIR.glob("*.db"))
    print(f"Encontradas {len(db_files)} bases de datos en {DB_DIR}/\n")

    all_schemas = []

    for db_path in db_files:
        db_name = db_path.stem
        print(f"  Analizando {db_name}... ", end="", flush=True)

        try:
            schema = extract_schema(db_path)
            all_schemas.append(schema)

            # Guardar schema individual
            schema_path = SCHEMAS_DIR / f"{db_name}_schema.json"
            with open(schema_path, "w", encoding="utf-8") as f:
                json.dump(schema, f, indent=2, ensure_ascii=False)
            print(f"OK ({schema['total_articles']} artículos, "
                  f"{len(schema['tables'])} tablas)")
        except Exception as e:
            print(f"ERROR: {e}")

    # Construir tables.json unificado
    tables_json = build_tables_json(all_schemas)
    tables_path = OUTPUT_DIR / "tables.json"
    with open(tables_path, "w", encoding="utf-8") as f:
        json.dump(tables_json, f, indent=2, ensure_ascii=False)

    # Resumen
    print(f"\n{'='*60}")
    print(f"  RESUMEN")
    print(f"{'='*60}")
    print(f"  BDs analizadas: {len(all_schemas)}")
    print(f"  Tablas comunes: {CORE_TABLES}")
    print(f"  Total artículos: {sum(s['total_articles'] for s in all_schemas):,}")
    print(f"  Tablas extra encontradas: {set().union(*[set(s['extra_tables']) for s in all_schemas])}")
    print(f"\n  Archivos generados:")
    print(f"    {tables_path}")
    print(f"    {SCHEMAS_DIR / '{db_name}_schema.json'} (x{len(all_schemas)})")

    # Detectar diferencias entre esquemas
    print(f"\n{'='*60}")
    print(f"  DIFERENCIAS ENTRE ESQUEMAS")
    print(f"{'='*60}")

    ref_cols = set()
    for i, s in enumerate(all_schemas):
        article = s["tables"].get("article", {})
        cols = set(c["name"] for c in article.get("columns", []))
        if i == 0:
            ref_cols = cols
        elif cols != ref_cols:
            missing = ref_cols - cols
            extra = cols - ref_cols
            if missing:
                print(f"  {s['db_name']}: FALTAN columnas: {missing}")
            if extra:
                print(f"  {s['db_name']}: EXTRA columnas: {extra}")

    print(f"\n  Hecho.")


if __name__ == "__main__":
    main()
