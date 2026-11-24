"""Agrega os resultados do experimento e gera tabelas (Markdown) e gráficos (PNG).

Uso: python experiments/analyze.py experiments/results/*.json --out docs/img
Requer matplotlib (pip install matplotlib).
"""

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path


def load(paths):
    runs = []
    for path in paths:
        runs.extend(json.loads(Path(path).read_text()))
    return runs


def aggregate(runs):
    groups = defaultdict(list)
    for run in runs:
        groups[(run["label"], run["rate_target"])].append(run)
    rows = []
    for (label, rate), items in sorted(groups.items()):
        def mean(get):
            values = [get(item) for item in items if get(item) is not None]
            return statistics.fmean(values) if values else None

        def spread(get):
            values = [get(item) for item in items if get(item) is not None]
            return (min(values), max(values)) if values else (None, None)

        rows.append({
            "label": label, "rate": rate, "runs": len(items),
            "messages": sum(item["outcomes"]["accepted"] for item in items),
            "without_outcome": sum(item["outcomes"]["without_outcome"] for item in items),
            "extra_outcomes": sum(item["duplicates"]["extra_outcomes"] for item in items),
            "extra_replies": sum(item["duplicates"]["extra_replies"] for item in items),
            "rate_achieved": mean(lambda r: r["rate_achieved"]),
            "completed_per_s": mean(lambda r: r["throughput"]["completed_per_second"]),
            "p50": mean(lambda r: r["latency_ms"].get("p50")),
            "p95": mean(lambda r: r["latency_ms"].get("p95")),
            "p95_range": spread(lambda r: r["latency_ms"].get("p95")),
            "p99": mean(lambda r: r["latency_ms"].get("p99")),
            "max": max(item["latency_ms"].get("max") or 0 for item in items),
            "retried_webhooks": sum(item["webhooks"]["retried_events"] for item in items),
            "broker_503": sum(item["broker"]["delta"].get("webhooks_injected_503", 0) for item in items),
            "dup_published": sum(item["broker"]["delta"].get("duplicates_published", 0) for item in items),
            "dup_actions": sum(item["broker"]["delta"].get("actions_duplicate_injected", 0) for item in items),
            "handoffs": sum(item["handoff"]["assistant_handoffs"] for item in items),
            "handoffs_complete": sum(item["handoff"]["complete"] for item in items),
        })
    return rows


def confusion(runs, subset):
    total = defaultdict(int)
    errors = set()
    for run in runs:
        for key in ("tp", "fp", "fn", "tn"):
            total[key] += run["handoff"][f"decision_{subset}"][key]
        if subset == "holdout":
            errors.update(run["handoff"]["holdout_errors"])
    tp, fp, fn, tn = total["tp"], total["fp"], total["fn"], total["tn"]
    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "accuracy": (tp + tn) / (tp + fp + fn + tn) if tp + fp + fn + tn else None,
        "errors": sorted(errors),
    }


def fmt(value, digits=0):
    if value is None:
        return "—"
    return f"{value:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def markdown(rows):
    lines = [
        "| Cenário | Taxa alvo (msg/s) | Execuções | Mensagens | Sem desfecho | Duplicatas | Vazão concluída (msg/s) | p50 (ms) | p95 (ms) [mín–máx] | p99 (ms) | Máx. (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        low, high = row["p95_range"]
        lines.append(
            f"| {row['label']} | {fmt(row['rate'])} | {row['runs']} | {row['messages']} | {row['without_outcome']} | "
            f"{row['extra_outcomes'] + row['extra_replies']} | {fmt(row['completed_per_s'], 1)} | {fmt(row['p50'])} | "
            f"{fmt(row['p95'])} [{fmt(low)}–{fmt(high)}] | {fmt(row['p99'])} | {fmt(row['max'])} |"
        )
    return "\n".join(lines)


def plot(rows, out):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out.mkdir(parents=True, exist_ok=True)
    colors = {"baseline": "#1f6f4a", "falhas20-v1": "#d9a066", "falhas20": "#c2611f"}
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), dpi=150)
    for label in sorted({row["label"] for row in rows if not row["label"].startswith("queda")}):
        data = [row for row in rows if row["label"] == label]
        rates = [row["rate"] for row in data]
        color = colors.get(label)
        axes[0].plot(rates, [row["p50"] for row in data], marker="o", color=color, label=f"{label} · p50")
        axes[0].plot(rates, [row["p95"] for row in data], marker="s", linestyle="--", color=color, label=f"{label} · p95")
        axes[1].plot(rates, [row["completed_per_s"] for row in data], marker="o", color=color, label=label)
    axes[0].set_yscale("log")
    axes[0].set_xlabel("Taxa de chegada alvo (mensagens/s)")
    axes[0].set_ylabel("Latência ponta a ponta (ms, escala log)")
    axes[0].axvline(17, color="#888", linewidth=1, linestyle=":")
    axes[0].text(18.5, 3000, "pico de\nreferência\n≈17 msg/s", fontsize=7, color="#555")
    axes[0].legend(fontsize=7)
    axes[0].grid(alpha=0.25)
    max_rate = max(row["rate"] for row in rows)
    axes[1].plot([0, max_rate], [0, max_rate], color="#aaa", linewidth=1, linestyle=":", label="ideal (vazão = chegada)")
    axes[1].set_xlabel("Taxa de chegada alvo (mensagens/s)")
    axes[1].set_ylabel("Vazão concluída (mensagens/s)")
    axes[1].legend(fontsize=7)
    axes[1].grid(alpha=0.25)
    fig.suptitle("Pipeline canal → help desk → webhook → broker → agente → API (2 vCPU, dados sintéticos)", fontsize=9)
    fig.tight_layout()
    fig.savefig(out / "latencia_vazao.png")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+")
    parser.add_argument("--out", default="docs/img")
    args = parser.parse_args()
    runs = load(args.files)
    rows = aggregate(runs)
    print(markdown(rows))
    for subset in ("design", "holdout", "all"):
        result = confusion([run for run in runs if run["label"] == "baseline"] or runs, subset)
        print(f"\nDecisão de escalar ({subset}): {json.dumps(result, ensure_ascii=False)}")
    try:
        plot(rows, Path(args.out))
        print(f"\nGráfico salvo em {args.out}/latencia_vazao.png")
    except ImportError:
        print("\nmatplotlib não instalado; gráficos não gerados.")


if __name__ == "__main__":
    main()
