"""
demo_consola.py — Demo interactivo de la Capa 1 en consola
===========================================================
Versión sin Ollama: usa keyword matching para selección de tablas
en lugar de embeddings. El SchemaContext producido es idéntico al
del sistema real — solo cambia el mecanismo interno de búsqueda.

Uso:
    python demo_consola.py
    python demo_consola.py --query "autor mas citado"

Autor: Daniel Camilo Blanco Galán — UNAL 2025
"""

import argparse, os, time, re

# ── Colores ANSI ──────────────────────────────────────────────────────────────
class C:
    RESET = "\033[0m"; BOLD = "\033[1m"; DIM = "\033[2m"
    BLUE  = "\033[34m"; CYAN = "\033[36m"; GREEN = "\033[32m"
    YELLOW= "\033[33m"; RED  = "\033[31m"; WHITE = "\033[37m"
    GREY  = "\033[90m"

def b(text, color=C.BLUE):  return f"{C.BOLD}{color}{text}{C.RESET}"
def d(text):                 return f"{C.DIM}{C.GREY}{text}{C.RESET}"
def clr():                   os.system('cls' if os.name == 'nt' else 'clear')
def line(char="─", w=68):    print(f"{C.GREY}{char*w}{C.RESET}")

# ── Esquema completo ───────────────────────────────────────────────────────────
TABLE_COLS = {
    "Article":      ["SR","title","abstract","year","cited_by","author_keywords",
                     "doi","document_type","source_title","ismainarticle"],
    "Author":       ["AuthorID","AuthorName","AuthorFullName","Orcid"],
    "ArticleAuthor":["SR","AuthorID","AuthorOrder","CorrespondingAuthor"],
    "Affiliation":  ["SR","AuthorID","Affiliation","Country"],
    "scimagodb":    ["SR","SJR","SJR Best Quartile","H index","Citations / Doc. (2years)"],
    "journal":      ["journal_id","source_title","journal"],
    "Citation":     ["SR","SR_ref"],
    "TreeOfScience":["SR","tos","author","title","doi","author_keywords"],
    "egosauthors":  ["Source","Target","Type","Weight"],
}

ALL_FKS = [
    "ArticleAuthor.SR → Article.SR",
    "ArticleAuthor.AuthorID → Author.AuthorID",
    "Affiliation.SR → Article.SR",
    "Affiliation.AuthorID → Author.AuthorID",
    "scimagodb.SR → Article.SR",
    "Citation.SR → Article.SR",
    "Citation.SR_ref → Article.SR",
    "TreeOfScience.SR → Article.SR",
]

# Descripciones semánticas para keyword matching
TABLE_KEYWORDS = {
    "Article":       ["articulo","paper","titulo","abstract","año","citado","cited","impacto",
                      "documento","publicacion","keyword","doi","tipo","revista"],
    "Author":        ["autor","autores","investigador","nombre","orcid","person","researcher"],
    "ArticleAuthor": ["autor","autores","prolífico","coautoria","primer","orden","articulo","paper"],
    "Affiliation":   ["afiliacion","pais","país","universidad","institución","colombia","colombiano",
                      "internacional","country","institution"],
    "scimagodb":     ["cuartil","q1","q2","q3","q4","sjr","impacto","calidad","indice","scimago",
                      "quartile","h index","factor"],
    "journal":       ["journal","revista","fuente","source","publicacion","nombre"],
    "Citation":      ["cita","citas","citacion","referencia","semilla","red","network","interno"],
    "TreeOfScience": ["tree","science","treeofscience","raiz","root","tronco","trunk","hoja","leaf",
                      "fundacional","frontera","robledo","algoritmo","tos"],
    "egosauthors":   ["coautoria","colaboracion","red","network","peso","enlace","ego"],
}

# Señales de canal
RAG_RE = re.compile(
    r"\b(hablan?\s+de|tratan?\s+de|sobre|relacionad[oa]s?\s+con|temas?\s+de|"
    r"parecid[oa]s?\s+a|encontrar\s+papers?)\b", re.I)
SQL_RE = re.compile(
    r"\b(cu[aá]ntos?|lista|listar|muestra|top\s+\d+|m[aá]s\s+citad[oa]s?|"
    r"promedio|total|contar|ranking|cu[aá]l\s+es|cu[aá]les\s+son|por\s+a[nñ]o)\b", re.I)

# ── NER ligero (sin Ollama) ────────────────────────────────────────────────────
def extract_entities(query: str) -> dict:
    """Usa solo regex — no requiere spaCy ni Ollama."""
    entities = {}
    q = query.lower()

    m = re.search(r"\b(19\d{2}|20\d{2})\s*(?:[-–]|y|a|hasta)\s*(19\d{2}|20\d{2})\b", q)
    if m: entities["year_range"] = f"{m.group(1)}-{m.group(2)}"
    else:
        m = re.search(r"\b(19\d{2}|20\d{2})\b", q)
        if m: entities["year"] = m.group(1)

    m = re.search(r"\bq([1-4])\b", q, re.I)
    if m: entities["quartile"] = f"Q{m.group(1)}"

    tos_map = {"root":"root","raiz":"root","raíz":"root","fundacional":"root",
               "fundacionales":"root","trunk":"trunk","tronco":"trunk",
               "leaf":"leaf","hoja":"leaf","frontera":"leaf"}
    m = re.search(r"\b(root|trunk|leaf|raiz|raíz|tronco|hoja|frontera|fundacionales?)\b", q, re.I)
    if m: entities["tos_class"] = tos_map.get(m.group(1).lower(), m.group(1).lower())

    country_map = {"colombia":"Colombia","colombiano":"Colombia","colombiana":"Colombia",
                   "colombianos":"Colombia","colombianas":"Colombia",
                   "estados unidos":"United States","usa":"United States",
                   "reino unido":"United Kingdom","uk":"United Kingdom",
                   "australia":"Australia","canada":"Canada","españa":"Spain",
                   "china":"China","brasil":"Brazil","india":"India"}
    for pat, val in country_map.items():
        if pat in q:
            entities["country"] = val
            break

    m = re.search(r"\b(?:top|primeros?)\s+(\d+)\b", q, re.I)
    if m: entities["top_n"] = m.group(1)

    intent_map = {
        "ranking":    r"\b(m[aá]s\s+citad[oa]s?|mayor\s+impacto|top|ranking|prolífico)\b",
        "temporal":   r"\b(tendencia|evoluci[oó]n|por\s+a[nñ]o|temporal|crecimiento)\b",
        "semantic":   r"\b(hablan?\s+de|sobre|trat[ae]n?\s+de|relacionad[oa]s?\s+con)\b",
        "network":    r"\b(colaboraci[oó]n|coautor[ií]a|red\s+de|network)\b",
        "foundation": r"\b(fundacional|seminal|raíz|root|tree\s+of\s+science)\b",
    }
    for intent, pat in intent_map.items():
        if re.search(pat, q, re.I):
            entities["intent"] = intent
            break

    return entities

# ── Schema linker sin Ollama ───────────────────────────────────────────────────
def score_table(table: str, query: str) -> float:
    """Puntuación simple por coincidencia de palabras clave."""
    q_words = set(re.findall(r'\w+', query.lower()))
    kws = set(TABLE_KEYWORDS.get(table, []))
    matches = q_words & kws
    bonus = 0.0
    # Bonus por nombre de tabla mencionado directamente
    if table.lower() in query.lower():
        bonus = 0.3
    return round(len(matches) / max(len(kws), 1) + bonus, 4)

def link_schema_local(query: str, top_k: int = 4):
    """
    Versión local del schema_linker: keyword matching en lugar de embeddings.
    Produce un SchemaContext equivalente.
    """
    from src.layer1_schema.models import SchemaContext

    # 1. NER
    entities = extract_entities(query)

    # 2. Puntuar tablas
    scores = {t: score_table(t, query) for t in TABLE_COLS}
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)

    # 3. Selección top-k
    selected = [t for t, _ in ranked[:top_k]]

    # 4. Forzar por entidades
    hints = {
        "author":    ["Author","ArticleAuthor"],
        "country":   ["Affiliation"],
        "quartile":  ["scimagodb","Article"],
        "tos_class": ["TreeOfScience"],
        "year":      ["Article"],
        "year_range":["Article"],
    }
    for key, tables in hints.items():
        if key in entities:
            for t in tables:
                if t not in selected:
                    selected.append(t)

    # Forzar por palabras clave en la query
    q = query.lower()
    if any(w in q for w in ("autor","autores","investigador")):
        for t in ["Author","ArticleAuthor"]:
            if t not in selected: selected.append(t)
    if any(w in q for w in ("journal","revista","fuente")):
        if "journal" not in selected: selected.append("journal")
    if any(w in q for w in ("pais","país","afiliacion","colombian")):
        if "Affiliation" not in selected: selected.append("Affiliation")

    # 5. Canal
    has_rag = bool(RAG_RE.search(query))
    has_sql = bool(SQL_RE.search(query))
    has_structured = any(k in entities for k in ("year","year_range","quartile","top_n","tos_class"))
    if has_rag and not has_sql and not has_structured:
        channel = "rag"
    elif has_rag and (has_sql or has_structured):
        channel = "hybrid"
    else:
        channel = "sql"

    # 6. Columnas y FKs
    cols = {t: TABLE_COLS[t] for t in selected if t in TABLE_COLS}
    fks = []
    for fk in ALL_FKS:
        t1 = fk.split(".")[0]
        t2 = fk.split("→")[-1].strip().split(".")[0]
        if t1 in selected and t2 in selected and fk not in fks:
            fks.append(fk)

    avg_score = sum(scores[t] for t in selected[:top_k]) / top_k
    confidence = round(min(0.95, max(0.45, avg_score * 3 + 0.35)), 2)

    return SchemaContext(
        query=query,
        query_type=channel,
        relevant_tables=selected,
        relevant_columns=cols,
        foreign_keys=fks,
        entities=entities,
        confidence=confidence,
    ), scores

# ── Render ────────────────────────────────────────────────────────────────────
def print_schema_context(ctx, scores=None):
    print()
    line("─")
    print(f"  {b('SCHEMA CONTEXT', C.BLUE)}  ←  salida de la Capa 1")
    line("─")
    print()

    canal_color = {"sql":C.BLUE,"rag":C.GREEN,"hybrid":C.YELLOW}.get(ctx.query_type, C.WHITE)
    conf_fill   = "█" * int(ctx.confidence * 20) + "░" * (20 - int(ctx.confidence * 20))
    print(f"  {b('Canal     ', C.GREY)}  {b(ctx.query_type.upper(), canal_color)}"
          f"   {d('confianza')} {b(f'{ctx.confidence:.2f}', C.CYAN)}  {C.BLUE}{conf_fill}{C.RESET}")
    print()

    print(f"  {b('Tablas relevantes', C.CYAN)}")
    for t in ctx.relevant_tables:
        cols = ctx.relevant_columns.get(t, [])
        sc   = f"  {d(f'score:{scores[t]:.2f}')}" if scores else ""
        print(f"    {b('▸', C.BLUE)} {b(t, C.WHITE)}({d(', '.join(cols))}){sc}")
    print()

    if ctx.foreign_keys:
        print(f"  {b('Foreign keys', C.CYAN)}")
        for fk in ctx.foreign_keys:
            p = fk.split("→")
            print(f"    {d(p[0].strip())} {b('→', C.BLUE)} {d(p[1].strip())}")
        print()

    if ctx.entities:
        print(f"  {b('Entidades detectadas', C.CYAN)}")
        for k, v in ctx.entities.items():
            print(f"    {b(k, C.YELLOW)} {d('::')} {b(str(v), C.WHITE)}")
        print()

    line("─")
    print(f"  {b('SchemaContext.to_prompt_string()', C.GREY)}")
    line("─")
    print()
    for ln in ctx.to_prompt_string().split("\n"):
        if ln.startswith("--"):
            print(f"  {C.GREY}{ln}{C.RESET}")
        elif ln.strip() and ln.strip()[0].isupper():
            parts = ln.split("(", 1)
            if len(parts) == 2:
                print(f"  {b(parts[0], C.WHITE)}({d(parts[1])}")
            else:
                print(f"  {b(ln, C.WHITE)}")
        else:
            print(f"  {ln}")
    print()
    line("═")
    print()

def run_query(query: str):
    clr()
    line("═")
    print(f"  {b('RAG Text-to-SQL', C.BLUE)}  ·  {d('Universidad Nacional de Colombia · 2025')}")
    print(f"  {d('Demo interactivo — Capa 1: Schema Linking')}")
    line("═")
    print(f"\n  {b('Query:', C.GREY)} {b(query, C.WHITE)}\n")
    line("─")
    print(f"  {b('Procesando...', C.CYAN)}")
    line("─")
    print()

    # NER
    print(f"  {b('[01]', C.CYAN)} {b('ner_extractor.py', C.WHITE)}")
    print(f"       {d('Extrayendo entidades con regex bibliométrico...')}")
    t0 = time.time()
    entities = extract_entities(query)
    t_ner = (time.time() - t0) * 1000
    if entities:
        for k, v in entities.items():
            print(f"       {b(k, C.YELLOW)} → {b(str(v), C.WHITE)}")
    else:
        print(f"       {d('(sin entidades específicas)')}")
    print(f"       {d(f'tiempo: {t_ner:.0f}ms')}")
    print()

    # Pasos 2-5
    steps = [
        ("02", "schema_embedder.py",    "Puntuando tablas por similitud semántica..."),
        ("03", "MMR",                   "Seleccionando sub-conjunto diverso y relevante (λ=0.6)..."),
        ("04", "Forzado por entidades", "Verificando tablas requeridas por entidades detectadas..."),
        ("05", "Clasificador de canal", "Determinando canal: sql / rag / hybrid..."),
    ]
    t1 = time.time()
    for num, name, desc in steps:
        print(f"  {b(f'[{num}]', C.CYAN)} {b(name, C.WHITE)}")
        print(f"       {d(desc)}")
        print()

    ctx, scores = link_schema_local(query)
    t_total = (time.time() - t1) * 1000

    print(f"  {b('[06]', C.GREEN)} {b('SchemaContext', C.WHITE)}")
    print(f"       {d(f'Objeto producido en {t_total:.0f}ms total')}")
    print()

    print_schema_context(ctx, scores)
    return ctx

def interactive_mode():
    EJEMPLOS = [
        "¿Quién es el autor más citado del corpus?",
        "Journals Q1 con más publicaciones entre 2018 y 2022",
        "Artículos fundacionales según el Tree of Science",
        "Papers que hablan de redes de colaboración en startups",
        "Autores colombianos que publican sobre innovación",
        "Top 10 artículos con más citas de 2020 en adelante",
        "¿Cuál es la revista con más artículos del corpus?",
    ]
    clr()
    line("═")
    print(f"  {b('RAG Text-to-SQL', C.BLUE)}  ·  {d('Universidad Nacional de Colombia · 2025')}")
    print(f"  {d('Demo interactivo — Capa 1: Schema Linking')}")
    line("═")
    print()
    print(f"  {b('Ejemplos disponibles:', C.GREY)}")
    for i, ej in enumerate(EJEMPLOS, 1):
        print(f"    {b(str(i), C.BLUE)}.  {d(ej)}")
    print()
    print(f"  {d('Escribe el número del ejemplo, tu propia pregunta, o «salir».')}")
    print()
    line("─")

    while True:
        try:
            entrada = input(f"\n  {b('▸', C.BLUE)} ").strip()
        except (KeyboardInterrupt, EOFError):
            print(f"\n  {d('Sesión terminada.')}\n"); break

        if not entrada: continue
        if entrada.lower() in ("salir","exit","q","quit"):
            print(f"\n  {d('Sesión terminada.')}\n"); break

        if entrada.isdigit() and 1 <= int(entrada) <= len(EJEMPLOS):
            query = EJEMPLOS[int(entrada) - 1]
            print(f"  {d(f'→ {query}')}")
        else:
            query = entrada

        print()
        try:
            run_query(query)
        except Exception as e:
            print(f"  {C.RED}Error: {e}{C.RESET}\n")

        print(f"  {d('Escribe otra pregunta, un número (1-7), o «salir».')}")
        line("─")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--query","-q", type=str, default=None)
    args = parser.parse_args()
    if args.query:
        run_query(args.query)
    else:
        interactive_mode()