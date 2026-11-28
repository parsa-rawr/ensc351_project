#!/usr/bin/env python3
"""Plot the charge and discharge transients from a CircuitCheck RC capture."""

import argparse
import csv
import math
from pathlib import Path


def read_capture(path):
    phases = {name: [] for name in ("prepare", "charge", "discharge")}
    with path.open(newline="", encoding="utf-8-sig") as capture:
        for row in csv.DictReader(capture):
            points = phases[row["phase"]]
            time = float(row["time_s"])
            voltage = float(row["volts"])
            if not math.isfinite(time) or not math.isfinite(voltage):
                raise ValueError("Capture contains a non-finite sample")
            if points and time <= points[-1][0]:
                raise ValueError(f"{row['phase']} sample times must increase")
            points.append((time, voltage))
    if any(not points for points in phases.values()):
        raise ValueError("Capture is missing at least one RC phase")
    return phases


def crossing(points, threshold, rising):
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        brackets = v0 < threshold <= v1 if rising else v0 > threshold >= v1
        if brackets:
            return t0 + (threshold - v0) * (t1 - t0) / (v1 - v0)
    return None


def plot(phases, source, output, supply, expected_tau):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MultipleLocator

    low = phases["prepare"][-1][1]
    high = phases["charge"][-1][1]
    stop = phases["discharge"][-1][1]
    charge_threshold = low + (supply - low) * (1 - math.exp(-1))
    discharge_threshold = high * math.exp(-1)
    charts = (
        ("Charging", phases["charge"], charge_threshold, True, "#17684d", "63.2% of the rise"),
        ("Discharging", phases["discharge"], discharge_threshold, False, "#a43b1c", "36.8% remaining"),
    )

    figure, axes = plt.subplots(1, 2, figsize=(10.8, 4.65), sharex=True, sharey=True)
    figure.patch.set_facecolor("#f7f3e9")
    figure.subplots_adjust(left=.09, right=.96, bottom=.21, top=.71, wspace=.17)
    figure.text(.09, .93, "RC transient response", fontsize=23, weight="bold", color="#172821")
    figure.text(.09, .847, f"Expected τ  {expected_tau:.3f} s  ·  Measured endpoints  "
                f"{low:.3f} V → {high:.3f} V → {stop:.3f} V", fontsize=10.5, color="#4c5a51")
    figure.text(.09, .065, source.name, fontsize=8.5, color="#4c5a51", family="monospace")

    estimates = []
    for axis, (title, points, threshold, rising, color, guide) in zip(axes, charts):
        times, voltages = zip(*points)
        tau = crossing(points, threshold, rising)
        estimates.append(tau)
        axis.set_title(title, loc="left", pad=10, color="#172821", weight="bold", fontsize=13)
        axis.set_facecolor("#fffdf8")
        axis.plot(times, voltages, color=color, linewidth=2.4, zorder=3)
        if tau is not None:
            axis.vlines(tau, 0, threshold, color=color, linestyles="dashed", linewidth=1)
            axis.hlines(threshold, 0, tau, color=color, linestyles="dashed", linewidth=1)
            axis.scatter([tau], [threshold], color=color, edgecolor="white", linewidth=1, s=56, zorder=4)
            axis.text(.97, .13 if rising else .94, f"τ = {tau:.4f} s\n{guide}", transform=axis.transAxes,
                      ha="right", va="bottom" if rising else "top", color=color, fontsize=10, linespacing=1.5)
        else:
            axis.text(.97, .94, "Threshold not crossed", transform=axis.transAxes,
                      ha="right", va="top", color=color, fontsize=9)
        axis.set_xlabel("Time since phase began (s)", fontsize=10)
        axis.grid(color="#ddd9cc", linewidth=.65, alpha=.87)
        axis.set_axisbelow(True)
        axis.spines[["top", "right"]].set_visible(False)
        axis.spines[["left", "bottom"]].set_color("#9c9e91")
        axis.tick_params(colors="#4c5a51", labelsize=9)

    axes[0].set_ylabel("Capacitor voltage (V)", fontsize=10)
    axes[0].set_xlim(left=0)
    axes[0].xaxis.set_major_locator(MultipleLocator(.5))
    axes[0].yaxis.set_major_locator(MultipleLocator(1))
    figure.savefig(output, dpi=180, facecolor=figure.get_facecolor())
    plt.close(figure)
    for phase, tau in zip(("Charge", "Discharge"), estimates):
        print(f"{phase} τ = {tau:.6f} s" if tau is not None else f"{phase} threshold not crossed")
    print(f"Saved {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path, help="RC capture from board_diagnostics --csv")
    parser.add_argument("--output", type=Path, help="image path, default is the CSV path with .png")
    parser.add_argument("--supply", type=float, default=3.3, help="configured supply voltage")
    parser.add_argument("--expected-tau", type=float, default=.5, help="nominal time constant in seconds")
    args = parser.parse_args()
    if not all(math.isfinite(number) and number > 0 for number in (args.supply, args.expected_tau)):
        parser.error("supply and expected time constant must be finite positive numbers")
    try:
        plot(read_capture(args.csv), args.csv, args.output or args.csv.with_suffix(".png"),
             args.supply, args.expected_tau)
    except (ImportError, KeyError, OSError, ValueError) as error:
        parser.exit(2, f"Error: {error}\n")


if __name__ == "__main__":
    main()
