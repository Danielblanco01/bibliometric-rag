"""
sql_generator.py — Generación de SQL con LLM
=============================================
Recibe un SchemaContext de la Capa 1 y genera una consulta SQL
usando el LLM (Ollama) con un prompt especializado.

Autor: Daniel Camilo Blanco Galán — Universidad Nacional de Colombia
"""

import os
import re

from dotenv import load_dotenv
from langchain_ollama import ChatOllama

from src.layer1_schema.models import SchemaContext
from src.layer2_agent.sql_validator import SQLResult

load_dotenv()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL    = os.getenv("OLLAMA_MODEL", "glm4:9b")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.0"))

# ── Prompt template ───────────────────────────────────────────────────────────

SQL_SYSTEM_PROMPT = """Eres un experto en SQL que genera consultas para SQLite.
Tu trabajo es convertir preguntas en español sobre un corpus bibliométrico
en consultas SQL correctas y eficientes.

REGLAS ESTRICTAS:
1. Genera SOLO la consulta SQL, sin explicaciones, sin markdown, sin texto extra.
2. Usa SOLO las tablas y columnas que se te proporcionan — NO inventes columnas.
3. Usa JOINs basándote SOLO en las foreign keys proporcionadas.
4. Para texto, usa LIKE con % para búsquedas parciales.
5. Siempre incluye LIMIT si la pregunta pide "top", "más", "mejores" (default LIMIT 10).
6. cited_by puede ser TEXT — usa CAST(cited_by AS INTEGER) para ordenar numéricamente.
7. year puede ser TEXT — usa CAST(year AS INTEGER) para filtros numéricos.
8. Para conteos usa COUNT(1) o COUNT(*). Para contar artículos distintos usa COUNT(DISTINCT columna).
9. Si la pregunta pide un ranking, usa ORDER BY ... DESC.
10. Responde ÚNICAMENTE con el SQL, nada más."""

SQL_USER_TEMPLATE = """Genera la consulta SQL para responder esta pregunta:

PREGUNTA: {query}

ESQUEMA DISPONIBLE (usa SOLO estas tablas y columnas):
{schema}
{hints}
SQL:"""


def _build_schema_text(ctx: SchemaContext) -> str:
    """Construye el texto del esquema para el prompt del LLM."""
    lines = []
    for table in ctx.relevant_tables:
        cols = ctx.relevant_columns.get(table, [])
        lines.append(f"  {table}({', '.join(cols)})")

    if ctx.foreign_keys:
        lines.append("")
        lines.append("RELACIONES (para JOINs):")
        for fk in ctx.foreign_keys:
            lines.append(f"  {fk}")

    if ctx.entities:
        lines.append("")
        lines.append("ENTIDADES DETECTADAS (usar en filtros WHERE):")
        for k, v in ctx.entities.items():
            lines.append(f"  {k}: {v}")

    return "\n".join(lines)


def extract_sql_from_response(response: str) -> str:
    """Extrae el SQL de la respuesta del LLM, eliminando texto extra."""
    # Intentar extraer de bloque markdown
    match = re.search(r"```(?:sql)?\s*\n?(.*?)```", response, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()

    # Buscar la primera línea que parezca SQL
    lines = response.strip().split("\n")
    sql_lines = []
    capturing = False

    for line in lines:
        line_upper = line.strip().upper()
        if line_upper.startswith(("SELECT", "WITH")):
            capturing = True
        if capturing:
            sql_lines.append(line)
            if line.strip().endswith(";"):
                break

    if sql_lines:
        return "\n".join(sql_lines).strip()

    # Fallback: devolver todo limpio
    return response.strip()


def generate_sql(ctx: SchemaContext) -> str:
    """
    Genera una consulta SQL a partir del SchemaContext.

    Parámetros
    ----------
    ctx : SchemaContext
        Contexto producido por la Capa 1 con tablas, columnas, FKs y entidades.

    Retorna
    -------
    str
        Consulta SQL generada por el LLM.
    """
    from src.layer2_agent.answer_synthesizer import _format_history

    llm = ChatOllama(
        base_url=OLLAMA_BASE_URL,
        model=OLLAMA_MODEL,
        temperature=LLM_TEMPERATURE,
    )

    schema_text = _build_schema_text(ctx)

    hints = f"\n### PISTAS:\n{evidence}\n" if evidence else ""

    user_msg = _format_history(history)
    if feedback:
        user_msg += (
            f"IMPORTANTE: un intento previo NO respondió bien la pregunta. "
            f"Crítica: {feedback}. Genera una consulta SQL DISTINTA que la responda mejor.\n\n"
        )
    user_msg += SQL_USER_TEMPLATE.format(
        query=ctx.query,
        schema=schema_text,
        hints=hints,
    )

    response = llm.invoke([
        {"role": "system", "content": SQL_SYSTEM_PROMPT},
        {"role": "user",   "content": user_msg},
    ])

    sql = extract_sql_from_response(response.content)
    return sql


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from src.layer1_schema.schema_linker import link_schema

    import argparse
    parser = argparse.ArgumentParser(description="Generar SQL desde una query en español")
    parser.add_argument("--query", "-q", type=str, required=True)
    args = parser.parse_args()

    print(f"\n  Query: '{args.query}'\n")

    # Paso 1: Schema linking
    print("  [1] Schema linking...")
    ctx = link_schema(args.query)
    print(f"      Canal: {ctx.query_type} | Tablas: {ctx.relevant_tables}")

    # Paso 2: Generar SQL
    print("  [2] Generando SQL con LLM...")
    sql = generate_sql(ctx)
    print(f"\n  SQL generado:\n  {sql}\n")
