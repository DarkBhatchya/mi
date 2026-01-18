from __future__ import annotations

from typing import Dict
import numpy as np
import pandas as pd

def summarize_timeseries(ts: pd.DataFrame) -> Dict[str, float]:
    """Extra metrics from the simulator output."""
    grid = ts["grid_power_kw"].to_numpy(dtype=float)
    dt_hours = (pd.to_datetime(ts["timestamp"]).diff().dt.total_seconds().median() or 900.0) / 3600.0

    import_kwh = float(np.sum(np.clip(grid, 0.0, None) * dt_hours))
    export_kwh = float(np.sum(np.clip(-grid, 0.0, None) * dt_hours))
    batt_cycles_approx = float((ts["p_batt_kw"].abs().to_numpy(dtype=float).sum() * dt_hours) / (2 * (ts["soc_kwh"].max() - ts["soc_kwh"].min() + 1e-9)))


    return {
        "import_kwh": import_kwh,
        "export_kwh": export_kwh,
        "batt_cycles_approx": batt_cycles_approx,
    }


def get_top_peak_windows(ts: pd.DataFrame, top_n: int = 5) -> pd.DataFrame:
    """Identify top N peak grid import windows."""
    # ensure grid_power_kw is numeric
    ts = ts.copy()
    ts["grid_power_kw"] = pd.to_numeric(ts["grid_power_kw"], errors="coerce").fillna(0.0)
    
    # sort by grid import descending
    peak_rows = ts.nlargest(top_n, "grid_power_kw")
    
    # only include columns that exist in the dataframe
    output_cols = ["timestamp", "grid_power_kw", "load_kw"]
    if "soc_kwh" in peak_rows.columns:
        output_cols.append("soc_kwh")
    return peak_rows[output_cols]


def get_recommendations(row: pd.Series, max_load: float) -> list[str]:
    """Generate plain-English actions based on a peak row."""
    # Logic:
    # 1. High Load -> Pre-cool
    # 2. Peak nearing limit -> Discharge battery
    # 3. General -> Shift loads
    
    recs = []
    
    load = float(row.get("load_kw", 0.0))
    # thresholds (simple heuristics)
    if load > 0.9 * max_load:
        recs.append("🌡️ **Pre-cool earlier:** High thermal load detected. Pre-cool the building 1-2 hours before this peak.")
        recs.append("❄️ **Stagger HVAC:** Avoid turning on all chillers simultaneously.")
        
    if load > 50.0:
        recs.append("🔋 **Deploy Storage:** Use battery or thermal storage to cap this evening peak.")
        
    recs.append("⚡ **Shift Flexible Loads:** Delay EV charging or water heating until after 8 PM.")
    
    return recs[:3] # Return top 3

