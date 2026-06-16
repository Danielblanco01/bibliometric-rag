"""
run_pipeline.py — Phase 5: Pipeline completo de evaluación
============================================================
Ejecuta el pipeline completo:
  1. Valida gold SQLs
  2. Ejecuta zero-shot con Ollama (si está disponible)
  3. Ejecuta sistema RAG actual (si está disponible)
  4. Genera reporte comparativo HTML

Uso:
    # Pipeline completo
    python evaluation/scripts/run_pipeline.py

    # Solo gold + zero-shot
    python evaluation/scripts/run_pipeline.py --skip-rag

    # Especificar dataset
    python evaluation/scripts/run_pipeline.py --dataset bird_evaluation/test.json
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

EVAL_SCRIPT = Path("evaluation/scripts/evaluate.py")
OUTPUT_DIR = Path("bird_evaluation")
# Usar el mismo intérprete con el que se lanza este script (portable entre máquinas)
PYTHON = sys.executable


def run_command(cmd: list[str], description: str) -> dict:
    """
    Ejecuta un comando y captura su salida.
    """
    print(f"\n{'='*60}")
    print(f"  {description}")
    print(f"{'='*60}\n")

    start = time.perf_counter()
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=OUTPUT_DIR.parent,  # raíz del proyecto
    )
    elapsed = time.perf_counter() - start

    stdout = result.stdout.strip()
    stderr = result.stderr.strip()

    if stdout:
        print(stdout)
    if stderr and result.returncode != 0:
        print(f"  STDERR: {stderr}", file=sys.stderr)

    return {
        "returncode": result.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "elapsed_s": round(elapsed, 2),
    }


def load_metrics(output_path: str) -> dict | None:
    path = Path(output_path)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def generate_html_report(metrics: dict[str, dict], output_path: Path):
    """
    Genera un reporte HTML comparativo entre métodos.
    """
    methods = list(metrics.keys())
    colors = {"gold": "#27ae60", "zero-shot": "#2980b9", "rag": "#e67e22"}

    # Prepara datos para gráficos
    diff_data = {}
    for method, m in metrics.items():
        for diff, d in m.get("by_difficulty", {}).items():
            diff_data.setdefault(diff, {})[method] = d["ex"]

    cat_data = {}
    for method, m in metrics.items():
        for cat, d in m.get("by_category", {}).items():
            cat_data.setdefault(cat, {})[method] = d["ex"]

    html_rows = []
    for method, m in metrics.items():
        color = colors.get(method, "#555")
        html_rows.append(f"""
        <tr>
            <td><span class="badge" style="background:{color}">{method}</span></td>
            <td>{m.get('execution_accuracy', 0):.2%}</td>
            <td>{m.get('valid_efficiency_score', 0):.4f}</td>
            <td>{m.get('total_questions', 0)}</td>
        </tr>""")

    # Filas por dificultad
    diff_rows = ""
    for diff in ["simple", "medium", "hard"]:
        diff_methods = diff_data.get(diff, {})
        if not diff_methods:
            continue
        cells = "".join(
            f'<td>{diff_methods.get(m, 0):.2%}</td>'
            for m in methods
        )
        diff_rows += f"<tr><td>{diff}</td>{cells}</tr>"

    # Filas por categoría
    cat_rows = ""
    for cat, method_data in sorted(cat_data.items()):
        cells = "".join(
            f'<td>{method_data.get(m, 0):.2%}</td>'
            for m in methods
        )
        cat_rows += f"<tr><td>{cat}</td>{cells}</tr>"

    method_headers = "".join(
        f"<th>{m}</th>" for m in methods
    )

    first_key = list(metrics.keys())[0] if metrics else ""
    total_q = metrics.get(first_key, {}).get("total_questions", 0)

    # Summary cards
    summary_cards = "\n".join(
        f'  <div class="card"><h3>{m}</h3>'
        f'<div class="value">{metrics[m].get("execution_accuracy", 0):.2%}</div>'
        f"<small>EX</small></div>"
        for m in methods
    )

    generated_time = time.strftime("%Y-%m-%d %H:%M")
    html_rows_str = "\n".join(html_rows)

    html = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<title>BIRD Evaluation Report -- Bibliometric RAG</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
         max-width: 1000px; margin: 0 auto; padding: 2rem; background: #f8f9fa; color: #333; }
  h1 { color: #2c3e50; border-bottom: 3px solid #2980b9; padding-bottom: .5rem; }
  h2 { color: #34495e; margin-top: 2rem; }
  table { width: 100%; border-collapse: collapse; margin: 1rem 0; background: white;
          border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,.1); }
  th, td { padding: .75rem 1rem; text-align: left; }
  th { background: #34495e; color: white; }
  tr:nth-child(even) { background: #f1f3f5; }
  tr:hover { background: #e9ecef; }
  .badge { display: inline-block; padding: .2rem .6rem; border-radius: 4px;
            color: white; font-size: .85rem; font-weight: 600; }
  .summary { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
             gap: 1rem; margin: 1rem 0; }
  .card { background: white; border-radius: 8px; padding: 1.5rem; text-align: center;
          box-shadow: 0 1px 3px rgba(0,0,0,.1); }
  .card h3 { margin: 0 0 .5rem; font-size: .9rem; color: #666; text-transform: uppercase; }
  .card .value { font-size: 2rem; font-weight: 700; color: #2c3e50; }
  footer { margin-top: 3rem; text-align: center; color: #999; font-size: .85rem; }
</style>
</head>
<body>

<h1>Evaluacion BIRD -- Bibliometric RAG</h1>
<p>Dataset: """ + str(total_q) + """ preguntas | Generado: """ + generated_time + """</p>

<h2>Resumen global</h2>
<div class="summary">
""" + summary_cards + """
</div>

<h2>Comparacion de metodos</h2>
<table>
  <thead>
    <tr>
      <th>Metodo</th>
      <th>EX (Accuracy)</th>
      <th>VES (Efficiency)</th>
      <th>Preguntas</th>
    </tr>
  </thead>
  <tbody>
""" + html_rows_str + """
  </tbody>
</table>

<h2>Por dificultad</h2>
<table>
  <thead>
    <tr>
      <th>Dificultad</th>
""" + method_headers + """
  </tr>
  </thead>
  <tbody>
""" + diff_rows + """
  </tbody>
</table>

<h2>Por categoria</h2>
<table>
  <thead>
    <tr>
      <th>Categoria</th>
""" + method_headers + """
  </tr>
  </thead>
  <tbody>
""" + cat_rows + """
  </tbody>
</table>

<footer>
  <p>Evaluacion estilo BIRD (BIg Bench for LaRge-scale Database Grounded Text-to-SQL)</p>
  <p>Universidad Nacional de Colombia -- Daniel Camilo Blanco Galan</p>
</footer>

</body>
</html>"""

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"  Reporte HTML generado: {output_path}")


def main():
    parser = argparse.ArgumentParser(description="Pipeline completo de evaluación")
    parser.add_argument(
        "--dataset",
        default="bird_evaluation/test.json",
        help="Dataset a evaluar (default: test.json)",
    )
    parser.add_argument("--skip-rag", action="store_true", help="Omitir evaluación RAG")
    parser.add_argument("--skip-zero-shot", action="store_true", help="Omitir zero-shot")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    dataset_name = dataset_path.stem
    print(f"Pipeline de evaluación BIRD")
    print(f"Dataset: {dataset_path}\n")

    all_metrics = {}

    # ── 1. Validación gold ────────────────────────────────────
    gold_output = OUTPUT_DIR / f"results_{dataset_name}_gold.json"
    run_command(
        [str(PYTHON), str(EVAL_SCRIPT),
         "--mode", "gold",
         "--dataset", str(dataset_path),
         "--output", str(gold_output)],
        "FASE 1: Validación gold SQLs",
    )
    m = load_metrics(gold_output.with_name("metrics.json"))
    if m:
        all_metrics["gold"] = m

    # ── 2. Zero-shot con Ollama ───────────────────────────────
    if not args.skip_zero_shot:
        zs_output = OUTPUT_DIR / f"results_{dataset_name}_zero-shot.json"
        run_command(
            [str(PYTHON), str(EVAL_SCRIPT),
             "--mode", "zero-shot",
             "--dataset", str(dataset_path),
             "--output", str(zs_output)],
            "FASE 2: Zero-shot con Ollama",
        )
        m = load_metrics(zs_output.with_name("metrics.json"))
        if m:
            all_metrics["zero-shot"] = m

    # ── 3. Sistema RAG ────────────────────────────────────────
    if not args.skip_rag:
        rag_output = OUTPUT_DIR / f"results_{dataset_name}_rag.json"
        run_command(
            [str(PYTHON), str(EVAL_SCRIPT),
             "--mode", "rag",
             "--dataset", str(dataset_path),
             "--output", str(rag_output)],
            "FASE 3: Sistema RAG actual",
        )
        m = load_metrics(rag_output.with_name("metrics.json"))
        if m:
            all_metrics["rag"] = m

    # ── 4. Reporte comparativo ────────────────────────────────
    if all_metrics:
        report_path = OUTPUT_DIR / f"report_{dataset_name}.html"
        generate_html_report(all_metrics, report_path)

        # Resumen en consola
        print(f"\n{'='*60}")
        print(f"  RESUMEN COMPARATIVO")
        print(f"{'='*60}")
        for method, m in all_metrics.items():
            print(f"  {method:12s}: EX={m['execution_accuracy']:.2%}, "
                  f"VES={m['valid_efficiency_score']:.4f}")
    else:
        print("  No se generaron métricas.")

    print(f"\n  Pipeline completado.")


if __name__ == "__main__":
    main()
