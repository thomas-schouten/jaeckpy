# %%
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from datetime import datetime

# %%
file = r"\\jaeckli.local\dfs\Mitarbeiter\Proj\CH\ZH\Zürich\241049 Freilagerstr. 28 40, Hydro\3 Untersuchungen\241049 Pumpen.xlsx"
pump_data = pd.read_excel(file, header=7, sheet_name="Tabelle1")
obs_data = pd.read_excel(file, header=2, sheet_name="Tabelle2")

# %%
plt.plot(pump_data["Pumpvolumen KB08-03"])
#%%
OKR_obs = {
    "KB08-02": 410.34,
    "KB08-05": 410.10,
    "KB10-01": 410.70,
}

print(obs_data.columns)

vlines = [
    datetime(2026, 5, 20, 9, 24),
    datetime(2026, 5, 20, 16, 51),
    datetime(2026, 5, 21, 9, 45),
]
colors = ["#4C72B0", "#DD8452", "#C44E52"]

for i in [1]:
    fig, ax = plt.subplots(figsize=(8,8))
    
    if i == 0:
        for col, color in zip(["KB08-03", "KB08-04"], colors):
            ax.scatter(pump_data.Timestamp, -1 * pump_data[col], s=15, alpha=0.5, color=color, zorder=3)
            ax.plot(pump_data.Timestamp, -1 * pump_data[col].interpolate(),
                    marker='o', markersize=2, lw=0.8, color=color, label=col, zorder=2)
                    
    if i == 1:
        for col, color in zip(["KB08-02", "KB08-05", "KB10-01"], colors):
            # filter to only rows where this column has a value
            mask = obs_data[col].notna()
            diff = OKR_obs[col] - obs_data.loc[mask, col]
            ts = obs_data.Timestamp[mask]
            
            ax.scatter(ts, diff, s=15, alpha=0.5, color=color, zorder=3)
            ax.plot(ts, diff,
                    marker='o', markersize=2, lw=0.8, color=color, label=col, zorder=2)

    for vt, lbl in zip(vlines, vline_labels):
        ax.axvline(vt, color='black', lw=1.2, ls='--')

    ax.set_ylabel("Grundwasserspiegel [m ü.M.]")
    ax.set_xlabel("Timestamp")
    ax.grid(ls=":", alpha=0.6)
    ax.legend(fontsize=12, loc="lower left")
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%d.%m %H:%M'))
    plt.xticks(rotation=45, ha='right')
    title = "Absenkung Pumpstellen" if i == 0 else "Absenkung Messstellen"
    fig.suptitle(title)
    plt.tight_layout()
    plt.show()
# %%
