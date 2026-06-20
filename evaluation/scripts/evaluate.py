"""
evaluate.py — Phase 4: Motor de evaluación estilo BIRD
======================================================
Implementa:
  1. Execution Accuracy (EX) — proporción de resultados idénticos entre
     SQL predicho y SQL gold
  2. Valid Efficiency Score (VES) — eficiencia relativa de SQLs correctos
  3. Evaluación zero-shot con Ollama (baseline)
  4. Evaluación del sistema RAG actual

Uso:
    # Evaluar zero-shot baseline
    python evaluation/scripts/evaluate.py --mode zero-shot --dataset bird_evaluation/dev.json

    # Evaluar sistema RAG actual
    python evaluation/scripts/evaluate.py --mode rag --dataset bird_evaluation/dev.json

    # Evaluar con SQLs gold directamente (validación)
    python evaluation/scripts/evaluate.py --mode gold --dataset bird_evaluation/dev.json
"""

import argparse
import json
import os
import re
import sqlite3
import time
from pathlib import Path

DB_DIR = Path("data/db")
OUTPUT_DIR = Path("bird_evaluation")


# ────────────────────────────────────────────────────────────
# Métricas de evaluación
# ────────────────────────────────────────────────────────────

def execute_sql(db_path: str, sql: str, timeout_ms: int = 5000) -> dict:
    """
    Ejecuta un SQL y retorna sus resultados + tiempo de ejecución.
    """
    try:
        conn = sqlite3.connect(db_path)
        start = time.perf_counter()

        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description]
        rows = [tuple(row) for row in cursor.fetchall()]

        elapsed = (time.perf_counter() - start) * 1000  # ms
        conn.close()

        return {
            "success": True,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "execution_time_ms": round(elapsed, 2),
            "error": None,
        }
    except Exception as e:
        return {
            "success": False,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "execution_time_ms": 0,
            "error": str(e),
        }


def normalize_rows(rows: list[tuple]) -> set:
    """
    Normaliza filas para comparación: todo a string, espacios recortados,
    None convertido a string vacío.
    """
    normalized = set()
    for row in rows:
        norm = tuple(
            str(v).strip().lower() if v is not None else ""
            for v in row
        )
        normalized.add(norm)
    return normalized


def execution_accuracy(pred_result: dict, gold_result: dict) -> tuple[bool, str]:
    """
    EX: 1 si los resultados coinciden exactamente (como conjuntos).
    Retorna (acierto: bool, detalle: str).
    """
    if not pred_result["success"]:
        return False, f"Predicted SQL error: {pred_result['error']}"

    if not gold_result["success"]:
        return False, f"Gold SQL error: {gold_result['error']}"

    gold_rows = normalize_rows(gold_result["rows"])
    pred_rows = normalize_rows(pred_result["rows"])

    if gold_rows == pred_rows:
        return True, "EXACT MATCH"

    # Coincidencia parcial
    gold_cols = set(gold_result["columns"])
    pred_cols = set(pred_result["columns"])

    if gold_rows.issubset(pred_rows) and pred_rows.issubset(gold_rows):
        return True, "MATCH (column order diff)"

    if gold_cols != pred_cols:
        return False, (f"Column mismatch: "
                       f"gold={list(gold_cols - pred_cols)}, "
                       f"pred={list(pred_cols - gold_cols)}")

    if gold_result["row_count"] != pred_result["row_count"]:
        return False, (f"Row count mismatch: "
                       f"gold={gold_result['row_count']}, "
                       f"pred={pred_result['row_count']}")

    return False, "Row values differ"


def valid_efficiency_score(
    gold_time_ms: float, pred_time_ms: float, is_correct: bool
) -> float:
    """
    VES: sqrt(gold_time / pred_time) si la predicción es correcta, 0 si no.
    """
    if not is_correct or gold_time_ms <= 0:
        return 0.0
    ratio = gold_time_ms / max(pred_time_ms, 0.001)  # evitar división por cero
    return round((ratio ** 0.5), 4)


def get_schema_prompt(db_id: str, include_values: bool = True) -> str:
    """
    Construye el prompt del esquema para zero-shot.
    Formato BIRD: CREATE TABLE nombre (col1 tipo, col2 tipo...)
    """
    schema_path = OUTPUT_DIR / "schemas" / f"{db_id}_schema.json"
    if not schema_path.exists():
        return ""

    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)

    lines = []
    for tname, tinfo in schema["tables"].items():
        cols = []
        for col in tinfo["columns"]:
            col_def = f"  `{col['name']}` {col['type']}"
            cols.append(col_def)

        create_stmt = f"CREATE TABLE {tname} (\n"
        create_stmt += ",\n".join(cols)
        create_stmt += "\n);"
        lines.append(create_stmt)

    return "\n\n".join(lines)


# ────────────────────────────────────────────────────────────
# Evaluadores
# ────────────────────────────────────────────────────────────

def evaluate_gold(dataset: list[dict]) -> list[dict]:
    """
    Evalúa las gold SQLs contra sí mismas (línea base perfecta).
    Sirve para validar que todas las gold SQLs son correctas.
    """
    results = []
    for item in dataset:
        db_path = str(DB_DIR / f"{item['db_id']}.db")

        result = execute_sql(db_path, item["SQL"])
        results.append({
            "question_id": item["question_id"],
            "db_id": item["db_id"],
            "category": item.get("category", ""),
            "difficulty": item.get("difficulty", ""),
            "predicted_sql": item["SQL"],
            "execution": result,
            "ex": result["success"],
            "ves": 1.0 if result["success"] else 0.0,
        })

    return results


def _format_elapsed(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    return f"{m:02d}:{s:02d}"


def evaluate_zero_shot_ollama(
    dataset: list[dict],
    base_url: str = "http://localhost:11434",
    model: str = "glm4:9b",
    temperature: float = 0.0,
    num_predict: int = 512,
) -> list[dict]:
    """
    Evaluación zero-shot con Ollama vía API HTTP.
    """
    import httpx

    system_prompt = (
        "You are an SQLite expert. Generate ONLY the SQL query to answer "
        "the question. No explanations, no markdown, no extra text. "
        "Use only the tables and columns provided."
    )

    total = len(dataset)
    results = []
    http_client = httpx.Client(base_url=base_url, timeout=120)
    eval_start = time.perf_counter()
    correct_count = 0

    for idx, item in enumerate(dataset, 1):
        db_id = item["db_id"]
        question = item.get("question_en") or item.get("question_es", "")
        schema = get_schema_prompt(db_id)

        evidence = item.get("evidence_en") or item.get("evidence_es", "")
        hints = f"\n### Hints:\n{evidence}\n" if evidence else ""

        prompt = (
            f"### Database schema:\n{schema}\n\n"
            f"### Question:\n{question}\n{ hints }"
            f"\n### SQL:\n"
        )

        try:
            q_start = time.perf_counter()
            response = http_client.post(
                "/api/generate",
                json={
                    "model": model,
                    "prompt": f"{system_prompt}\n\n{prompt}",
                    "temperature": temperature,
                    "num_predict": num_predict,
                    "stream": False,
                },
            )
            llm_time = (time.perf_counter() - q_start) * 1000

            resp_data = response.json()
            raw_sql = resp_data.get("response", "").strip()

            # Extraer SQL de la respuesta
            sql = extract_sql(raw_sql)
            db_path = str(DB_DIR / f"{db_id}.db")

            # Ejecutar SQL predicho
            gold_result = execute_sql(db_path, item["SQL"])
            pred_result = execute_sql(db_path, sql)

            # Calcular EX
            ex_correct, ex_detail = execution_accuracy(pred_result, gold_result)

            # Calcular VES
            ves = valid_efficiency_score(
                gold_result["execution_time_ms"],
                pred_result["execution_time_ms"],
                ex_correct,
            )

            if ex_correct:
                correct_count += 1

            results.append({
                "question_id": item["question_id"],
                "db_id": db_id,
                "category": item.get("category", ""),
                "difficulty": item.get("difficulty", ""),
                "gold_sql": item["SQL"],
                "predicted_sql": sql,
                "raw_llm_output": raw_sql,
                "ex": ex_correct,
                "ex_detail": ex_detail,
                "ves": ves,
                "llm_time_ms": round(llm_time, 2),
                "gold_execution": gold_result,
                "pred_execution": pred_result,
            })

            elapsed = time.perf_counter() - eval_start
            status = "OK" if ex_correct else "ER"
            sql_short = sql[:80].replace('\n', ' ') + ('...' if len(sql) > 80 else '')
            print(f"  [{idx:>4}/{total} | {_format_elapsed(elapsed):>8}] [{status}] "
                  f"{item['question_id']}: EX={ex_correct}, VES={ves:.4f}, "
                  f"LLM={llm_time:.0f}ms")
            print(f"         SQL: {sql_short}")

        except Exception as e:
            results.append({
                "question_id": item["question_id"],
                "db_id": db_id,
                "error": str(e),
                "ex": False,
                "ves": 0.0,
            })
            elapsed = time.perf_counter() - eval_start
            print(f"  [{idx:>4}/{total} | {_format_elapsed(elapsed):>8}] [ER] "
                  f"{item['question_id']}: ERROR {e}")

    total_elapsed = time.perf_counter() - eval_start
    http_client.close()
    print(f"\n  {'='*50}")
    print(f"  Resumen: {total} preguntas en {_format_elapsed(total_elapsed)} | "
          f"EX parcial={correct_count/max(total,1):.2%}")
    return results


def extract_sql(raw: str) -> str:
    """
    Extrae SQL de la respuesta del LLM.
    """
    # Intentar extraer de bloque markdown
    match = re.search(
        r"```(?:sql)?\s*\n?(.*?)```", raw, re.DOTALL | re.IGNORECASE
    )
    if match:
        return match.group(1).strip()

    # Buscar primera línea con SELECT/WITH
    lines = raw.strip().split("\n")
    sql_lines = []
    capturing = False
    for line in lines:
        upper = line.strip().upper()
        if upper.startswith(("SELECT", "WITH")):
            capturing = True
        if capturing:
            sql_lines.append(line)
            if ";" in line:
                break

    if sql_lines:
        return "\n".join(sql_lines).strip()

    return raw.strip()


def _get_rag_schema_text(db_id: str, item: dict = None) -> str:
    """
    Construye el esquema en formato CREATE TABLE (con tipos).
    """
    schema_path = OUTPUT_DIR / "schemas" / f"{db_id}_schema.json"
    if not schema_path.exists():
        return ""

    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)

    lines = []
    for tname, tinfo in schema["tables"].items():
        cols = []
        for col in tinfo["columns"]:
            col_def = f"  `{col['name']}` {col['type']}"
            cols.append(col_def)

        create_stmt = f"CREATE TABLE {tname} (\n"
        create_stmt += ",\n".join(cols)
        create_stmt += "\n);"
        lines.append(create_stmt)

    if "foreign_keys" in schema and schema["foreign_keys"]:
        lines.append("")
        lines.append("RELACIONES (para JOINs):")
        for fk in schema["foreign_keys"]:
            lines.append(f"  {fk}")

    return "\n\n".join(lines)


def _search_relevant_articles(db_path: str, question: str, top_k: int = 3) -> str:
    """
    Busca artículos relevantes en la BD usando LIKE sobre title/abstract.
    """
    import sqlite3
    keywords = re.findall(r'\b\w{4,}\b', question.lower())
    keywords = [k for k in keywords if k not in ('para', 'con', 'los', 'las', 'del', 'que', 'mas', 'por', 'como')]
    
    if not keywords:
        return ""

    clauses = []
    for kw in keywords:
        kw_escaped = kw.replace("'", "''")
        clauses.append(f"(LOWER(title) LIKE '%{kw_escaped}%' OR LOWER(abstract) LIKE '%{kw_escaped}%')")
    
    where = " OR ".join(clauses)
    sql = f"SELECT sr, title, year, cited_by FROM article WHERE {where} LIMIT {top_k}"

    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.execute(sql)
        rows = cursor.fetchall()
        conn.close()

        if not rows:
            return ""

        articles = []
        for row in rows:
            articles.append(f"  - {row[1]} ({row[2]}, citado {row[3]} veces)")
        return "\n".join(articles)
    except Exception:
        return ""


RAG_SYSTEM_PROMPT = """Eres un experto en SQL que genera consultas para SQLite.
Tu trabajo es convertir preguntas en español sobre un corpus bibliométrico
en consultas SQL correctas y eficientes.

REGLAS ESTRICTAS:
1. Genera SOLO la consulta SQL, sin explicaciones, sin markdown, sin texto extra.
2. Usa SOLO las tablas y columnas que se te proporcionan — NO inventes columnas.
3. Usa JOINs basándote SOLO en las foreign keys proporcionadas.
4. cited_by y year pueden ser TEXT — usa CAST(columna AS INTEGER) si es necesario.
5. Si la pregunta pide "top", "más", "mejores", incluye ORDER BY ... DESC y LIMIT.
6. Para conteos usa COUNT(1) o COUNT(*). Para artículos distintos usa COUNT(DISTINCT columna).
7. Usa ALIAS EXACTOS para columnas calculadas:
   - Conteo de artículos → AS num_articles
   - Conteo en Tree of Science → AS total (columna tos se llama tos, no la renombres)
   - La columna de clasificación ToS se llama tos, no la cambies a category
8. Responde ÚNICAMENTE con el SQL, nada más."""

RAG_REFINE_PROMPT = """Tu SQL anterior falló al ejecutarse. Corrígelo.

PREGUNTA ORIGINAL: {question}

SQL QUE FALLÓ:
{failed_sql}

ERROR:
{error}

ESQUEMA DISPONIBLE:
{schema}

{hints}

CORRIGE EL SQL. Responde ÚNICAMENTE con el SQL corregido, nada más.

SQL CORREGIDO:"""


def evaluate_rag_system(
    dataset: list[dict],
    base_url: str = "http://localhost:11434",
    model: str = "glm4:9b",
    temperature: float = 0.0,
    num_predict: int = 512,
    max_retries: int = 3,
) -> list[dict]:
    """
    Evalúa el sistema RAG actual contra el dataset BIRD.
    Usa el prompt del sistema RAG real + búsqueda de artículos + retry.
    """
    import httpx

    total = len(dataset)
    results = []
    http_client = httpx.Client(base_url=base_url, timeout=120)
    eval_start = time.perf_counter()
    correct_count = 0

    for idx, item in enumerate(dataset, 1):
        db_id = item["db_id"]
        question = item.get("question_en") or item.get("question_es", "")
        db_path = str(DB_DIR / f"{db_id}.db")

        # 1. Schema en formato RAG
        schema_text = _get_rag_schema_text(db_id, item)

        # 2. Evidence como hints
        evidence = item.get("evidence_en") or item.get("evidence_es", "")
        hints = f"\n### Hints:\n{evidence}\n" if evidence else ""

        # 3. RAG context: artículos relevantes
        rag_context = _search_relevant_articles(db_path, question)
        rag_section = f"\n### Artículos relevantes encontrados:\n{rag_context}\n" if rag_context else ""

        # 4. Prompt estilo RAG
        user_prompt = (
            f"Genera la consulta SQL para responder esta pregunta:\n\n"
            f"PREGUNTA: {question}\n\n"
            f"ESQUEMA DISPONIBLE (usa SOLO estas tablas y columnas):\n{schema_text}\n"
            f"{hints}"
            f"{rag_section}"
            f"\nSQL:"
        )

        # 5. Generar SQL con retry
        sql = ""
        last_error = ""
        attempts = 0

        while attempts <= max_retries:
            try:
                prompt_to_send = (
                    f"{RAG_SYSTEM_PROMPT}\n\n{user_prompt}"
                    if attempts == 0
                    else RAG_REFINE_PROMPT.format(
                        question=question,
                        failed_sql=sql,
                        error=last_error,
                        schema=schema_text,
                        hints=hints,
                    )
                )

                q_start = time.perf_counter()
                response = http_client.post(
                    "/api/generate",
                    json={
                        "model": model,
                        "prompt": prompt_to_send,
                        "temperature": temperature,
                        "num_predict": num_predict,
                        "stream": False,
                    },
                )
                llm_time = (time.perf_counter() - q_start) * 1000

                resp_data = response.json()
                raw_sql = resp_data.get("response", "").strip()
                sql = extract_sql(raw_sql)

                # Ejecutar SQL
                gold_result = execute_sql(db_path, item["SQL"])
                pred_result = execute_sql(db_path, sql)

                if pred_result["success"]:
                    break  # SQL válido, salir del retry

                last_error = pred_result["error"]
                attempts += 1

            except Exception as e:
                last_error = str(e)
                attempts += 1

        # 6. Evaluar
        ex_correct, ex_detail = execution_accuracy(pred_result, gold_result)
        ves = valid_efficiency_score(
            gold_result["execution_time_ms"],
            pred_result["execution_time_ms"],
            ex_correct,
        )

        if ex_correct:
            correct_count += 1

        results.append({
            "question_id": item["question_id"],
            "db_id": db_id,
            "category": item.get("category", ""),
            "difficulty": item.get("difficulty", ""),
            "gold_sql": item["SQL"],
            "predicted_sql": sql,
            "raw_llm_output": raw_sql if 'raw_sql' in dir() else "",
            "ex": ex_correct,
            "ex_detail": ex_detail,
            "ves": ves,
            "llm_time_ms": round(llm_time, 2) if 'llm_time' in dir() else 0,
            "rag_articles_found": bool(rag_context),
            "retry_count": attempts,
            "gold_execution": gold_result,
            "pred_execution": pred_result,
        })

        elapsed = time.perf_counter() - eval_start
        status = "OK" if ex_correct else "ER"
        retry_info = f" (retries={attempts})" if attempts > 0 else ""
        sql_short = sql[:80].replace('\n', ' ') + ('...' if len(sql) > 80 else '')
        print(f"  [{idx:>4}/{total} | {_format_elapsed(elapsed):>8}] [{status}] "
              f"{item['question_id']}: EX={ex_correct}, VES={ves:.4f}, "
              f"LLM={llm_time:.0f}ms{retry_info}")
        print(f"         SQL: {sql_short}")

    total_elapsed = time.perf_counter() - eval_start
    http_client.close()
    print(f"\n  {'='*50}")
    print(f"  Resumen: {total} preguntas en {_format_elapsed(total_elapsed)} | "
          f"EX parcial={correct_count/max(total,1):.2%}")
    return results


def compute_metrics(results: list[dict]) -> dict:
    """
    Computa métricas globales a partir de los resultados individuales.
    """
    total = len(results)
    valid = [r for r in results if "error" not in r or not r.get("error")]
    correct = sum(1 for r in results if r.get("ex", False))

    ex = correct / max(total, 1)
    ves_values = [r.get("ves", 0) for r in valid]
    ves = sum(ves_values) / max(len(ves_values), 1)

    # Por dificultad
    by_difficulty = {}
    for r in results:
        diff = r.get("difficulty", "unknown")
        by_difficulty.setdefault(diff, {"total": 0, "correct": 0, "ves_sum": 0.0})
        by_difficulty[diff]["total"] += 1
        if r.get("ex", False):
            by_difficulty[diff]["correct"] += 1
        by_difficulty[diff]["ves_sum"] += r.get("ves", 0)

    diff_metrics = {}
    for diff, d in by_difficulty.items():
        diff_metrics[diff] = {
            "ex": d["correct"] / max(d["total"], 1),
            "ves": d["ves_sum"] / max(d["total"], 1),
            "total": d["total"],
        }

    # Por categoría
    by_category = {}
    for r in results:
        cat = r.get("category", "unknown")
        by_category.setdefault(cat, {"total": 0, "correct": 0, "ves_sum": 0.0})
        by_category[cat]["total"] += 1
        if r.get("ex", False):
            by_category[cat]["correct"] += 1
        by_category[cat]["ves_sum"] += r.get("ves", 0)

    cat_metrics = {}
    for cat, d in by_category.items():
        cat_metrics[cat] = {
            "ex": d["correct"] / max(d["total"], 1),
            "ves": d["ves_sum"] / max(d["total"], 1),
            "total": d["total"],
        }

    return {
        "total_questions": total,
        "execution_accuracy": round(ex, 4),
        "valid_efficiency_score": round(ves, 4),
        "by_difficulty": diff_metrics,
        "by_category": cat_metrics,
    }


def print_report(metrics: dict, title: str = "REPORTE"):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")
    print(f"  Total preguntas:        {metrics['total_questions']}")
    print(f"  Execution Accuracy (EX): {metrics['execution_accuracy']:.2%}")
    print(f"  Valid Efficiency (VES):  {metrics['valid_efficiency_score']:.4f}")
    print()
    print(f"  Por dificultad:")
    for diff in ["simple", "medium", "hard"]:
        d = metrics["by_difficulty"].get(diff)
        if d:
            print(f"    {diff:8s}: EX={d['ex']:.2%}, "
                  f"VES={d['ves']:.4f}, n={d['total']}")
    print()
    print(f"  Por categoría:")
    for cat, d in sorted(metrics["by_category"].items()):
        print(f"    {cat:20s}: EX={d['ex']:.2%}, "
              f"VES={d['ves']:.4f}, n={d['total']}")


# ────────────────────────────────────────────────────────────
# Main
# ────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="BIRD-style evaluation")
    parser.add_argument(
        "--mode",
        choices=["gold", "zero-shot", "rag"],
        required=True,
        help="Modo de evaluación",
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default="bird_evaluation/dev.json",
        help="Archivo JSON del dataset",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="bird_evaluation/results.json",
        help="Archivo de salida para resultados",
    )
    parser.add_argument("--model", type=str, default="glm4:9b")
    parser.add_argument("--ollama-url", type=str, default="http://localhost:11434")
    args = parser.parse_args()

    # Cargar dataset
    dataset_path = Path(args.dataset)
    with open(dataset_path, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    print(f"Dataset: {dataset_path} ({len(dataset)} preguntas)\n")

    # Evaluar
    if args.mode == "gold":
        print("Modo: Validación gold SQLs\n")
        results = evaluate_gold(dataset)
        title = "VALIDACIÓN GOLD SQLs"
    elif args.mode == "zero-shot":
        print(f"Modo: Zero-shot con Ollama ({args.model})\n")
        results = evaluate_zero_shot_ollama(
            dataset,
            base_url=args.ollama_url,
            model=args.model,
        )
        title = f"ZERO-SHOT ({args.model})"
    elif args.mode == "rag":
        print(f"Modo: Sistema RAG ({args.model})\n")
        results = evaluate_rag_system(
            dataset,
            base_url=args.ollama_url,
            model=args.model,
        )
        title = f"SISTEMA RAG ({args.model})"

    # Guardar resultados individuales
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump({
            "mode": args.mode,
            "dataset": args.dataset,
            "results": results,
        }, f, indent=2, ensure_ascii=False)

    # Computar y mostrar métricas
    metrics = compute_metrics(results)
    print_report(metrics, title)

    # Guardar métricas
    metrics_path = output_path.with_name("metrics.json")
    with open(metrics_path, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2, ensure_ascii=False)

    print(f"\n  Resultados guardados en: {output_path}")
    print(f"  Métricas guardadas en:   {metrics_path}")


if __name__ == "__main__":
    main()
