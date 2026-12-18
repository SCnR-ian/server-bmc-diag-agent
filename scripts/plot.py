import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

r = json.load(open("results/evaluation.json"))
levels = ["rollup", "rules", "rules+fleet"]
labels = ["Health roll-up only", "+ rule checks", "+ fleet comparison"]
groups = ["hard", "silent", "subtle"]
colors = ["#2a6fdb", "#e08a1e", "#2e9e6a"]
fig, ax = plt.subplots(figsize=(8, 4))
w = 0.25
for i, g in enumerate(groups):
    vals = [100 * r["levels"][lv]["recall_by_group"][g] for lv in levels]
    xs = [x + (i - 1) * w for x in range(len(levels))]
    bars = ax.bar(xs, vals, w, label=f"{g} faults", color=colors[i])
    for x, v in zip(xs, vals):
        ax.text(x, v + 1.5, f"{v:.0f}%", ha="center", fontsize=8)
ax.set_xticks(range(len(levels)), [f"{l}\n(overall {100*r['levels'][lv]['recall']:.1f}%)" for l, lv in zip(labels, levels)])
ax.set_ylabel("Faults detected (%)")
ax.set_ylim(0, 125)
ax.set_title(f"Detection on 10 simulated 32-node fleets ({r['config']['faults_injected']} injected faults), 0 false findings")
ax.legend(frameon=False, loc="upper center", ncol=3)
ax.spines[["top", "right"]].set_visible(False)
fig.tight_layout()
fig.savefig("docs/detection.png", dpi=150)
