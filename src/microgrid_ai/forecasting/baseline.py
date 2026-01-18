from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple, Optional, Any
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

# Ridge is the only supported model

from microgrid_ai.forecasting.features import (
    add_time_features, 
    add_lag_feature, 
    add_rolling_features, 
    add_trend_feature,
    add_weather_features
)

def _make_xy(df: pd.DataFrame, target: str, freq_minutes: int) -> Tuple[np.ndarray, np.ndarray, pd.DataFrame]:
    feat = add_time_features(df)
    
    # Add weather features (assumed exogenous/known)
    feat = add_weather_features(feat)
    
    # --- Feature Engineering ---
    # 1 step (15m), 4 steps (1h), 96 steps (24h)
    lags = [1, 4, int((24 * 60) / freq_minutes)]
    
    for lag in lags:
        feat = add_lag_feature(feat, target, lag_steps=lag, freq_minutes=freq_minutes)
    
    # Rolling stats (window=4 => 1 hour)
    feat = add_rolling_features(feat, target, window_steps=4)
    
    # Trend (compare to 1 hour ago)
    feat = add_trend_feature(feat, target, step_gap=4)

    # Collect feature columns
    feature_cols = [
        "hour_sin", "hour_cos", "dow_sin", "dow_cos", "is_weekend",
    ]
    
    # Add generated dynamic feature names
    for lag in lags:
        feature_cols.append(f"{target}_lag_{lag}")
    feature_cols.append(f"{target}_roll_mean_4")
    feature_cols.append(f"{target}_roll_std_4")
    feature_cols.append(f"{target}_trend_4")
    
    # Add weather columns if they exist
    potential_weather_cols = ["temp_c", "temp_c_roll_mean_16", "temp_c_sq", "humidity"]
    for wc in potential_weather_cols:
        if wc in feat.columns:
            feature_cols.append(wc)

    # Ensure all cols exist
    missing = [c for c in feature_cols if c not in feat.columns]
    if missing:
        # Should not happen if features.py is correct
        raise ValueError(f"Missing columns: {missing}")

    X = feat[feature_cols].to_numpy(dtype=float)
    y = df[target].to_numpy(dtype=float)
    
    # Return features dataframe for debugging/inspection if needed
    return X, y, feat[["timestamp"] + feature_cols]

@dataclass
class Forecaster:
    """Generic forecaster supporting Ridge, LightGBM, XGBoost."""
    freq_minutes: int = 15
    model_type: str = "ridge"
    params: Dict[str, Any] = field(default_factory=dict)
    
    def __post_init__(self) -> None:
        if self.model_type == "ridge":
            alpha = self.params.get("alpha", 1.0)
            self.model = Ridge(alpha=alpha)
        
        else:
            raise ValueError(f"Only 'ridge' model is supported. Got: {self.model_type}")

    def fit(self, df_train: pd.DataFrame, target: str) -> None:
        X, y, _ = _make_xy(df_train, target=target, freq_minutes=self.freq_minutes)
        
        # Ridge does not handle NaNs, and our lags/rolling features produce them
        mask = ~np.isnan(X).any(axis=1)
        X = X[mask]
        y = y[mask]
        
        self.model.fit(X, y)

    def predict(self, df_future: pd.DataFrame, target: str, df_history_for_lag: pd.DataFrame) -> np.ndarray:
        # To compute lag features for future rows, we concat history + future then slice
        df_all = pd.concat([df_history_for_lag, df_future], ignore_index=True)
        X_all, _, _ = _make_xy(df_all, target=target, freq_minutes=self.freq_minutes)
        X_future = X_all[-len(df_future):]
        
        # Fill NaNs for Ridge
        X_future = np.nan_to_num(X_future, nan=0.0)
        
        pred = self.model.predict(X_future)
        return np.clip(pred, 0.0, None)

@dataclass
class MultiForecaster:
    """Wrapper to forecast load."""
    freq_minutes: int = 15
    model_type: str = "ridge"
    
    def __post_init__(self) -> None:
        # We can pass specific params here if needed
        self.load_f = Forecaster(freq_minutes=self.freq_minutes, model_type=self.model_type)

    def fit(self, df_train: pd.DataFrame) -> None:
        self.load_f.fit(df_train, target="load_kw")

    def predict(self, df_future: pd.DataFrame, df_history_for_lag: pd.DataFrame) -> Dict[str, np.ndarray]:
        load_pred = self.load_f.predict(df_future, target="load_kw", df_history_for_lag=df_history_for_lag)
        return {"load_kw": load_pred}

def mae(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.mean(np.abs(y_true - y_pred)))

def rmse(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
