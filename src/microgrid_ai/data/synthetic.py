from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple
import numpy as np
import pandas as pd

@dataclass(frozen=True)
class SyntheticParams:
    seed: int = 7
    base_load_kw: float = 45.0 # Base load for consistent consumption
    occupancy_peak_kw: float = 28.0 # Occupancy contribution during school hours
    hvac_cooling_kw_per_f: float = 1.4 # HVAC response to temperature (approx 2.5/1.8)
    hvac_cooling_threshold_f: float = 68.0 # Cooling starts above 68°F
    daily_load_amp_kw: float = 0.0 # Deprecated in favor of component model

    price_base_per_kwh: float = 0.085
    price_spike_per_kwh: float = 0.025 # Summer peak hour premium (3pm-7pm weekdays)
    noise_frac: float = 0.04 # Noise for realistic variation

    # Tariff mode configuration
    tariff_mode: str = "cps_llp"  # "cps_llp" or "tou_stress"
    enable_random_spikes: bool = False  # Optional stress test feature

def make_synthetic_timeseries(
    start: str = "2026-01-01",
    days: int = 14,
    freq: str = "15min",
    params: SyntheticParams = SyntheticParams(),
    weather_df: pd.DataFrame | None = None,
    electricity_price: float | None = None,
    tariff_mode: str | None = None,
    enable_random_spikes: bool = False
) -> pd.DataFrame:
    """
    Returns a DataFrame with:
      timestamp (UTC-naive), load_kw, price_per_kwh
      plus weather columns if weather_df is provided.

    Args:
        tariff_mode: "cps_llp" for published CPS tariff, "tou_stress" for stress test
        enable_random_spikes: Enable random load/price spikes (stress test feature)
    """
    from dataclasses import replace

    # Apply parameter overrides
    if electricity_price is not None:
        params = replace(params, price_base_per_kwh=electricity_price, price_spike_per_kwh=0.0)

    if tariff_mode is not None:
        params = replace(params, tariff_mode=tariff_mode)

    if enable_random_spikes:
        params = replace(params, enable_random_spikes=True)

    rng = np.random.default_rng(params.seed)
    idx = pd.date_range(start=start, periods=int(pd.Timedelta(days=days) / pd.Timedelta(freq)), freq=freq)
    df = pd.DataFrame({"timestamp": idx})

    t = (df["timestamp"] - df["timestamp"].iloc[0]).dt.total_seconds().to_numpy() / 3600.0
    hour = (df["timestamp"].dt.hour + df["timestamp"].dt.minute / 60.0).to_numpy()
    dow = df["timestamp"].dt.dayofweek.to_numpy()

    # Merge weather if available
    if weather_df is not None:
        # Interpolate weather to match freq
        # Assumes weather_df has hourly timestamps
        
        # Ensure timestamp match
        w_df = weather_df.copy()
        if "timestamp" in w_df.columns:
            w_df = w_df.set_index("timestamp")
        
        # Reindex to target frequency
        # We need to handle potential mismatch in range
        # We'll reindex to the union, interpolate, then select our range
        combined_idx = idx.union(w_df.index).sort_values()
        w_df = w_df.reindex(combined_idx)
        w_df = w_df.interpolate(method="time")
        w_df = w_df.reindex(idx)
        
        # Copy back to df
        if "temp_f" in w_df.columns:
            df["temp_f"] = w_df["temp_f"].values
        if "humidity" in w_df.columns:
            df["humidity"] = w_df["humidity"].values
        if "humidity" in w_df.columns:
            df["humidity"] = w_df["humidity"].values
    else:
        # Generate synthetic weather to satisfy schema
        # Simple synthetic San Antonio-ish weather
        # Temp: Daily cycle 10C - 25C (winter) or 25C - 38C (summer)
        # We will just do a simple January-like cycle
        t_cycle = 0.5 * (1 + np.sin(2 * np.pi * (hour - 15) / 24.0)) # peak at 3pm
        df["temp_f"] = 50.0 + 40.0 * t_cycle + 5.0 * rng.normal(size=len(df))
        
        # Humidity: inverse to temp
        df["humidity"] = 80.0 - 40.0 * t_cycle + 5.0 * rng.normal(size=len(df))
        df["humidity"] = np.clip(df["humidity"], 20, 100)

    
    # 1. Base Load (Always on)
    base_load = np.full(len(df), params.base_load_kw)
    
    # 2. Occupancy Load (School hours: M-F, 7am-6pm roughly)
    # Simple schedule shape
    is_weekday = (dow < 5).astype(float)
    # Smooth step function for occupancy
    # logistic function centers at 8am (start) and 5pm (end)
    def sigmoid(x, c, k): return 1 / (1 + np.exp(-k * (x - c)))
    
    occ_shape = sigmoid(hour, 7.5, 2.0) * (1 - sigmoid(hour, 17.5, 2.0))
    occupancy = params.occupancy_peak_kw * occ_shape * is_weekday
    
    # 3. HVAC Load
    # If we have temp_f, use it. Else fall back to proxy
    if "temp_f" in df.columns:
        # Cooling demand: max(0, temp - threshold) * scaling
        temp = df["temp_f"].values
        cooling_demand = np.maximum(0.0, temp - params.hvac_cooling_threshold_f)
        hvac = cooling_demand * params.hvac_cooling_kw_per_f
    else:
        # Should not reach here due to fallback above, but safety
        hvac = np.zeros(len(df))
        
    total_load = base_load + occupancy + hvac
    
    # Add noise
    total_load *= (1 + params.noise_frac * rng.normal(size=len(df)))

    # Load spikes - only if stress test mode is enabled
    if params.enable_random_spikes:
        spike_prob = 0.002  # Small probability for occasional peaks
        spikes = (rng.random(len(df)) < spike_prob).astype(float) * (8 + 12 * rng.random(len(df)))
        total_load += spikes

    # Tariff-based pricing
    is_weekday = (dow < 5).astype(float)
    is_peak_hour = ((hour >= 15) & (hour < 19)).astype(float)  # 3pm-7pm

    if params.tariff_mode == "cps_llp":
        # CPS Energy Large L&P Published Tariff (Conservative, Realistic)
        # Base energy price: $0.085/kWh (average commercial rate)
        # Peak hour premium: $0.025/kWh during 3pm-7pm weekdays
        # No random spikes - published rates only
        peak_multiplier = is_weekday * is_peak_hour
        price = params.price_base_per_kwh + params.price_spike_per_kwh * peak_multiplier

    elif params.tariff_mode == "tou_stress":
        # Time-of-Use Stress Test Mode (Aggressive, Synthetic)
        # Higher peak premiums + random price volatility
        peak_multiplier = is_weekday * is_peak_hour
        price = params.price_base_per_kwh + params.price_spike_per_kwh * 2.0 * peak_multiplier

        # Add random price spikes (rare events) in stress test mode
        if params.enable_random_spikes:
            spike = (rng.random(len(df)) < 0.02).astype(float) * (0.10 + 0.10 * rng.random(len(df)))
            price = price + spike
    else:
        # Default to cps_llp if unknown mode
        peak_multiplier = is_weekday * is_peak_hour
        price = params.price_base_per_kwh + params.price_spike_per_kwh * peak_multiplier

    price = np.clip(price, 0.04, 0.60)

    df["load_kw"] = np.clip(total_load, 10.0, None)
    df["price_per_kwh"] = price

    # Save load components for demand response
    df["base_kw"] = base_load
    df["occupancy_kw"] = occupancy
    df["hvac_kw_passive"] = hvac  # Passive HVAC (temp-driven, not controlled)

    return df

def train_test_split_time(df: pd.DataFrame, train_frac: float = 0.7) -> Tuple[pd.DataFrame, pd.DataFrame]:
    n = len(df)
    cut = int(n * train_frac)
    return df.iloc[:cut].reset_index(drop=True), df.iloc[cut:].reset_index(drop=True)

def generate_from_monthly_totals(
    year: int = 2025,
    csv_path: str | None = None,
    params: SyntheticParams = SyntheticParams()
) -> pd.DataFrame:
    """
    Generates a full year (or provided range in CSV) of 15-min data,
    calibrated so that the sum of load_kw matches the monthly totals in the CSV.
    """
    import os
    if csv_path is None:
        csv_path = os.path.join(os.path.dirname(__file__), "monthly_baseline_2025.csv")
    
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"Monthly baseline CSV not found at {csv_path}")

    baseline_df = pd.read_csv(csv_path)
    baseline_df["Month"] = pd.to_datetime(baseline_df["Month"])
    
    full_df_list = []
    
    # Sort just in case
    baseline_df = baseline_df.sort_values("Month")

    for _, row in baseline_df.iterrows():
        month_start = row["Month"]
        # Only process if year matches, or if we want to ignore year match? 
        # The prompt implies using the sample data (labeled 2025) as baseline.
        if month_start.year != year:
             continue

        days_in_month = month_start.days_in_month
        month_str = month_start.strftime("%Y-%m-%d")
        
        # Generate raw synthetic profile
        # Use simple params to get the shape
        chunk_df = make_synthetic_timeseries(
            start=month_str,
            days=days_in_month,
            freq="15min",
            params=params
        )
        
        # Calculate current total energy
        # Power (kW) * time (h) = Energy (kWh)
        # 15 min = 0.25 hours
        current_kwh = chunk_df["load_kw"].sum() * 0.25
        
        target_kwh = row["Electricity_kWh"]
        
        if current_kwh > 1e-3:
            scale_factor = target_kwh / current_kwh
            chunk_df["load_kw"] *= scale_factor
            
            # Scale components roughly too (though they might not perfectly sum to load_kw due to noise/spikes)
            # This is "good enough" for baseline visualization
            if "base_kw" in chunk_df.columns:
                chunk_df["base_kw"] *= scale_factor
            if "occupancy_kw" in chunk_df.columns:
                chunk_df["occupancy_kw"] *= scale_factor
            if "hvac_kw_passive" in chunk_df.columns:
                chunk_df["hvac_kw_passive"] *= scale_factor
        
        full_df_list.append(chunk_df)
    
    if not full_df_list:
        raise ValueError(f"No data generated for year {year} from {csv_path}")
        
    final_df = pd.concat(full_df_list, ignore_index=True)
    return final_df
