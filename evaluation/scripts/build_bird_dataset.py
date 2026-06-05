"""
build_bird_dataset.py — Phase 3: Estructurar dataset BIRD
===========================================================
Toma las preguntas generadas (questions_raw.json) y estructura:
  - bird_evaluation/train.json  → 80% (128 preguntas)
  - bird_evaluation/dev.json    → 20% (32 preguntas)
  - bird_evaluation/test.json   → 100% (160, para evaluación completa)
  - bird_evaluation/tables.json → metadatos de tablas por DB

Filtra preguntas inválidas (wom Q3, Q4) y divide estratificadamente
por categoría de dificultad.

Uso:
    python evaluation/scripts/build_bird_dataset.py
"""

import json
import random
from pathlib import Path

OUTPUT_DIR = Path("bird_evaluation")
random.seed(42)

TRAIN_RATIO = 0.8


def load_questions() -> list[dict]:
    path = OUTPUT_DIR / "questions_raw.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_sql_for_db(questions: list[dict], db_id: str, qid: str) -> str | None:
    for q in questions:
        if q["db_id"] == db_id and q["question_id"].endswith(qid):
            return q["SQL"]
    return None


def build_tables_json(questions: list[dict]) -> dict:
    """
    Construye tables.json al estilo BIRD con los metadatos de tabla.
    """
    from collections import OrderedDict

    # Agrupar preguntas por DB
    db_map = {}
    for q in questions:
        db_id = q["db_id"]
        if db_id not in db_map:
            db_map[db_id] = {
                "db_id": db_id,
                "tables": set(),
                "column_names": {},
                "table_names": [],
            }
        for t in q["tables_used"]:
            db_map[db_id]["tables"].add(t)

    # Cargar schemas reales
    schemas_dir = OUTPUT_DIR / "schemas"
    tables_json = {}
    for db_id, info in db_map.items():
        schema_path = schemas_dir / f"{db_id}_schema.json"
        if not schema_path.exists():
            continue

        with open(schema_path, "r", encoding="utf-8") as f:
            schema = json.load(f)

        db_entry = {
            "db_id": db_id,
            "table_names": [],
            "column_names": [],
            "table_names_original": [],
            "column_names_original": [],
            "column_types": [],
            "foreign_keys": [],
            "primary_keys": [],
        }

        col_idx = 0
        for tname, tinfo in schema["tables"].items():
            db_entry["table_names"].append(tname.capitalize() if tname in info["tables"] else tname)
            db_entry["table_names_original"].append(tname)

            for col in tinfo["columns"]:
                db_entry["column_names"].append([col_idx, col["name"]])
                db_entry["column_names_original"].append([col_idx, col["name"]])
                db_entry["column_types"].append(col["type"])
                if col["pk"]:
                    db_entry["primary_keys"].append(len(db_entry["column_names"]) - 1)

            col_idx += 1

        # Mapear foreign keys
        for fk in schema.get("foreign_keys", []):
            parent = fk["parent_table"]
            child = fk["child_table"]
            parent_col = fk["parent_column"]
            child_col = fk["child_column"]

            parent_table_idx = db_entry["table_names_original"].index(parent)
            child_table_idx = db_entry["table_names_original"].index(child)

            # Encontrar índices de columnas en la lista plana
            def find_col_idx(table_idx, col_name):
                for i, (tidx, cname) in enumerate(db_entry["column_names_original"]):
                    if tidx == table_idx and cname == col_name:
                        return i
                return -1

            p_idx = find_col_idx(parent_table_idx, parent_col)
            c_idx = find_col_idx(child_table_idx, child_col)
            if p_idx >= 0 and c_idx >= 0:
                db_entry["foreign_keys"].append([c_idx, p_idx])

        tables_json[db_id] = db_entry

    return tables_json


def split_dataset(questions: list[dict]) -> tuple[list[dict], list[dict]]:
    """
    Divide estratificadamente por dificultad.
    """
    # Separar válidas e inválidas
    valid = [q for q in questions if q.get("validation", {}).get("valid", False)]
    invalid = [q for q in questions if not q.get("validation", {}).get("valid", False)]

    train = []
    dev = []

    # Agrupar por dificultad
    by_difficulty = {}
    for q in valid:
        diff = q.get("difficulty", "medium")
        by_difficulty.setdefault(diff, []).append(q)

    for diff, group in by_difficulty.items():
        random.shuffle(group)
        n_train = max(1, int(len(group) * TRAIN_RATIO))
        train.extend(group[:n_train])
        dev.extend(group[n_train:])

    # Poner las inválidas en dev para que quede registro
    dev.extend(invalid)

    random.shuffle(train)
    random.shuffle(dev)

    return train, dev


def clean_question(q: dict) -> dict:
    """
    Limpia la pregunta para output final: quita validación interna,
    mantiene solo campos relevantes para BIRD.
    """
    return {
        "question_id": q["question_id"],
        "db_id": q["db_id"],
        "category": q["category"],
        "difficulty": q["difficulty"],
        "tables_used": q["tables_used"],
        "question_es": q["question_es"],
        "question_en": q["question_en"],
        "SQL": q["SQL"],
        "evidence_es": q["evidence_es"],
        "evidence_en": q["evidence_en"],
    }


def main():
    questions = load_questions()
    print(f"Cargadas {len(questions)} preguntas desde questions_raw.json\n")

    # Construir tables.json
    tables_json = build_tables_json(questions)
    with open(OUTPUT_DIR / "tables.json", "w", encoding="utf-8") as f:
        json.dump(tables_json, f, indent=2, ensure_ascii=False)
    print(f"  tables.json: {len(tables_json)} bases de datos")

    # Split train/dev
    train_qs, dev_qs = split_dataset(questions)

    # Limpiar preguntas para output
    train_clean = [clean_question(q) for q in train_qs]
    dev_clean = [clean_question(q) for q in dev_qs]
    all_clean = [clean_question(q) for q in questions]

    # Guardar
    for name, data in [
        ("train.json", train_clean),
        ("dev.json", dev_clean),
        ("test.json", all_clean),
    ]:
        path = OUTPUT_DIR / name
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"  train.json: {len(train_clean)} preguntas")
    print(f"  dev.json:   {len(dev_clean)} preguntas")
    print(f"  test.json:  {len(all_clean)} preguntas")

    # Estadísticas
    valid_count = sum(1 for q in questions if q.get("validation", {}).get("valid", False))
    invalid_count = sum(1 for q in questions if not q.get("validation", {}).get("valid", False))

    print(f"\n{'='*60}")
    print(f"  ESTADÍSTICAS DEL DATASET")
    print(f"{'='*60}")
    print(f"  Total preguntas:        {len(questions)}")
    print(f"  Gold SQLs válidas:      {valid_count}")
    print(f"  Gold SQLs inválidas:    {invalid_count}")
    if invalid_count:
        invalid_dbs = set(q["db_id"] for q in questions if not q.get("validation", {}).get("valid", False))
        print(f"  Bases de datos afectadas: {invalid_dbs}")
    print(f"\n  Por dificultad:")
    for diff in ["simple", "medium", "hard"]:
        count = sum(1 for q in questions if q.get("difficulty") == diff)
        print(f"    {diff}: {count}")
    print(f"\n  Por categoría:")
    cats = {}
    for q in questions:
        c = q.get("category", "unknown")
        cats[c] = cats.get(c, 0) + 1
    for c, n in sorted(cats.items()):
        print(f"    {c}: {n}")
    print(f"\n  Guardado en {OUTPUT_DIR}/")


if __name__ == "__main__":
    main()
