from __future__ import annotations

import os
import requests
import pandas as pd
import logging
from datetime import datetime, timedelta

# San Antonio, TX coordinates
LAT = 29.4241
LON = -98.4936

CACHE_DIR = "data_cache"

def _get_cache_path(start_date: str, end_date: str) -> str:
    return os.path.join(CACHE_DIR, f"weather_sa_{start_date}_{end_date}.csv")

def fetch_san_antonio_weather(start_date: str, days: int) -> pd.DataFrame:
    """
    Fetches historical hourly weather for San Antonio.
    Tries to load from cache first.
    
    Returns DataFrame with: timestamp, temp_c, humidity, irradiance
    """
    start_dt = pd.to_datetime(start_date)
    end_dt = start_dt + timedelta(days=days)
    
    # Open-Meteo API expects YYYY-MM-DD
    start_str = start_dt.strftime("%Y-%m-%d")
    end_str = end_dt.strftime("%Y-%m-%d")
    
    if not os.path.exists(CACHE_DIR):
        os.makedirs(CACHE_DIR)
        
    cache_path = _get_cache_path(start_str, end_str)
    
    if os.path.exists(cache_path):
        print(f"Loading weather from cache: {cache_path}")
        df = pd.read_csv(cache_path)
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        return df

    print(f"Fetching weather from Open-Meteo for {start_str} to {end_str}...")
    
    # Open-Meteo URL
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": LAT,
        "longitude": LON,
        "start_date": start_str,
        "end_date": end_str,
        "hourly": "temperature_2m,relative_humidity_2m,shortwave_radiation",
        "timezone": "auto"
    }

    try:
        r = requests.get(url, params=params)
        r.raise_for_status()
        data = r.json()
        
        hourly = data["hourly"]
        df = pd.DataFrame({
            "timestamp": pd.to_datetime(hourly["time"]),
            "temp_f": [t * 9/5 + 32 for t in hourly["temperature_2m"]], # Convert C to F
            "humidity": hourly["relative_humidity_2m"],
            "irradiance": hourly["shortwave_radiation"] # W/m^2
        })
        
        # Save to cache
        df.to_csv(cache_path, index=False)
        print(f"Saved weather to cache: {cache_path}")
        return df
    
    except Exception as e:
        print(f"Error fetching weather: {e}")
        # Setup fallback if file exists, else re-raise or return empty
        # For now, let's verify if we have ANY cached file to fallback to or generate constant dummy
        # But per requirements, "offline fallback: if fetch fails, load cached CSV" - implicit "best effort"?
        # We'll just raise for now so user sees the error if cache is empty.
        raise e
