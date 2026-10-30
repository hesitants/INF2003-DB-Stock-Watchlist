"""Turn the latest benchmark results into charts for the report and slides.

Run after benchmark.py and/or benchmark_server.py:  python plot_benchmark.py
Reads the newest CSVs in benchmarking/ and saves PNG charts next to them.
Needs matplotlib:  pip install matplotlib
"""
import csv
import glob
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT_DIR = "benchmarking"
COLORS = {"PostgreSQL": "#2a78d6", "MongoDB": "#eb6834"}   # colorblind-safe pair
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e6e5e0"
BARS = [("PostgreSQL", "no index"), ("PostgreSQL", "with index"),
        ("MongoDB", "no index"), ("MongoDB", "with index")]


def latest(pattern):
  files = sorted(glob.glob(os.path.join(OUT_DIR, pattern)))
  return files[-1] if files else None


def load(path, column):
  data = {}
  with open(path) as f:
    for row in csv.DictReader(f):
      if row["test"].startswith("0."):
        continue
      try:
        value = float(row[column])
      except (TypeError, ValueError):
        value = None
      data.setdefault(row["test"], {})[(row["database"], row["index"])] = value
  return data


def chart(path, column, title, subtitle, out_name):
  data = load(path, column)
  fig, axes = plt.subplots(2, 2, figsize=(11, 7.5))
  fig.patch.set_facecolor("white")
  for ax, (test, values) in zip(axes.flat, data.items()):
    heights = [values.get(b) for b in BARS]
    top = max([h for h in heights if h is not None] or [1])
    for i, (db, idx) in enumerate(BARS):
      h = heights[i]
      if h is None:
        ax.text(i, top * 0.04, "n/a", ha="center", va="bottom", color=MUTED, fontsize=9)
        continue
      ax.bar(i, h, width=0.62, color=COLORS[db], edgecolor="white", linewidth=2,
             hatch="////" if idx == "no index" else None)
      label = f"{h:.2f}" if h < 10 else f"{h:,.0f}"
      ax.text(i, h + top * 0.02, label, ha="center", va="bottom", color=INK, fontsize=9)
    ax.set_title(test, loc="left", fontsize=11, color=INK, pad=8)
    ax.set_xticks(range(4))
    ax.set_xticklabels(["No index", "Index", "No index", "Index"], fontsize=9, color=MUTED)
    ax.set_ylim(0, top * 1.18)
    ax.set_ylabel("ms (lower is faster)", fontsize=9, color=MUTED)
    ax.tick_params(axis="y", labelsize=8, colors=MUTED, length=0)
    ax.tick_params(axis="x", length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
      ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)

  handles = [plt.Rectangle((0, 0), 1, 1, color=COLORS["PostgreSQL"]),
             plt.Rectangle((0, 0), 1, 1, color=COLORS["MongoDB"]),
             plt.Rectangle((0, 0), 1, 1, facecolor="white", edgecolor=MUTED, hatch="////")]
  fig.suptitle(title, x=0.02, y=0.975, ha="left", fontsize=14, color=INK)
  fig.text(0.02, 0.93, subtitle, fontsize=9, color=MUTED)
  fig.legend(handles, ["PostgreSQL", "MongoDB", "Hatched = no index"], loc="upper left",
             ncol=3, frameon=False, fontsize=9, bbox_to_anchor=(0.012, 0.915))
  fig.text(0.02, 0.012, f"Source: {os.path.basename(path)}", fontsize=8, color=MUTED)
  fig.tight_layout(rect=(0, 0.02, 1, 0.87), h_pad=2.5, w_pad=2.5)
  out = os.path.join(OUT_DIR, out_name)
  fig.savefig(out, dpi=200)
  plt.close(fig)
  print(f"✅ Saved {out}")


made = False
e2e = latest("benchmark_results_*.csv")
if e2e:
  chart(e2e, "median_ms", "End-to-end query time (what the user waits for)",
        f"Median of 30 runs, includes network delay. Each panel has its own scale.",
        "chart_end_to_end.png")
  made = True
server = latest("benchmark_server_results_*.csv")
if server:
  chart(server, "server_median_ms", "Time spent inside the database (network excluded)",
        f"Median of 10 runs from EXPLAIN ANALYZE / explain(). Each panel has its own scale.",
        "chart_server_time.png")
  made = True
if not made:
  print("No results found in benchmarking/ - run benchmark.py or benchmark_server.py first.")
