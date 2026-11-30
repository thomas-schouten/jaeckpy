import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import matplotlib.dates as mdates
import numpy as np

def plot_groundwater(
    start_time,
    end_time,
    line_data,        # list of dicts: {"x": series, "y": series, "label": str, "color": str}
    bar_data,         # list of dicts: {"start": series, "end": series, "height": series, "label": str, "color": str}
    title="",
    ylabel_left="Grundwasserspiegel (m ü.M.)",
    ylabel_right="Volumen (m³)",
):
    fig, ax1 = plt.subplots(figsize=(14, 7))
    fig.suptitle(title)

    # Lines on left y-axis
    for d in line_data:
        ax1.plot(d["x"], d["y"], label=d["label"], color=d.get("color"), linewidth=0.8)

    ax1.set_xlim(start_time, end_time)
    ax1.set_ylabel(ylabel_left)
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    ax1.legend(loc="upper left")
    ax1.grid(True, which="both", linestyle="--", linewidth=0.4, color="lightgray")

    # Bars on right y-axis
    ax2 = ax1.twinx()
    for d in bar_data:
        for start, end, height in zip(d["start"], d["end"], d["height"]):
            ax2.bar(
                start,
                height,
                width=(end - start).total_seconds() / 86400,
                align="edge",
                color=d.get("color", "steelblue"),
                alpha=0.7,
                label=d["label"]
            )
    ax2.set_ylabel(ylabel_right)
    ax2.invert_yaxis()

    plt.tight_layout()
    plt.show()