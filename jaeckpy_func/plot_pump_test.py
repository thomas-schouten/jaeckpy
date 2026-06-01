# %%
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.gridspec as gridspec
from datetime import datetime
import trendline_functions

# %%
obs_wells = ["KB10-01", "KB08-02", "KB08-05"]
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\Zürich\241049 Freilagerstr. 28 40, Hydro\3 Untersuchungen"
obs_data = {}; obs_data_ref = {}
for well in obs_wells:
    obs_data[well] = pd.read_excel(path + rf"\Logger\Rohdaten\{well}_Siemens_pv.xlsx", header=1)
    obs_data[well].columns = ["Timestamp", "Press", "Temp", "Depth"]
    obs_data_ref[well] = pd.read_excel(path + rf"\Logger\Rohdaten\{well}_Siemens.xlsx", header=1)
    obs_data_ref[well].columns = ["Timestamp", "Temp", "Depth"]

ref_data = pd.read_excel(path + r"\241049 GWSP Messungen1.xlsx", header=7, sheet_name="Abstichmessungen")

pump_data = pd.read_excel(path + r"\241049 GWSP Messungen1.xlsx", sheet_name="Pumpvolumen")
ref_data

pump_abstiche = pd.read_excel(path + r"\241049 Pumpen.xlsx", sheet_name="Tabelle1", header=7)
# %%
ref_pts = ref_data.loc[17:85, obs_wells + ["Messstelle", "Unnamed: 1"]].dropna().copy()
ref_pts["Timestamp"] = pd.to_datetime(
    ref_pts["Messstelle"].astype(str) + " " + ref_pts["Unnamed: 1"].astype(str)
)
ref_pts

# %%
okr = {}
for well in obs_wells:
    okr[well] = ref_data[well][1]

# %%
# Combine pump data
combined = pump_data[pump_data["Pumpstelle"].isin(["KB08-04", "KB08-03"])].copy()

breakpoints = pd.concat([
    combined["Start"],
    combined["End"]
]).dropna().sort_values().unique()

bins = pd.DataFrame({
    "Start": breakpoints[:-1],
    "End": breakpoints[1:]
})

def overlaps(row, start, end):
    return not (row["End"] <= start or row["Start"] >= end)

values = []

for _, b in bins.iterrows():
    active = combined[combined.apply(lambda r: overlaps(r, b["Start"], b["End"]), axis=1)]
    values.append(active["Volumen"].sum())

bins["Volumen"] = values

# %%
IDX_REF_VAL = 2
# Convert depth of water column to absolute height
for well in obs_wells:
    ref_time = ref_pts["Timestamp"].iloc[IDX_REF_VAL]
    ref_true = ref_pts[well].iloc[IDX_REF_VAL]
    
    # Filter op timestamps voor ref_time, pak laatste non-NaN
    mask = obs_data[well]["Timestamp"] <= ref_time
    ref_measured = obs_data[well].loc[mask, "Depth"].dropna().iloc[-1]
    
    offset = ref_true - ref_measured
    obs_data[well]["Depth_corrected"] = obs_data[well]["Depth"] + offset

start_time = pd.to_datetime("20.05.2026 6:30")
end_time = pd.to_datetime("26.05.2026 12:00")

fig = plt.figure(figsize=(10, 10))
gs = gridspec.GridSpec(5, 1, hspace=.35)

ax1 = plt.subplot(gs[0:2])
for well, c in zip(obs_wells, ["#2C7BB6", "#D7191C", "#FDAE61"]):
    ax1.plot(
        obs_data[well]["Timestamp"],
        obs_data[well]["Depth_corrected"],
        color=c,
            label=f"{well} ({okr[well]:.2f} m ü.M.)",
    )
    ax1.scatter(
        ref_pts["Timestamp"],
        ref_pts[well],
        edgecolors=c,
        facecolors="none",
        marker="o",
        s=50
    )
ax1.axhline(406.869, ls="--", lw=0.75, c="k")
ax1.set_ylabel("Grundwasserspiegel [m ü.M.]")
ax1.set_title("Grundwasserspiegel in den Observationsstellen")
ax1.legend(loc="lower right")
ax1.set_ylim(405, 408)

ax2 = plt.subplot(gs[2])
for _, row in pump_data[pump_data["Pumpstelle"] == "KB08-04"].iterrows():
    ax2.bar(
        row["Start"],
        row["Volumen"],
        width=(row["End"] - row["Start"]).total_seconds() / 86400,
        align="edge",
        color="#1A9641"
    )
ax2.set_title("Pumpstelle KB08-04")

ax3 = plt.subplot(gs[3])
for _, row in pump_data[pump_data["Pumpstelle"] == "KB08-03"].iterrows():
    ax3.bar(
        row["Start"],
        row["Volumen"],
        width=(row["End"] - row["Start"]).total_seconds() / 86400,
        align="edge",
        color="#7B3294"
    )
ax3.set_title("Pumpstelle KB08-03")

ax4 = plt.subplot(gs[4])

ax4.bar(
    bins["Start"],
    bins["Volumen"],
    width=(bins["End"] - bins["Start"]).dt.total_seconds() / 86400,
    align="edge",
    color="#333333"
)
ax4.set_title("Gesamtes Pumpvolumen (korrekt summiert)")

ax4.set_title("Gesamtes Pumpvolumen (KB08-04 + KB08-03)")

for ax in [ax2, ax3, ax4]:
    ax.set_ylim(0, 300)
    ax.set_ylabel("Pumpvolumen [L/min]")

for ax in [ax1, ax2, ax3, ax4]:
    ax.set_xlim(start_time, end_time)
    ax.grid(ls=":")

for ax in [ax1, ax2, ax3]:
    ax.set_xticklabels([])

plt.savefig(path + r"\Pumptest_ganglinien.png")
plt.show()

# %%
trendline_functions.plot_groundwater(
    start_time=start_time,
    end_time=end_time,
    line_data=[
        {"x": obs_data["KB08-02"]["Timestamp"], "y": obs_data["KB08-02"]["Depth_corrected"], "label": "KB08-02", "color": "tab:blue"},
        {"x": obs_data["KB08-05"]["Timestamp"], "y": obs_data["KB08-05"]["Depth_corrected"], "label": "KB08-05", "color": "tab:red"},
    ],
    bar_data=[
        {"start": pump_data["Start"], "end": pump_data["End"], "height": pump_data["Volumen"], "label": "Pumping", "color": "steelblue"},
    ],
    title="Grundwasserspiegelmessungen"
)

# %%
plt.plot(obs_data_ref["KB08-05"].Depth)
# %%
IDX_REF_VAL = 0
# Convert depth of water column to absolute height
for well in obs_wells:
    ref_time = ref_pts["Timestamp"].iloc[IDX_REF_VAL]
    ref_true = ref_pts[well].iloc[IDX_REF_VAL]
    
    # Filter op timestamps voor ref_time, pak laatste non-NaN
    mask = obs_data_ref[well]["Timestamp"] <= ref_time
    ref_measured = obs_data_ref[well].loc[mask, "Depth"].dropna().iloc[-1]
    
    offset = ref_true - ref_measured
    obs_data_ref[well]["Depth_corrected"] = obs_data_ref[well]["Depth"] + offset

start_time = pd.to_datetime("27.01.2026 13:30")
end_time = pd.to_datetime("20.05.2026 12:00")

fig = plt.figure(figsize=(10, 10))
gs = gridspec.GridSpec(4, 1, hspace=.35)

ax1 = plt.subplot(gs[0:2])
for well, c in zip(obs_wells, ["#2C7BB6", "#D7191C", "#FDAE61"]):
    ax1.plot(
        obs_data_ref[well]["Timestamp"],
        obs_data_ref[well]["Depth_corrected"],
        color=c,
            label=f"{well} ({okr[well]:.2f} m ü.M.)",
    )
    ax1.scatter(
        ref_pts["Timestamp"],
        ref_pts[well],
        edgecolors=c,
        facecolors="none",
        marker="o",
        s=50
    )
ax1.axhline(406.869, ls="--", lw=0.75, c="k")
ax1.set_ylabel("Grundwasserspiegel [m ü.M.]")
ax1.set_title("Grundwasserspiegel in den Observationsstellen")
ax1.legend(loc="lower right")

for ax in [ax1]:
    ax.set_xlim(start_time, end_time)
    ax.grid(ls=":")
    ax.set_ylim(405, 408)


plt.savefig(path + r"\Referenz_ganglinien.png")
plt.show()
#%%
start_time = pd.to_datetime("20.05.2026 6:30")
end_time = pd.to_datetime("22.05.2026 18:00")
fig = plt.figure(figsize=(10, 13))
gs = gridspec.GridSpec(5, 1, hspace=.35)

ax1 = plt.subplot(gs[0:2])
ax1.scatter(pump_abstiche.Timestamp, pump_abstiche["KB08-03"], label="KB08-03")
ax1.scatter(pump_abstiche.Timestamp, pump_abstiche["KB08-04"], label="KB08-04 (versandet)")
# ax1.axhline(406.869, ls="--", lw=0.75, c="k")
ax1.grid(ls=":")
ax1.invert_yaxis()
ax1.set_ylabel("Abstich [m ab OKR]")
ax1.set_title("Absenkung in den Pumpstellen")
ax1.legend(loc="lower right")
ax2 = plt.subplot(gs[2])
for _, row in pump_data[pump_data["Pumpstelle"] == "KB08-04"].iterrows():
    ax2.bar(
        row["Start"],
        row["Volumen"],
        width=(row["End"] - row["Start"]).total_seconds() / 86400,
        align="edge",
        color="#1A9641"
    )
ax2.set_title("Pumpstelle KB08-04")

ax3 = plt.subplot(gs[3])
for _, row in pump_data[pump_data["Pumpstelle"] == "KB08-03"].iterrows():
    ax3.bar(
        row["Start"],
        row["Volumen"],
        width=(row["End"] - row["Start"]).total_seconds() / 86400,
        align="edge",
        color="#7B3294"
    )
ax3.set_title("Pumpstelle KB08-03")

ax4 = plt.subplot(gs[4])

ax4.bar(
    bins["Start"],
    bins["Volumen"],
    width=(bins["End"] - bins["Start"]).dt.total_seconds() / 86400,
    align="edge",
    color="#333333"
)
ax4.set_title("Gesamtes Pumpvolumen")

for ax in [ax1, ax2, ax3, ax4]:
    ax.set_xlim(start_time, end_time)
    if ax != ax4:
        ax.set_xticklabels([])
plt.savefig(path + r"\Pumpbrunnen_ganglinien.png")
plt.show()