"""Evaluate the solution against the original baseline, over the official seed and ten more weather seeds.

Writes docs/results/results.json, docs/results/RESULTS.md and two charts:
  docs/results/deliveries_comparison.png
  docs/results/deliveries_over_time.png

Usage:  python scripts/evaluate.py            (about two minutes)
        python scripts/evaluate.py --quick    (official seed 42 only)
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent.config import Settings  # noqa: E402
from src.agent.my_agent import KovaiAgent  # noqa: E402
from src.harness import STORM, run_headless  # noqa: E402

OUT = ROOT / "docs" / "results"
BASELINE_COMMIT = "8c0859c"          # the starter repo as published by Genorai
BEST_PUBLIC = 116                    # srivishnu21/kovai-delivery-hackathon, docs/SOLUTION.md (read 8 Dec 2026)
CEILING = 150                        # see scripts/ceiling.py / docs/results/CEILING.md
OFFICIAL_SEED = 42
EXTRA_SEEDS = list(range(10))

INK, SOFT, LINE, PAPER = "#0E1726", "#5A6372", "#D6D1C6", "#F7F5F0"
AMBER, SLATE, STEEL = "#E08A1E", "#8C98AB", "#4A5363"


def load_baseline_class():
    """Load the starter's KovaiAgent straight from git history, without touching our my_agent.py."""
    src = subprocess.run(["git", "show", f"{BASELINE_COMMIT}:src/agent/my_agent.py"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    mod = types.ModuleType("baseline_agent")
    exec(compile(src, "baseline_agent.py", "exec"), mod.__dict__)
    return mod.KovaiAgent


class Recorder:
    """Wraps an agent and records deliveries and weather each tick (sees the same state the agent sees)."""

    def __init__(self, agent):
        self.agent, self.series, self.weather = agent, [], []

    def decide(self, state):
        self.series.append(state["stats"]["deliveries"])
        self.weather.append(state["weather"])
        return self.agent.decide(state)

    def close(self):
        if hasattr(self.agent, "close"):
            self.agent.close()


def run(label: str, factory, seed: int) -> dict:
    holder = {}

    def make():
        holder["rec"] = Recorder(factory())
        return holder["rec"]

    r = run_headless(seed=seed, make_agent=make)
    r.pop("agent", None)
    r.pop("log", None)
    rec = holder["rec"]
    r["label"] = label
    r["medical"] = r["by_tag"].get("Medical", {"delivered": 0, "total": 0})
    r["series"] = rec.series
    r["weather"] = rec.weather
    return r


def ours(mode: str):
    return lambda: KovaiAgent(Settings(mode=mode, trace_path="", quiet=True))


def summarise(rows: list[dict]) -> dict:
    def stat(key):
        vals = [r[key] for r in rows]
        return {"mean": round(statistics.mean(vals), 3), "min": min(vals), "max": max(vals)}
    return {"runs": len(rows), "delivered": stat("delivered"), "crashed": stat("crashed"),
            "efficiency": stat("efficiency"), "away_from_hub_at_end": stat("away_from_hub_at_end"),
            "medical_delivered": stat_list([r["medical"]["delivered"] for r in rows])}


def stat_list(vals):
    return {"mean": round(statistics.mean(vals), 3), "min": min(vals), "max": max(vals)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="official seed only")
    args = ap.parse_args()
    seeds = [OFFICIAL_SEED] + ([] if args.quick else EXTRA_SEEDS)
    Baseline = load_baseline_class()
    configs = [("baseline", "Starter baseline", Baseline),
               ("max_service", "Ours: most deliveries", ours("max_service")),
               ("all_home", "Ours: every drone home", ours("all_home")),
               ("safe", "Ours: safe mode (storm-proof)", ours("safe"))]
    results: dict = {"official_seed": OFFICIAL_SEED, "seeds": seeds, "storm": list(STORM), "configs": {}}
    for key, label, factory in configs:
        rows = []
        for s in seeds:
            r = run(label, factory, s)
            rows.append(r)
            print(f"{key:12s} seed {s:3d}: delivered {r['delivered']:3d}  crashed {r['crashed']:2d}  "
                  f"efficiency {r['efficiency']:.3f}  medical {r['medical']['delivered']}/{r['medical']['total']}  "
                  f"away from hub {r['away_from_hub_at_end']}", flush=True)
        official = rows[0]
        if key == "max_service":
            # The weather comes from the engine's random generator and no agent draws from it, so it is the
            # same for every agent on a given seed. Keep the sequence from our official run.
            weather_seq = official["weather"]
        results["configs"][key] = {
            "label": label,
            "official": {k: v for k, v in official.items() if k not in ("series", "weather")},
            "series": official["series"],
            "summary": summarise(rows),
            "per_seed": [{k: r[k] for k in ("seed", "delivered", "crashed", "efficiency", "away_from_hub_at_end")}
                         | {"medical": r["medical"]["delivered"]} for r in rows],
        }
    results["weather"] = weather_seq
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(results, indent=1))
    write_markdown(results)
    chart_comparison(results)
    chart_over_time(results)
    print(f"wrote {OUT/'results.json'}, RESULTS.md and charts")


def write_markdown(res: dict) -> None:
    c = res["configs"]
    o = {k: v["official"] for k, v in c.items()}
    lines = [
        "# Results",
        "",
        "Generated by `python scripts/evaluate.py`. The engine and `run_mission.py` are unmodified; runs use the",
        "headless runner in `src/harness.py`, which mirrors `run_mission.py` tick for tick without the 10 ms sleep.",
        "",
        f"## Official mission (seed {res['official_seed']}, the seed `run_mission.py` uses)",
        "",
        "| Configuration | Delivered | Crashed | Efficiency | Medical delivered | Drones away from hub at end |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for k in ("baseline", "max_service", "all_home", "safe"):
        r = o[k]
        lines.append(f"| {c[k]['label']} | {r['delivered']}/{r['orders']} | {r['crashed']} | {r['efficiency']:.3f} | "
                     f"{r['medical']['delivered']}/{r['medical']['total']} | {r['away_from_hub_at_end']} |")
    lines += [
        "",
        "\"Away from hub at end\" counts drones that are not crashed but not at the hub: in the most-deliveries mode",
        "these are drones parked at a customer after a planned one-way trip, with charge left. In the baseline they",
        "are drones that stopped somewhere with no plan.",
        "",
        "Safe mode never has a drone in the air during a storm except on its way home: when the weather turns, every",
        "airborne drone turns back, and it only takes orders it could fly home from through a storm (twice the drain).",
        "That limits it to the orders that are storm-proof with this fleet, which is why its count is low.",
        "",
        f"## Robustness over {len(res['seeds'])} weather seeds ({', '.join(map(str, res['seeds']))})",
        "",
        "| Configuration | Delivered mean (min–max) | Crashed mean (min–max) | Efficiency mean (min–max) | Medical mean (min–max) |",
        "|---|---:|---:|---:|---:|",
    ]
    for k in ("baseline", "max_service", "all_home", "safe"):
        s = c[k]["summary"]
        f = lambda d, p=1: f"{d['mean']:.{p}f} ({d['min']}–{d['max']})"
        lines.append(f"| {c[k]['label']} | {f(s['delivered'])} | {f(s['crashed'])} | "
                     f"{s['efficiency']['mean']:.3f} ({s['efficiency']['min']:.3f}–{s['efficiency']['max']:.3f}) | "
                     f"{f(s['medical_delivered'])} |")
    lines += ["", "### Per seed", "", "| Seed | Baseline | Ours: most deliveries | Ours: every drone home | Ours: safe mode |",
              "|---:|---:|---:|---:|---:|"]
    for i, s in enumerate(res["seeds"]):
        b, m, a, z = (c[k]["per_seed"][i] for k in ("baseline", "max_service", "all_home", "safe"))
        lines.append(f"| {s} | {b['delivered']} ({b['crashed']} crashed) | {m['delivered']} ({m['crashed']} crashed) | "
                     f"{a['delivered']} ({a['crashed']} crashed) | {z['delivered']} ({z['crashed']} crashed) |")
    lines += [
        "",
        "## Context",
        "",
        f"- Best public attempt found on GitHub: {BEST_PUBLIC}/200 (srivishnu21, from their own write-up).",
        f"- Upper bound for this data set: about {CEILING}/200 (see [CEILING.md](CEILING.md)).",
        "- Efficiency cannot exceed 0.50 with this engine (the Speedster's 1 / discharge rate).",
        "",
        "![Deliveries compared](deliveries_comparison.png)",
        "",
        "![Deliveries over time](deliveries_over_time.png)",
        "",
    ]
    (OUT / "RESULTS.md").write_text("\n".join(lines))


def _style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(LINE)
    ax.tick_params(colors=SOFT, labelsize=11)
    ax.set_facecolor(PAPER)


def chart_comparison(res: dict) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    o = {k: v["official"] for k, v in res["configs"].items()}
    rows = [("Ours: safe mode", o["safe"]["delivered"], f"{o['safe']['crashed']} crashes, storm-proof", "#6F8F7A"),
            ("Starter baseline", o["baseline"]["delivered"], f"{o['baseline']['crashed']} crashes", STEEL),
            ("Best public attempt", BEST_PUBLIC, "0 crashes (reported)", SLATE),
            ("Ours: every drone home", o["all_home"]["delivered"], f"{o['all_home']['crashed']} crashes", "#C9B48A"),
            ("Ours: most deliveries", o["max_service"]["delivered"], f"{o['max_service']['crashed']} crashes", AMBER)]
    fig, ax = plt.subplots(figsize=(11, 5.2), dpi=150)
    fig.patch.set_facecolor(PAPER)
    _style(ax)
    y = range(len(rows))
    ax.barh(list(y), [r[1] for r in rows], color=[r[3] for r in rows], height=0.56)
    for i, r in enumerate(rows):
        light = r[3] in (STEEL, "#6F8F7A")
        ax.text(r[1] - 2, i, f"{r[1]}", va="center", ha="right", fontsize=13, fontweight="bold",
                color=PAPER if light else INK)
        ax.text(CEILING + 4, i, r[2], va="center", fontsize=11.5, color=SOFT)
    ax.axvline(CEILING, color=INK, ls=(0, (4, 4)), lw=1.4)
    ax.text(CEILING - 1.5, len(rows) - 0.45, f"ceiling ≈ {CEILING}", color=INK, fontsize=11, va="bottom", ha="right")
    ax.set_yticks(list(y), [r[0] for r in rows], fontsize=12, color=INK)
    ax.set_xlim(0, 200)
    ax.set_xticks([0, 25, 50, 75, 100, 125, 150])
    ax.set_xlabel("orders delivered out of 200 (official seed 42)", color=SOFT, fontsize=11)
    ax.set_title("Orders delivered, full mission", loc="left", fontsize=15, color=INK, fontweight="bold", pad=12)
    fig.tight_layout()
    fig.savefig(OUT / "deliveries_comparison.png", facecolor=PAPER)
    plt.close(fig)


def chart_over_time(res: dict) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    c = res["configs"]
    fig, (ax, wx) = plt.subplots(2, 1, figsize=(11, 5.4), dpi=150, sharex=True,
                                 gridspec_kw={"height_ratios": [9, 1], "hspace": 0.08})
    fig.patch.set_facecolor(PAPER)
    _style(ax)
    ax.axvspan(res["storm"][0], res["storm"][1], color="#9BA7B8", alpha=0.25, lw=0)
    ax.text(res["storm"][0] + 3, 196, "forced storm", color=STEEL, fontsize=10, va="top")
    for k, color, lw in (("baseline", STEEL, 1.8), ("safe", "#6F8F7A", 1.8), ("all_home", "#B89A5E", 1.8),
                         ("max_service", AMBER, 2.6)):
        s = c[k]["series"]
        ax.plot(range(len(s)), s, color=color, lw=lw, label=f"{c[k]['label']} ({c[k]['official']['delivered']})")
    ax.axhline(CEILING, color=INK, ls=(0, (4, 4)), lw=1)
    ax.text(990, CEILING + 2, f"ceiling ≈ {CEILING}", ha="right", color=INK, fontsize=10)
    ax.set_ylim(0, 200)
    ax.set_ylabel("orders delivered", color=SOFT, fontsize=11)
    ax.legend(frameon=False, loc="lower right", fontsize=11, labelcolor=INK)
    ax.set_title("Deliveries over the 1,000-tick mission (seed 42)", loc="left", fontsize=15, color=INK,
                 fontweight="bold", pad=12)
    colors = {"CLEAR": "#E9E5DC", "WINDY": "#B9C3D1", "STORMY": "#4A5568"}
    w = res["weather"]
    start = 0
    for i in range(1, len(w) + 1):
        if i == len(w) or w[i] != w[start]:
            wx.axvspan(start, i, color=colors[w[start]], lw=0)
            start = i
    wx.set_yticks([])
    for s in ("top", "right", "left"):
        wx.spines[s].set_visible(False)
    wx.spines["bottom"].set_color(LINE)
    wx.tick_params(colors=SOFT, labelsize=11)
    wx.set_xlim(0, 1000)
    wx.set_xlabel("tick", color=SOFT, fontsize=11)
    wx.legend(handles=[Patch(color=colors[k], label=k.lower()) for k in colors], ncol=3, frameon=False,
              loc="upper right", bbox_to_anchor=(1, -0.9), fontsize=10, labelcolor=SOFT)
    fig.text(0.125, 0.02, "weather band: most-deliveries and every-drone-home wait in place outside clear weather; "
             "safe mode flies home",
             color=SOFT, fontsize=10)
    fig.subplots_adjust(left=0.08, right=0.98, top=0.9, bottom=0.17)
    fig.savefig(OUT / "deliveries_over_time.png", facecolor=PAPER)
    plt.close(fig)


if __name__ == "__main__":
    main()
