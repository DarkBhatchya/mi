from __future__ import annotations

import pandas as pd

REQUIRED_COLS = ["timestamp", "load_kw", "price_per_kwh"]

def load_timeseries_csv(path: str) -> pd.DataFrame:
    """
    Load your real dataset later.

    Expected columns:
      - timestamp (parseable datetime)
      - load_kw
      - price_per_kwh

    Keep the same schema as synthetic so the rest of the pipeline doesn't change.
    """
    df = pd.read_csv(path)
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"CSV missing columns: {missing}. Found: {list(df.columns)}")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").reset_index(drop=True)
    return df[REQUIRED_COLS].copy()
