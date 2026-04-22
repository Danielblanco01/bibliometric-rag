"""
Test de integración de la Capa 1 completa.
Verifica que dado una query se produce un SchemaContext válido.
"""
import pytest
from src.layer1_schema.schema_linker import link_schema

CASOS = [
    {
        "query": "autor mas citado del corpus",
        "canal": "sql",
        "tablas": ["Author", "ArticleAuthor", "Article"],
    },
    {
        "query": "journals Q1 entre 2018 y 2022",
        "canal": "sql",
        "tablas": ["scimagodb", "Article"],
        "entidades": {"quartile": "Q1", "year_range": "2018-2022"},
    },
    {
        "query": "articulos fundacionales segun tree of science",
        "canal": "sql",
        "tablas": ["TreeOfScience"],
        "entidades": {"tos_class": "root"},
    },
    {
        "query": "papers que hablan de redes de colaboracion en startups",
        "canal": "rag",
        "tablas": ["Article"],
    },
    {
        "query": "autores colombianos que publican sobre innovacion",
        "canal": "rag",
        "tablas": ["Affiliation"],
        "entidades": {"country": "Colombia"},
    },
]

@pytest.mark.parametrize("caso", CASOS)
def test_schema_context(caso):
    ctx = link_schema(caso["query"])

    # Canal correcto
    assert ctx.query_type == caso["canal"], (
        f"Canal esperado '{caso['canal']}', obtenido '{ctx.query_type}'"
    )

    # Tablas clave presentes
    for tabla in caso["tablas"]:
        assert tabla in ctx.relevant_tables, (
            f"Tabla '{tabla}' no encontrada en {ctx.relevant_tables}"
        )

    # Entidades detectadas (si aplica)
    for k, v in caso.get("entidades", {}).items():
        assert ctx.entities.get(k) == v, (
            f"Entidad '{k}': esperado '{v}', obtenido '{ctx.entities.get(k)}'"
        )

    # Confianza razonable
    assert ctx.confidence > 0.3

    # Columnas definidas para cada tabla seleccionada
    for tabla in ctx.relevant_tables:
        assert tabla in ctx.relevant_columns
        assert len(ctx.relevant_columns[tabla]) > 0
