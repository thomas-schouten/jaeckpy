# %%
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
import pandas as pd
import jfunc

# %%
# Set path to 
path = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\Zürich\241049 Freilagerstr. 28 40, Hydro\3 Untersuchungen"

# Load hand measurements and well metadata
wells, measurements = jfunc.parse_gwsp_handmessungen(path + r"\241049 GWSP Messungen1.xlsx")

# Load logger data
logger_data = jfunc.load_logger_data(path + r"\Logger\Rohdaten", wells.keys())

# Load pump data
pump_data = pd.read_excel(path + r"\241049 GWSP Messungen1.xlsx", sheet_name="Pumpvolumen")

# %%
# Apply correction
logger_data_corr = jfunc.linear_depth_correction(logger_data, measurements, ref_indices=2)

# %%
logger_data_corr["KB08-02_a"]

# %%
start_time = pd.to_datetime("20.05.2026 9:30")
end_time = pd.to_datetime("26.05.2026 5:00")

fig = plt.figure(figsize=(10, 10))
gs = gridspec.GridSpec(4, 1, hspace=.35)

ax1 = plt.subplot(gs[0:2])
for well in wells.keys():
    ax1.plot(
        logger_data_corr[well+"_b"]["datetime"],
        logger_data_corr[well+"_b"]["gw_table"],
        label=f"{well} ({wells[well]["OKR"]:.2f} m ü.M.)",
    )
for well in wells.keys():
    ax1.scatter(
        measurements["datetime"],
        measurements[f"{well}_kote"],
        # facecolors="none",
        marker="o",
        s=50
    )
ax1.set_ylabel("Grundwasserspiegel [m ü.M.]")
ax1.set_title("Grundwasserspiegel in den Observationsstellen")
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

for ax in [ax2, ax3]:
    ax.set_ylim(0, 220)
    ax.set_ylabel("Pumpvolumen [L/min]")

for ax in [ax1, ax2, ax3]:
    ax.set_xlim(start_time, end_time)
    ax.grid(ls=":")

for ax in [ax1, ax2]:
    ax.set_xticklabels([])

plt.show()
# %%
measurements