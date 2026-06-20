"""
generate_questions.py — Phase 2: Generación de preguntas y gold SQLs
====================================================================
Aplica 5 plantillas de preguntas a cada una de las 32 bases de datos,
genera los SQLs gold correspondientes y los valida ejecutándolos.

Uso:
    python evaluation/scripts/generate_questions.py

Salida:
    bird_evaluation/questions_raw.json  → todas las preguntas generadas
"""

import json
import sqlite3
import random
import re
from pathlib import Path

DB_DIR = Path("db/sqlite")
OUTPUT_DIR = Path("bird_evaluation")
SCHEMAS_DIR = OUTPUT_DIR / "schemas"

random.seed(42)


def load_schema(db_name: str) -> dict:
    path = SCHEMAS_DIR / f"{db_name}_schema.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def table_has_column(schema: dict, table: str, column: str) -> bool:
    t = schema["tables"].get(table)
    if not t:
        return False
    return any(c["name"] == column for c in t["columns"])


def get_sample_value(schema: dict, table: str, column: str) -> str:
    rows = schema["tables"].get(table, {}).get("sample_rows", [])
    for row in rows:
        val = row.get(column)
        if val and str(val).strip() not in ("", "N/A", "nan", "NaN", "None"):
            return str(val).strip()
    return ""


def get_distinct_values(db_path: str, table: str, column: str, limit: int = 10) -> list:
    """Obtiene valores distintos de una columna desde la BD real."""
    try:
        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            f'SELECT DISTINCT "{column}" FROM "{table}" '
            f'WHERE "{column}" IS NOT NULL AND "{column}" != "" '
            f'ORDER BY 1 LIMIT {limit}'
        ).fetchall()
        conn.close()
        return [r[0] for r in rows if r[0] is not None]
    except Exception:
        return []


def get_sample_quartile(db_path: str) -> str:
    vals = get_distinct_values(db_path, "scimagodb", "SJR Best Quartile")
    for v in vals:
        sv = str(v).strip().upper()
        if sv in ("Q1", "Q2", "Q3", "Q4"):
            return sv
    return "Q1"


def get_sample_year(db_path: str) -> int:
    try:
        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT year FROM article WHERE year IS NOT NULL "
            "ORDER BY year DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if row and row[0]:
            return int(row[0])
    except Exception:
        pass
    return 2020


def get_sample_country(db_path: str) -> str:
    vals = get_distinct_values(db_path, "affiliation", "country", 20)
    for v in vals:
        sv = str(v).strip().upper()
        if sv not in ("NO COUNTRY", "", "NAN", "NONE"):
            return str(v).strip()
    return "Colombia"


def get_tos_values(db_path: str) -> dict:
    """Obtiene conteo de clasificaciones Tree of Science."""
    try:
        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT tos, COUNT(1) FROM treeofscience "
            "GROUP BY tos ORDER BY COUNT(1) DESC"
        ).fetchall()
        conn.close()
        counts = {}
        for r in rows:
            key = str(r[0]).strip().lower() if r[0] else "unknown"
            counts[key] = r[1]
        return counts
    except Exception:
        return {}


# ────────────────────────────────────────────────────────────
# Plantillas de preguntas (Q1–Q5)
# ────────────────────────────────────────────────────────────

QUESTION_TEMPLATES = [
    # ── Q1: Conteo básico por año ──────────────────────────
    {
        "id": "Q1",
        "category": "basic_count",
        "difficulty": "simple",
        "tables_used": ["article"],
        "description": "Basic article count by year",
        "generate": lambda db_name, db_path, schema: {
            "question_es": (
                f"¿Cuántos artículos se publicaron por año en el corpus "
                f"de {db_name}? Muestra el año y el conteo ordenado cronológicamente."
            ),
            "question_en": (
                f"How many articles were published per year in the "
                f"{db_name} corpus? Show the year and count ordered chronologically."
            ),
            "SQL": "SELECT year, COUNT(1) AS total FROM article "
                   "WHERE year IS NOT NULL "
                   "GROUP BY year ORDER BY year;",
            "evidence_es": "La columna year es INTEGER en la tabla article",
            "evidence_en": "The year column is INTEGER in the article table",
        },
    },

    # ── Q2: Top autores más prolíficos ──────────────────────
    {
        "id": "Q2",
        "category": "author_ranking",
        "difficulty": "medium",
        "tables_used": ["author", "articleauthor"],
        "description": "Most prolific authors ranking",
        "generate": lambda db_name, db_path, schema: {
            "question_es": (
                f"¿Cuáles son los 5 autores más prolíficos en el corpus "
                f"de {db_name}? Muestra el nombre del autor y el número "
                f"de artículos, ordenados de mayor a menor."
            ),
            "question_en": (
                f"Who are the top 5 most prolific authors in the "
                f"{db_name} corpus? Show the author name and article count, "
                f"ordered from highest to lowest."
            ),
            "SQL": "SELECT a.authorname, COUNT(1) AS num_articles "
                   "FROM articleauthor aa "
                   "JOIN author a ON aa.authorid = a.authorid "
                   "GROUP BY a.authorname "
                   "ORDER BY num_articles DESC LIMIT 5;",
            "evidence_es": "La relación autor-artículo está en articleauthor. "
                          "AuthorName tiene el nombre del autor.",
            "evidence_en": "The author-article relationship is in articleauthor. "
                          "AuthorName has the author's name.",
        },
    },

    # ── Q3: Artículos en revistas Q1 con más citas ─────────
    {
        "id": "Q3",
        "category": "quartile_filter",
        "difficulty": "medium",
        "tables_used": ["article", "scimagodb"],
        "description": "Top articles in Q1 journals by citations",
        "generate": lambda db_name, db_path, schema: {
            "question_es": (
                f"Lista los 10 artículos del corpus de {db_name} "
                f"publicados en revistas Q1 (primer cuartil), "
                f"ordenados por número de citas de mayor a menor. "
                f"Muestra el título, año y citas."
            ),
            "question_en": (
                f"List the top 10 articles in the {db_name} corpus "
                f"published in Q1 journals (first quartile), "
                f"ordered by citation count from highest to lowest. "
                f"Show the title, year, and citations."
            ),
            "SQL": "SELECT a.title, a.year, CAST(a.cited_by AS INTEGER) AS citations "
                   "FROM article a "
                   "JOIN scimagodb s ON a.sr = s.sr "
                    'WHERE s."SJR Best Quartile" = \'Q1\' '
                   "ORDER BY citations DESC LIMIT 10;",
             "evidence_es": '"SJR Best Quartile" en scimagodb indica el cuartil '
                           'Scimago. cited_by está como INTEGER.',
             "evidence_en": '"SJR Best Quartile" in scimagodb indicates the '
                           'Scimago quartile. cited_by is stored as INTEGER.',
        },
    },

    # ── Q4: Países con más publicaciones ────────────────────
    {
        "id": "Q4",
        "category": "country_analysis",
        "difficulty": "hard",
        "tables_used": ["affiliation", "articleauthor", "article"],
        "description": "Top countries by publication count",
        "generate": lambda db_name, db_path, schema: {
            "question_es": (
                f"¿Cuáles son los 10 países con más publicaciones "
                f"en el corpus de {db_name}? Muestra el país y el "
                f"número de artículos, ordenados de mayor a menor."
            ),
            "question_en": (
                f"What are the top 10 countries with the most publications "
                f"in the {db_name} corpus? Show the country and article "
                f"count, ordered from highest to lowest."
            ),
            "SQL": "SELECT aff.country, COUNT(DISTINCT aff.sr) AS num_articles "
                   "FROM affiliation aff "
                   "WHERE aff.country IS NOT NULL "
                   "AND aff.country != '' "
                   "AND aff.country != 'NO COUNTRY' "
                   "GROUP BY aff.country "
                   "ORDER BY num_articles DESC LIMIT 10;",
            "evidence_es": "La tabla affiliation relaciona artículos con países. "
                          "Usar COUNT(DISTINCT sr) para evitar duplicados por coautoría. "
                          "Excluir filas donde country sea NULL, vacío o 'NO COUNTRY'.",
            "evidence_en": "The affiliation table links articles to countries. "
                          "Use COUNT(DISTINCT sr) to avoid duplicates from co-authorship. "
                          "Exclude rows where country is NULL, empty, or 'NO COUNTRY'.",
        },
    },

    # ── Q5: Distribución Tree of Science ────────────────────
    {
        "id": "Q5",
        "category": "tree_of_science",
        "difficulty": "hard",
        "tables_used": ["treeofscience"],
        "description": "Tree of Science structural distribution",
        "generate": lambda db_name, db_path, schema: {
            "question_es": (
                f"¿Cómo se distribuyen los artículos del corpus de "
                f"{db_name} en las categorías del Tree of Science "
                f"(root, trunk, leaf)? Muestra cada categoría y su conteo."
            ),
            "question_en": (
                f"How are the articles in the {db_name} corpus distributed "
                f"across Tree of Science categories (root, trunk, leaf)? "
                f"Show each category and its count."
            ),
            "SQL": "SELECT tos, COUNT(1) AS total FROM treeofscience "
                   "WHERE tos IS NOT NULL "
                   "GROUP BY tos ORDER BY total DESC;",
            "evidence_es": "TreeOfScience.tos contiene la clasificación "
                          "(root, trunk, leaf, branch_N).",
            "evidence_en": "TreeOfScience.tos contains the classification "
                          "(root, trunk, leaf, branch_N).",
        },
    },
]


def build_question_id(db_name: str, qid: str) -> str:
    return f"{db_name}_{qid}"


def validate_sql(db_path: str, sql: str) -> dict:
    """Ejecuta el SQL gold contra la BD y retorna resultado."""
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description]
        rows = cursor.fetchall()
        row_count = len(rows)
        conn.close()
        return {
            "valid": True,
            "columns": columns,
            "row_count": row_count,
            "rows_preview": [
                {columns[i]: row[i] for i in range(len(columns))}
                for row in rows[:5]
            ],
        }
    except Exception as e:
        return {
            "valid": False,
            "error": str(e),
            "columns": [],
            "row_count": 0,
            "rows_preview": [],
        }


def main():
    db_files = sorted(DB_DIR.glob("*.db"))
    print(f"Generando preguntas para {len(db_files)} bases de datos...\n")

    all_questions = []
    stats = {"generated": 0, "valid": 0, "invalid": 0}
    invalid_details = []

    for db_path in db_files:
        db_name = db_path.stem
        schema = load_schema(db_name)

        for tmpl in QUESTION_TEMPLATES:
            qid = build_question_id(db_name, tmpl["id"])

            # Verificar que las tablas necesarias existen
            tables_ok = all(t in schema["tables"] for t in tmpl["tables_used"])
            if not tables_ok:
                missing = [t for t in tmpl["tables_used"] if t not in schema["tables"]]
                print(f"  ! {db_name} {tmpl['id']}: tablas faltantes {missing}, omitiendo")
                continue

            question = tmpl["generate"](db_name, str(db_path), schema)

            # Validar SQL
            result = validate_sql(str(db_path), question["SQL"])

            entry = {
                "question_id": qid,
                "db_id": db_name,
                "category": tmpl["category"],
                "difficulty": tmpl["difficulty"],
                "tables_used": tmpl["tables_used"],
                "question_es": question["question_es"],
                "question_en": question["question_en"],
                "SQL": question["SQL"],
                "evidence_es": question["evidence_es"],
                "evidence_en": question["evidence_en"],
                "validation": result,
            }

            all_questions.append(entry)
            stats["generated"] += 1

            if result["valid"]:
                stats["valid"] += 1
                status = "OK"
            else:
                stats["invalid"] += 1
                invalid_details.append(f"    {db_name} {tmpl['id']}: {result['error']}")
                status = "ERROR"

            if result["valid"]:
                print(f"  [{status}] {db_name} {tmpl['id']}: {result['row_count']} filas")
            else:
                print(f"  [{status}] {db_name} {tmpl['id']}: {result['error']}")

    # Guardar
    output_path = OUTPUT_DIR / "questions_raw.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(all_questions, f, indent=2, ensure_ascii=False)

    print(f"\n{'='*60}")
    print(f"  RESUMEN")
    print(f"{'='*60}")
    print(f"  Generadas: {stats['generated']}")
    print(f"  Válidas:   {stats['valid']}")
    print(f"  Inválidas: {stats['invalid']}")
    if invalid_details:
        print(f"\n  Errores:")
        for d in invalid_details:
            print(d)
    print(f"\n  Guardado en: {output_path}")


if __name__ == "__main__":
    main()
