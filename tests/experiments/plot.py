"""Plots for the report: results/*.csv -> results/plots/*.png (and a table as CSV).

    python tests/experiments/plot.py [--results results]

Missing CSV files are skipped. Simulator and device results in the same CSV
are shown side by side, never mixed into one number.
"""

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e6e6e6", "#c2c2c2"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"   # checked for colour-blind safety
KINDS = {"sim": ("simulator", BLUE), "device": ("device", ORANGE)}   # colour follows the kind

plt.rcParams.update({
    "figure.dpi": 100, "savefig.dpi": 200, "font.size": 10, "text.color": INK,
    "axes.edgecolor": AXIS, "axes.labelcolor": MUTED, "axes.titlesize": 11, "axes.titleweight": "bold",
    "axes.titlelocation": "left", "axes.spines.top": False, "axes.spines.right": False,
    "axes.axisbelow": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "xtick.color": MUTED, "ytick.color": MUTED, "legend.frameon": False,
})


def kinds_in(df):
    return [k for k in KINDS if (df["target_kind"] == k).any()]


def save(fig, path: Path) -> None:
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    print(f"  {path}")


def success_rate(df, out: Path) -> None:
    kinds = kinds_in(df)
    levels = sorted(df["loss_pct"].unique())
    width = 0.32 if len(kinds) == 1 else 0.28
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    for i, kind in enumerate(kinds):
        g = df[df["target_kind"] == kind].groupby("loss_pct")["pass"].agg(["sum", "count"])
        xs = [levels.index(v) + (i - (len(kinds) - 1) / 2) * (width + 0.03) for v in g.index]
        rate = 100 * g["sum"] / g["count"]
        ax.bar(xs, rate, width, color=KINDS[kind][1], label=KINDS[kind][0])
        for x, y, good, n in zip(xs, rate, g["sum"], g["count"]):
            ax.annotate(f"{good}/{n}", (x, y), xytext=(0, 3), textcoords="offset points", ha="center", color=INK)
    ax.set(xticks=range(len(levels)), xticklabels=[f"{v:g}" for v in levels], ylim=(0, 110),
           yticks=range(0, 101, 20), xlabel="Packet loss (%)", ylabel="Successful updates (%)")
    ax.set_title("Update success rate under packet loss", pad=24)
    ax.grid(axis="y")
    if len(kinds) > 1:
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1), ncols=2, borderaxespad=0.2)
    save(fig, out / "success_rate.png")

    # Loss often costs time long before it costs an update: show that as well.
    done = df[(df["pass"] == 1) & df["total_ms"].notna()]
    if done.empty:
        return
    fig, axes = plt.subplots(1, len(kinds), figsize=(max(6.4, 4.6 * len(kinds)), 3.8), squeeze=False)
    for ax, kind in zip(axes[0], kinds):
        d = done[done["target_kind"] == kind]
        values = [d.loc[d["loss_pct"] == v, "total_ms"] / 1000 for v in levels]
        name, color = KINDS[kind]
        bp = ax.boxplot(values, widths=0.35, patch_artist=True, medianprops={"color": INK, "linewidth": 1.5},
                        whiskerprops={"color": MUTED}, capprops={"color": MUTED},
                        flierprops={"markersize": 5, "markeredgecolor": MUTED})
        for box in bp["boxes"]:
            box.set(facecolor=color, alpha=0.35, edgecolor=color)
        ax.set_xticks(range(1, len(levels) + 1), [f"{v:g}\n(n={len(t)})" for v, t in zip(levels, values)])
        ax.set_ylim(bottom=0)
        ax.set(xlabel="Packet loss (%)", ylabel="Update time (s)", title=f"Time of successful updates, {name}")
        ax.grid(axis="y")
    save(fig, out / "update_time_vs_loss.png")


def rollback_time(df, out: Path) -> None:
    df = df[df["pass"] == 1]
    groups = []
    for kind in kinds_in(df):
        d = df[df["target_kind"] == kind]
        groups.append((f"{KINDS[kind][0]}\nserver clock", d["rollback_s"].dropna(), KINDS[kind][1]))
        groups.append((f"{KINDS[kind][0]}\ndevice clock", (d["device_rollback_ms"] / 1000).dropna(), KINDS[kind][1]))
    groups = [g for g in groups if len(g[1])]
    if not groups:
        print("  rollback_time.csv: no successful rollback, no plot")
        return
    fig, ax = plt.subplots(figsize=(max(4.8, 1.6 * len(groups) + 1.6), 4))
    bp = ax.boxplot([g[1] for g in groups], widths=0.35, patch_artist=True, medianprops={"color": INK, "linewidth": 1.5},
                    whiskerprops={"color": MUTED}, capprops={"color": MUTED},
                    flierprops={"markersize": 5, "markeredgecolor": MUTED})
    for box, (_, _, color) in zip(bp["boxes"], groups):
        box.set(facecolor=color, alpha=0.35, edgecolor=color)
    for x, (_, values, _) in enumerate(groups, 1):
        ax.annotate(f"{values.median():.2f} s", (x + 0.2, values.median()), xytext=(4, 0),
                    textcoords="offset points", va="center", color=INK)
    ax.set_xticks(range(1, len(groups) + 1), [f"{name}\n(n={len(v)})" for name, v, _ in groups])
    ax.set_xlim(0.5, len(groups) + 0.7)
    ax.set_ylim(0, 1.15 * max(v.max() for _, v, _ in groups))
    ax.set(ylabel="Time (s)", title="Rollback time: rebooting -> rolled_back")
    ax.grid(axis="y")
    save(fig, out / "rollback_time.png")


ATTACK_NAMES = {
    "valid": "Valid update", "A1": "A1 tampered firmware", "A2": "A2 wrong signing key", "A3": "A3 unsigned manifest",
    "A4": "A4 downgrade", "A5": "A5 replayed manifest", "A6": "A6 truncated firmware", "A7": "A7 faulty firmware",
}


def detection_rate(df, out: Path) -> None:
    rows = []
    for (kind, name), g in df.groupby(["target_kind", "scenario"]):
        n, good = len(g), int(g["pass"].sum())
        seen = (g["observed_state"] + ("/" + g["observed_reason"].fillna("")).where(g["observed_reason"].notna(), ""))
        rows.append({"target": KINDS[kind][0], "scenario": ATTACK_NAMES.get(name, name), "runs": n, "as_expected": good,
                     "rate_pct": round(100 * good / n, 1), "meaning": "accepted" if name == "valid" else "detected",
                     "observed": ", ".join(f"{s} ({c})" for s, c in seen.value_counts().items())})
    t = pd.DataFrame(rows).sort_values(["target", "scenario"], ascending=[False, True])
    t.to_csv(out / "detection_table.csv", index=False)
    print(f"  {out / 'detection_table.csv'}")

    head = ["Target", "Scenario", "Runs", "Result", "Observed"]
    cells = [[r.target, r.scenario, r.runs, f"{r.rate_pct:g} % {r.meaning}", r.observed.replace(", ", "\n")]
             for r in t.itertuples()]
    lines = [1 + c[-1].count("\n") for c in cells]
    fig, ax = plt.subplots(figsize=(9, 0.9 + 0.3 * (1 + sum(lines))))
    ax.axis("off")
    ax.set_title("Detection of attacks and acceptance of valid updates")
    table = ax.table(cells, colLabels=head, loc="upper left", cellLoc="left", colLoc="left",
                     colWidths=[0.11, 0.24, 0.07, 0.18, 0.40])
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    unit = 1 / (1 + sum(lines))
    for (r, _), cell in table.get_celld().items():
        cell.set(edgecolor=GRID, linewidth=0.8, height=unit * (1 if r == 0 else lines[r - 1]))
        cell.visible_edges = "B"
        cell.get_text().set(color=MUTED if r == 0 else INK, weight="bold" if r == 0 else "normal")
    save(fig, out / "detection_table.png")


def update_time_vs_size(df, out: Path) -> None:
    df = df[df["pass"] == 1].copy()
    if df.empty:
        print("  update_time_vs_size.csv: no successful update, no plot")
        return
    df["mb"] = df["image_bytes"] / 1e6
    df["download_s"] = df["download_ms"] / 1000
    kinds = kinds_in(df)
    # Two measures of very different size -> two panels, never two y axes.
    fig, axes = plt.subplots(1, 2, figsize=(9, 4))
    for ax, column, title in zip(axes, ("download_s", "update_s"), ("Download (device clock)", "Whole update (server clock)")):
        for kind in kinds:
            d = df[df["target_kind"] == kind]
            name, color = KINDS[kind]
            ax.scatter(d["mb"], d[column], s=36, color=color, alpha=0.45, edgecolor="white", linewidth=1)
            # Real images of one target size differ by a few bytes: group by the target.
            mean = d.groupby("size_target").agg(mb=("mb", "mean"), t=(column, "mean")).sort_values("mb")
            ax.plot(mean["mb"], mean["t"], color=color, linewidth=2, marker="o", markersize=5,
                    label=f"{name}, mean (dots: single updates)")
        ax.set(xlabel="Firmware size (MB)", ylabel="Time (s)", title=title)
        ax.set_ylim(0, 1.15 * df[column].max())
        ax.set_xlim(0, 1.08 * df["mb"].max())
        ax.grid(axis="y")
    axes[0].legend(loc="lower right")
    save(fig, out / "update_time_vs_size.png")


def tls_overhead(df, out: Path) -> None:
    all3 = ["plain", "mtls12", "mtls13"]
    panels = [("handshake_ms", "TCP + TLS handshake", all3), ("connect_ms", "Until MQTT is connected", all3),
              ("rtt_ms", "Publish round trip (QoS 1)", all3)]
    if (df["transport"] == "mtls-device").any():
        panels.append(("connect_ms", "Connect time on the device", ["mtls-device"]))
    colors = {"plain": AQUA, "mtls12": BLUE, "mtls13": BLUE, "mtls-device": ORANGE}
    names = {"plain": "plain", "mtls12": "mTLS 1.2", "mtls13": "mTLS 1.3", "mtls-device": "mTLS 1.2"}
    fig, axes = plt.subplots(1, len(panels), figsize=(3.6 * len(panels), 4))
    for ax, (column, title, transports) in zip(axes, panels):
        for x, t in enumerate(transports):
            v = df.loc[df["transport"] == t, column].dropna()
            median, q1, q3 = v.median(), v.quantile(0.25), v.quantile(0.75)
            ax.bar(x, median, 0.36, color=colors[t])
            ax.errorbar(x, median, [[median - q1], [q3 - median]], color=INK, linewidth=1, capsize=4)
            ax.annotate(f"{median:.{0 if median >= 100 else 2}f} ms", (x, q3), xytext=(0, 5), textcoords="offset points",
                        ha="center", color=INK)
        ax.set_xticks(range(len(transports)),
                      [f"{names[t]}\n(n={df.loc[df['transport'] == t, column].count()})" for t in transports])
        ax.set_xlim(-0.6, len(transports) - 0.4)
        ax.margins(y=0.15)
        ax.set_ylim(bottom=0)
        ax.set(ylabel="Time (ms)", title=title)
        ax.grid(axis="y")
    fig.text(0.01, 0.005, "Bars: median. Whiskers: middle 50 % of the runs.", color=MUTED, fontsize=8)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out / "tls_overhead.png")
    plt.close(fig)
    print(f"  {out / 'tls_overhead.png'}")


PLOTS = (success_rate, rollback_time, detection_rate, update_time_vs_size, tls_overhead)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results", type=Path, default=ROOT / "results")
    args = p.parse_args()
    out = args.results / "plots"
    done = 0
    for plot in PLOTS:
        path = args.results / f"{plot.__name__}.csv"
        if not path.is_file():
            print(f"skip {path.name}: not measured yet")
            continue
        out.mkdir(parents=True, exist_ok=True)
        print(path.name)
        plot(pd.read_csv(path), out)
        done += 1
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
