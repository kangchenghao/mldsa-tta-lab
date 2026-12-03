"""Render the README figure from a default workbench report (Matplotlib optional)."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    data = json.loads(args.measurements.read_text(encoding="utf8"))
    runs = [data[name]["tta"] for name in ("stock", "priority")]
    ready = [r["row_ready_cycles"][0] for r in runs]
    changed = [i for i in range(6) if ready[1][i] < ready[0][i]]
    if len(changed) != 1:
        raise ValueError("The figure needs a nonzero priority row")
    target = changed[0]
    fig, ax = plt.subplots(figsize=(10, 3.3))
    bg, fg, muted, accent = "#faf9f6", "#1c3440", "#596971", "#006e70"
    fig.patch.set_facecolor(bg)
    ax.set_facecolor(bg)
    fig.subplots_adjust(left=.18,right=.97,top=.73,bottom=.24)
    fig.text(.035,.89,f"Move row {target} to the front",color=fg,fontsize=20,weight="bold")
    fig.text(.035,.79,"Same four-slot RTL, same coefficients. Dots show when complete rows reach the host.",
             color=muted,fontsize=10)
    for y, (r, times) in enumerate(zip(runs, ready)):
        floor, cap = min(min(row) for row in ready)-500, r["cold_readback_cycles"]
        ax.hlines(y, floor, cap, color="#c4ccca",linewidth=2, zorder=1)
        for i,t in enumerate(times):
            active = i == target
            ax.scatter(t,y,s=110 if active else 35,color=accent if active else "#95a3a5",zorder=3)
            ax.annotate(f"row {i}",(t,y),xytext=(0,11),textcoords="offset points",ha="center",
                        color=accent if active else muted,fontsize=9,weight="bold" if active else "normal")
            if active:
                ax.annotate(f"{t:,}",(t,y),xytext=(0,-19),textcoords="offset points",ha="center",
                            color=accent,fontsize=11,weight="bold")
        ax.scatter(cap,y,s=55,color=fg,marker="|",zorder=3)
    ax.set_yticks([0,1],["Shipped schedule","Row-priority schedule"])
    ax.set_ylim(1.55,-.7)
    ax.set_xlim(floor, max(r["cold_readback_cycles"] for r in runs)+350)
    ax.set_xticks([17000,19000,21000,23000,25000])
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x,_:f"{x:,.0f}"))
    ax.set_xlabel("Inclusive cycles from the first operand load",color=muted,labelpad=6)
    ax.set_axisbelow(True)
    ax.grid(axis="x",color="#e0e4e0",linewidth=.6)
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0,colors=fg,labelsize=9)
    fig.text(.035,.035,f"Both full readbacks finish at cycle {runs[0]['cold_readback_cycles']:,}.",
             color=fg,fontsize=10)
    args.output.parent.mkdir(exist_ok=True,parents=True)
    fig.savefig(args.output,dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()
