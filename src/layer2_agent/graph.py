"""
graph.py — Grafo LangGraph que orquesta el flujo completo
==========================================================
Define el grafo de estados del agente RAG Text-to-SQL.

Flujo:
  SchemaContext → intent_classifier → [sql|rag|hybrid]
    → sql_generator → sql_validator → [error? → refiner (3x)] 
    → answer_synthesizer → respuesta

Autor: Daniel Camilo Blanco Galán — Universidad Nacional de Colombia
"""

import os
from dataclasses import dataclass, field
from typing import Literal

from dotenv import load_dotenv
from langgraph.graph import StateGraph, END

from src.layer1_schema.models import SchemaContext
from src.layer1_schema.schema_linker import link_schema
from src.layer2_agent.intent_classifier import classify_intent
from src.layer2_agent.sql_generator import generate_sql
from src.layer2_agent.sql_validator import execute_sql, SQLResult
from src.layer2_agent.refiner import refine_sql
from src.layer2_agent.answer_synthesizer import synthesize_answer

load_dotenv()

SQL_MAX_RETRIES = int(os.getenv("SQL_MAX_RETRIES", "3"))


# ── Estado del grafo ──────────────────────────────────────────────────────────

@dataclass
class AgentState:
    """Estado que se pasa entre nodos del grafo."""
    # Entrada
    user_query: str = ""

    # Capa 1
    schema_context: SchemaContext | None = None

    # Capa 2
    intent: str = ""               # sql / rag / hybrid
    generated_sql: str = ""
    sql_result: SQLResult | None = None
    retry_count: int = 0
    rag_results: list[str] = field(default_factory=list)

    # Salida
    answer: str = ""
    sql_visible: str = ""          # SQL para mostrar al usuario
    success: bool = False


# ── Nodos del grafo ───────────────────────────────────────────────────────────

def node_schema_linking(state: dict) -> dict:
    """Nodo 1: ejecuta la Capa 1 completa."""
    query = state["user_query"]
    ctx = link_schema(query)
    state["schema_context"] = ctx
    state["intent"] = ctx.query_type
    return state


def node_classify_intent(state: dict) -> dict:
    ctx = state["schema_context"]
    intent = classify_intent(ctx)
    state["intent"] = intent
    return state

def node_generate_sql(state: dict) -> dict:
    ctx = state["schema_context"]
    sql = generate_sql(ctx)
    state["generated_sql"] = sql
    return state

def node_validate_sql(state: dict) -> dict:
    sql = state["generated_sql"]
    result = execute_sql(sql)
    state["sql_result"] = result
    state["sql_visible"] = result.query
    return state

def node_refine_sql(state: dict) -> dict:
    ctx = state["schema_context"]
    result = state["sql_result"]
    refined = refine_sql(ctx, result.query, result.error)
    state["generated_sql"] = refined
    state["retry_count"] = state.get("retry_count", 0) + 1
    return state

def node_synthesize(state: dict) -> dict:
    ctx = state["schema_context"]
    result = state["sql_result"]
    answer = synthesize_answer(ctx, result)
    state["answer"] = answer
    state["success"] = result.success if result else False
    return state

def node_rag_search(state: dict) -> dict:
    """Nodo RAG: búsqueda semántica sobre abstracts."""
    from src.layer3_rag.retriever import search_articles, format_rag_context

    ctx = state["schema_context"]
    rag_result = search_articles(ctx.query, top_k=5)

    if rag_result.success:
        context_text = format_rag_context(rag_result)
        # Usar el LLM para sintetizar la respuesta con el contexto RAG
        from langchain_ollama import ChatOllama
        llm = ChatOllama(
            base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
            model=os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b"),
            temperature=0.3,
        )
        response = llm.invoke([
            {"role": "system", "content": "Eres un experto en bibliometria. Responde en espanol, citando los articulos encontrados con titulo, ano y revista. Se conciso."},
            {"role": "user", "content": f"PREGUNTA: {ctx.query}\n\nARTICULOS ENCONTRADOS:\n{context_text}\n\nRESPUESTA:"},
        ])
        state["answer"] = response.content.strip()
        state["rag_results"] = [a.get("title", "") for a in rag_result.articles]
        state["success"] = True
    else:
        state["answer"] = f"Error en busqueda semantica: {rag_result.error}"
        state["success"] = False

    return state

# ── Funciones de routing ──────────────────────────────────────────────────────

def route_by_intent(state: dict) -> str:
    """Decide el camino según la intención clasificada."""
    intent = state.get("intent", "sql")
    if intent == "rag":
        return "rag"
    # sql y hybrid pasan por generación SQL
    return "sql"


def route_after_validation(state: dict) -> str:
    """Decide si el SQL fue exitoso o necesita refinamiento."""
    result = state.get("sql_result")
    retry = state.get("retry_count", 0)

    if result and result.success:
        return "success"
    if retry >= SQL_MAX_RETRIES:
        return "max_retries"
    return "refine"


# ── Construcción del grafo ────────────────────────────────────────────────────

def build_graph() -> StateGraph:
    """
    Construye el grafo LangGraph del agente.

    Flujo:
    schema_linking → classify_intent → [sql: generate → validate → [refine] → synthesize]
                                       [rag: rag_search]
    """
    graph = StateGraph(dict)

    # Agregar nodos
    graph.add_node("schema_linking",   node_schema_linking)
    graph.add_node("classify_intent",  node_classify_intent)
    graph.add_node("generate_sql",     node_generate_sql)
    graph.add_node("validate_sql",     node_validate_sql)
    graph.add_node("refine_sql",       node_refine_sql)
    graph.add_node("synthesize",       node_synthesize)
    graph.add_node("rag_search",       node_rag_search)

    # Flujo principal
    graph.set_entry_point("schema_linking")
    graph.add_edge("schema_linking", "classify_intent")

    # Router por intención
    graph.add_conditional_edges(
        "classify_intent",
        route_by_intent,
        {
            "sql": "generate_sql",
            "rag": "rag_search",
        }
    )

    # Flujo SQL
    graph.add_edge("generate_sql", "validate_sql")

    # Después de validar: éxito, refinar o rendirse
    graph.add_conditional_edges(
        "validate_sql",
        route_after_validation,
        {
            "success":     "synthesize",
            "refine":      "refine_sql",
            "max_retries": "synthesize",
        }
    )

    # Refinar vuelve a validar
    graph.add_edge("refine_sql", "validate_sql")

    # Nodos finales
    graph.add_edge("synthesize",  END)
    graph.add_edge("rag_search",  END)

    return graph


def run_agent(query: str) -> dict:
    """
    Ejecuta el agente completo para una query.

    Parámetros
    ----------
    query : str
        Pregunta del usuario en español.

    Retorna
    -------
    dict
        Estado final con answer, sql_visible, success, etc.
    """
    graph = build_graph()
    app = graph.compile()

    initial_state = {
        "user_query": query,
        "schema_context": None,
        "intent": "",
        "generated_sql": "",
        "sql_result": None,
        "retry_count": 0,
        "rag_results": [],
        "answer": "",
        "sql_visible": "",
        "success": False,
    }

    final_state = app.invoke(initial_state)
    return final_state


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Ejecutar el agente RAG Text-to-SQL completo")
    parser.add_argument("--query", "-q", type=str, required=True)
    args = parser.parse_args()

    print(f"\n{'='*60}")
    print(f"  AGENTE RAG TEXT-TO-SQL")
    print(f"  Query: '{args.query}'")
    print(f"{'='*60}\n")

    result = run_agent(args.query)

    print(f"\n{'='*60}")
    print(f"  RESULTADO")
    print(f"{'='*60}")
    print(f"\n  Éxito:  {result.get('success', False)}")
    print(f"  Canal:  {result.get('intent', 'N/A')}")

    if result.get("sql_visible"):
        print(f"\n  SQL ejecutado:")
        print(f"  {result['sql_visible']}")

    print(f"\n  Respuesta:")
    print(f"  {result.get('answer', 'Sin respuesta')}")
    print(f"\n{'='*60}")
