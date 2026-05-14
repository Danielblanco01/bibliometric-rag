"""
answer_synthesizer.py — Síntesis de respuesta en español
========================================================
Convierte los resultados crudos de SQL en una respuesta en
lenguaje natural en español, citando los datos concretos.

Autor: Daniel Camilo Blanco Galán — Universidad Nacional de Colombia
"""

import os

from dotenv import load_dotenv
from langchain_ollama import ChatOllama

from src.layer1_schema.models import SchemaContext
from src.layer2_agent.sql_validator import SQLResult

load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL    = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b")

SYNTH_SYSTEM_PROMPT = """Eres un asistente experto en bibliometría. Tu trabajo es responder
preguntas sobre un corpus académico de forma clara y concisa en español.

REGLAS:
1. Responde en español, de forma natural y directa.
2. Cita los datos concretos de los resultados (nombres, números, años).
3. Si hay un ranking, presenta los primeros resultados de forma legible.
4. No inventes datos — usa SOLO lo que aparece en los resultados.
5. Si los resultados están vacíos, dilo claramente.
6. Sé conciso — máximo 3-4 oraciones para respuestas simples.
7. Para rankings, usa formato de lista numerada."""

SYNTH_USER_TEMPLATE = """Responde esta pregunta usando los resultados de la consulta SQL.

PREGUNTA DEL USUARIO: {query}

SQL EJECUTADO:
{sql}

RESULTADOS ({row_count} filas):
{results}

RESPUESTA EN ESPAÑOL:"""


def _format_results(result: SQLResult, max_rows: int = 15) -> str:
    """Formatea los resultados SQL como texto tabular para el prompt."""
    if not result.rows:
        return "(sin resultados)"

    lines = []
    # Encabezado
    lines.append(" | ".join(result.columns))
    lines.append("-" * len(lines[0]))

    # Filas
    for row in result.rows[:max_rows]:
        values = [str(row.get(col, "")) for col in result.columns]
        lines.append(" | ".join(values))

    if result.row_count > max_rows:
        lines.append(f"... ({result.row_count - max_rows} filas más)")

    return "\n".join(lines)


def synthesize_answer(ctx: SchemaContext, result: SQLResult) -> str:
    """
    Genera una respuesta en español a partir de los resultados SQL.

    Parámetros
    ----------
    ctx : SchemaContext
        Contexto original con la query del usuario.
    result : SQLResult
        Resultado de la ejecución SQL.

    Retorna
    -------
    str
        Respuesta en lenguaje natural en español.
    """
    # Si el SQL falló, dar respuesta de error
    if not result.success:
        return (f"Lo siento, no pude obtener los resultados. "
                f"Hubo un error al consultar la base de datos: {result.error}")

    # Si no hay resultados
    if result.row_count == 0:
        return ("La consulta no retornó resultados. Esto puede significar que "
                "no hay datos que coincidan con los criterios de búsqueda en el corpus.")

    llm = ChatOllama(
        base_url=OLLAMA_BASE_URL,
        model=OLLAMA_MODEL,
        temperature=0.3,  # Un poco de variabilidad para respuestas naturales
    )

    results_text = _format_results(result)

    user_msg = SYNTH_USER_TEMPLATE.format(
        query=ctx.query,
        sql=result.query,
        row_count=result.row_count,
        results=results_text,
    )

    try:
        response = llm.invoke([
            {"role": "system", "content": SYNTH_SYSTEM_PROMPT},
            {"role": "user",   "content": user_msg},
        ])
        return response.content.strip()

    except Exception as e:
        # Fallback: respuesta básica sin LLM
        return (f"Se encontraron {result.row_count} resultados. "
                f"Columnas: {', '.join(result.columns)}. "
                f"Primer resultado: {result.rows[0] if result.rows else 'N/A'}")


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from src.layer1_schema.schema_linker import link_schema
    from src.layer2_agent.refiner import generate_and_validate

    import argparse
    parser = argparse.ArgumentParser(description="Pipeline completo: query → SQL → respuesta")
    parser.add_argument("--query", "-q", type=str, required=True)
    args = parser.parse_args()

    print(f"\n  Query: '{args.query}'\n")

    # Paso 1
    print("  [1] Schema linking...")
    ctx = link_schema(args.query)
    print(f"      Canal: {ctx.query_type} | Tablas: {ctx.relevant_tables}")

    # Paso 2
    print("  [2] Generando y validando SQL...")
    result = generate_and_validate(ctx)

    if result.success:
        print(f"      ✓ {result.row_count} filas en {result.execution_time_ms}ms")
        print(f"      SQL: {result.query}")
    else:
        print(f"      ✗ Error: {result.error}")

    # Paso 3
    print("  [3] Sintetizando respuesta...")
    answer = synthesize_answer(ctx, result)
    print(f"\n{'='*60}")
    print(f"  RESPUESTA:\n")
    print(f"  {answer}")
    print(f"\n{'='*60}")
