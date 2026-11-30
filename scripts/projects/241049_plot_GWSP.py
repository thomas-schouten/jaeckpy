# %%
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import pandas as pd
import numpy as np
import cmcrameri as cmc
from gw_data import GroundwaterData

# Set font type to myriad pro, and font size to 9
plt.rcParams["font.family"] = "Myriad Pro"
plt.rcParams["font.size"] = 9

# %%
# Set path to 
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\Zürich\241049 Freilagerstr. 28 40, Hydro\3 Untersuchungen"

# Load hand measurements and well metadata
GWData = GroundwaterData(path + r"\241049 GWSP Messungen1.xlsx")

# Load logger data
GWData.load_loggers(path + r"\Logger\Rohdaten", GWData.well_names())

# Load pump data
pump_data = pd.read_excel(path + r"\241049 GWSP Messungen1.xlsx", sheet_name="Pumpvolumen")
# %%
# Calculate the pump volumes over time and plot them as a stacked area chart
# Get every breakpoint in the whole dataset
all_times = sorted(set(pump_data['Start'].tolist() + pump_data['End'].tolist()))

# Define dense time grid: 50 points between each consecutive pair
t_grid = []
for i in range(len(all_times) - 1):
    t_grid += list(pd.date_range(all_times[i], all_times[i+1], periods=50))
t_grid = sorted(set(t_grid))

# Look up what Pumpstelle is pumping how much at time t?
def volume_at(t, ps):
    for _, row in pump_data[pump_data['Pumpstelle'] == ps].iterrows():
        if row['Start'] <= t < row['End']:
            return row['Volumen']
    return 0

# Every pumpstelle has a volume time series over the dense time grid
pumpstellen = pump_data['Pumpstelle'].unique()
pump_colours = plt.get_cmap("cmc.roma")(np.linspace(0, 1, len(pumpstellen)))
volumes = {ps: np.array([volume_at(t, ps) for t in t_grid]) for ps in pumpstellen}

# %%
# Convert cm to in
CM = 1/2.54

def stacked_fig(width_cm, panel_heights_cm, gap_cm=0.6,
                left_cm=1.8, right_cm=0.9, top_cm=0.4, bottom_cm=1.3):
    """Stack axes with heights fixed in centimetres, independent of figure size."""
    n = len(panel_heights_cm)
    height_cm = top_cm + sum(panel_heights_cm) + gap_cm*(n-1) + bottom_cm
    fig = plt.figure(figsize=(width_cm*CM, height_cm*CM))
    axes, y = [], height_cm - top_cm
    for h in panel_heights_cm:
        y -= h
        axes.append(fig.add_axes([
            left_cm/width_cm,
            y/height_cm,
            (width_cm - left_cm - right_cm)/width_cm,
            h/height_cm,
        ]))
        y -= gap_cm
    return fig, axes


# Panel geometry, shared by both figures
WIDTH_CM = 15
H_GW_CM = 7.3     # groundwater panel — identical in both plots
H_PUMP_CM = 3.35  # pump panel (preserves the old 2:1 row ratio)
GAP_CM = 0.6

colours = plt.get_cmap("cmc.batlow")(np.linspace(0, 1, len(GWData.well_names())))
wells_to_plot = ["KB08-02", "KB08-05", "KB10-01"]

# %%
# ---------------------------------------------------------------- Plot 1
GWData.correct_depth(date_times=pd.to_datetime("2026-05-21 15:30"))

start_time = pd.to_datetime("20.05.2026 9:00")
end_time = pd.to_datetime("26.05.2026 6:00")

fig, (ax1, ax2) = stacked_fig(WIDTH_CM, [H_GW_CM, H_PUMP_CM], gap_cm=GAP_CM)

for i, well in enumerate(wells_to_plot):
    GWData.plot_logger_series(
        well=f"{well}_b",
        ax=ax1,
        color=colours[i],
        lw=1.25
    )

ax1.axhline(406.87, ls="--", lw=0.75, c="k")
ax1.annotate(
    "OK Bodenplatte ca. Kote 406.87 m ü.M.",
    xy=(end_time - pd.Timedelta(hours=40), 406.75),
    xytext=(end_time - pd.Timedelta(hours=40), 406.75),
    ha='right', va='center',
    bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="gray", lw=0.5, alpha=0.7)
)
ax1.set_ylabel("Grundwasserspiegel [m ü.M.]")
# ax1.set_title("Grundwasserspiegel in den Observationsstellen")
ax1.legend(loc="upper right")
ax1.set_ylim(405.75, 408)
ax1.set_xticklabels([])

bottom = np.zeros(len(t_grid))
for ps, color in zip(pumpstellen, pump_colours):
    top = bottom + volumes[ps]
    ax2.fill_between(t_grid, bottom, top, step='pre', color=color, label=ps)
    bottom = top

# ax2.set_title("Pumpvolumen")
ax2.set_ylabel("Pumpvolumen [l/min]")
ax2.set_xlabel("Datum und Uhrzeit")
ax2.legend(loc='lower right')

for ax in [ax1, ax2]:
    ax.set_xlim(start_time, end_time)
    ax.grid(ls=":")

# Ticks and labels together, so the strings land where they belong
ticks = pd.date_range(start_time, end_time, freq="24h")
labels = [t.strftime("%d.%m.%Y\n%H:%M") for t in ticks]

ax2.set_xticks(ticks)
ax2.set_xticklabels(labels, rotation=0, ha='center')
ax1.set_xticks(ticks)
ax1.set_xticklabels([])

plt.show()

# %%
# ---------------------------------------------------------------- Plot 2
GWData.correct_depth(date_times=pd.to_datetime("2026-05-20 06:00"))

start_time = pd.to_datetime("27.01.2026 9:00")
end_time = pd.to_datetime("20.05.2026 6:00")

print("Well\tMean [m ü.M.]\tMedian [m ü.M.]")
for well in wells_to_plot:
    mean_gw_table = GWData.loggers[f"{well}_a"]["gw_table"].mean()
    median_gw_table = GWData.loggers[f"{well}_a"]["gw_table"].median()
    print(f"{well}\t{mean_gw_table:.2f}\t{median_gw_table:.2f}")

fig, (ax,) = stacked_fig(WIDTH_CM, [H_GW_CM], gap_cm=GAP_CM)

for i, well in enumerate(wells_to_plot):
    ax.plot(
        GWData.loggers[well + "_a"]["datetime"],
        GWData.loggers[well + "_a"]["gw_table"],
        label=f"{well} ({GWData.metadata[well]['OKR']:.2f} m ü.M.)",
        color=colours[i],
        lw=0.75
    )

ax.axhline(406.87, ls="--", lw=0.75, c="k")
ax.annotate(
    "OK Bodenplatte ca. Kote 406.87 m ü.M.",
    xy=(end_time - pd.Timedelta(hours=40), 406.75),
    xytext=(end_time - pd.Timedelta(hours=40), 406.75),
    ha='right', va='center',
    bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="gray", lw=0.5, alpha=0.7)
)
ax.set_ylabel("Grundwasserspiegel [m ü.M.]")
# ax.set_title("Grundwasserspiegel in den Observationsstellen")
ax.set_xlabel("Datum und Uhrzeit")
ax.legend(loc="lower right")
ax.set_xlim(start_time, end_time)
ax.set_ylim(405.75, 408)
ax.grid(ls=":")

ticks = pd.date_range(start_time, end_time, freq="14D")
ax.set_xticks(ticks)
ax.set_xticklabels([t.strftime("%d.%m.%Y\n%H:%M") for t in ticks],
                   rotation=0, ha='center')

plt.show()
# %%