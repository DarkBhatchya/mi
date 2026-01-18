from __future__ import annotations

import numpy as np
import pandas as pd

def add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    """Adds common cyclical time features used by simple regressors."""
    out = df.copy()
    ts = pd.to_datetime(out["timestamp"])
    hour = ts.dt.hour + ts.dt.minute / 60.0
    dow = ts.dt.dayofweek

    out["hour"] = hour
    out["dow"] = dow

    out["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
    out["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
    out["dow_sin"] = np.sin(2 * np.pi * dow / 7.0)
    out["dow_cos"] = np.cos(2 * np.pi * dow / 7.0)
    out["is_weekend"] = (dow >= 5).astype(int)
    return out

def add_lag_feature(df: pd.DataFrame, col: str, lag_steps: int, freq_minutes: int) -> pd.DataFrame:
    """Adds lag_{steps} feature for a column."""
    out = df.copy()
    out[f"{col}_lag_{lag_steps}"] = out[col].shift(lag_steps)
    # fill missing with forward/back fill to keep MVP running
    out[f"{col}_lag_{lag_steps}"] = out[f"{col}_lag_{lag_steps}"].bfill().ffill()
    return out

def add_rolling_features(df: pd.DataFrame, col: str, window_steps: int) -> pd.DataFrame:
    """Adds rolling mean and std for a column."""
    out = df.copy()
    # Shift by 1 to avoid data leakage (rolling of *past* values)
    # We want features at time t to be based on t-1, t-2...
    # But often in these simple setups, we assume 'col' is the target history which is known up to t-1?
    # Actually, if 'col' is "load_kw" (the target), we must be careful.
    # The standard way for autoregressive features:
    # We take the column, shift it by sufficient amount so we don't peek.
    # If we are effectively doing 1-step ahead forecast, we can use data up to t-1.
    # Ideally, we calculate rolling on the *shifted* series (lag 1).
    
    # Let's compute rolling stats on the 1-step lagged series
    lagged = out[col].shift(1)
    
    out[f"{col}_roll_mean_{window_steps}"] = lagged.rolling(window=window_steps).mean()
    out[f"{col}_roll_std_{window_steps}"] = lagged.rolling(window=window_steps).std()
    
    # Fill NAs
    out[f"{col}_roll_mean_{window_steps}"] = out[f"{col}_roll_mean_{window_steps}"].bfill().ffill()
    out[f"{col}_roll_std_{window_steps}"] = out[f"{col}_roll_std_{window_steps}"].bfill().ffill().fillna(0.0)
    
    return out

def add_trend_feature(df: pd.DataFrame, col: str, step_gap: int) -> pd.DataFrame:
    """Adds trend: value(t-1) - value(t-1-step_gap)."""
    out = df.copy()
    lag1 = out[col].shift(1)
    lag_gap = out[col].shift(1 + step_gap)
    out[f"{col}_trend_{step_gap}"] = lag1 - lag_gap
    out[f"{col}_trend_{step_gap}"] = out[f"{col}_trend_{step_gap}"].bfill().ffill().fillna(0.0)
    return out

def add_weather_features(df: pd.DataFrame, temp_col: str = "temp_c") -> pd.DataFrame:
    """
    Adds weather-derived features if temp_col exists.
    - temp lags
    - temp rolling stats
    """
    out = df.copy()
    if temp_col not in out.columns:
        return out
    
    # Lagged temperature (we assume good forecast available, or we use actuals as 'forecast')
    # Use 0-lag for weather if we assume we have a perfect weather forecast (common assumption in this context)
    # But to be safe/realistic for a regressor trained on history, we might treat it as a known exogenous variable.
    # If the model is 'predicting load at time t', it can use 'temp at time t'.
    
    # We'll just pass raw temp, and maybe some rolling history of temp (thermal inertia).
    # add rolling mean of temp to capture building thermal mass?
    
    # Rolling mean over last 4 hours (16 steps)
    out[f"{temp_col}_roll_mean_16"] = out[temp_col].rolling(window=16).mean().bfill().ffill().fillna(0.0)
    
    # Squared temp for non-linearity (cooling/heating)
    out[f"{temp_col}_sq"] = out[temp_col] ** 2
    
    return out
