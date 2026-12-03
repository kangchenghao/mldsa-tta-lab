"""Plot measured intervals produced by parallelism.py (optional: Matplotlib)."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, MultipleLocator

    data = json.loads(args.input.read_text(encoding="utf-8"))
    runs = data["runs"]
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(10.5, 4.75))
    fig.subplots_adjust(left=.13, right=.97, top=.77, bottom=.19, hspace=.6)
    fig.set_facecolor("#fbfaf7")
    colors = {"fwd":"#00645a", "inv":"#69a891", "mac":"#ae6028", "store":"#3f6ea3"}
    lanes = {"fwd":2, "inv":2, "mac":1, "store":0}
    for ax, (key, label) in zip(axes, [("serialized","One engine at a time"), ("overlapped","Overlapped schedule")]):
        run = runs[key]
        ax.set_facecolor(fig.get_facecolor())
        for begin, end, op, _, _, _ in run["events"]:
            ax.broken_barh([(begin, end-begin+1)], (lanes[op]-.34,.68),
                           facecolors=colors[op], edgecolors=fig.get_facecolor(), linewidth=.35)
        ax.set_title(f"{label}    /    {run['compute_cycles']:,} cycles", loc="left",
                     fontsize=11, fontweight="bold", color="#173632")
        ax.set_yticks([0,1,2],["Writeback","MAC","NTT"])
        ax.set_ylim(-.53, 2.58)
        ax.set_xlim(0,runs["serialized"]["compute_cycles"]*1.02)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#d6ddd8", linewidth=.65)
        ax.tick_params(axis="both", length=0, colors="#334a49", labelsize=9)
        ax.spines[:].set_visible(False)
    axes[1].xaxis.set_major_locator(MultipleLocator(5000))
    axes[1].xaxis.set_major_formatter(FuncFormatter(lambda x, _:f"{x:,.0f}"))
    axes[1].set_xlabel("Clock edges from core start", fontsize=9)
    fig.text(.035,.93,"Where the cycles go",fontsize=23,weight="bold",color="#173632")
    fig.text(.035,.86,"One ML-DSA-65 matrix product   /   Same TTA hardware, two loaded programs",
             fontsize=11,color="#334a49")
    fig.text(.13,.045,"Dark green: forward NTT     Light green: inverse NTT     Each bar spans issue through completion.",
             fontsize=9,color="#334a49")
    fig.savefig(args.output, dpi=155, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    main()
