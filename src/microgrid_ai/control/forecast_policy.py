from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple
import numpy as np
import pandas as pd

from microgrid_ai.config import BuildingConfig
from microgrid_ai.thermal import simple_thermostat_control

@dataclass
class ForecastInformedController:
    """
    A fast 'MPC-ish' controller that uses a lookahead horizon of forecasts.

    It chooses charge/discharge based on:
    - price quantiles in the next H steps (cheap vs expensive)
    """
    horizon_steps: int = 16  # 4 hours @ 15min
    high_q: float = 0.75

    def decide_kw(
        self,
        t_idx: int,
        df: pd.DataFrame,
        forecast: pd.DataFrame,
        dt_hours: float,
        soc_kwh: float,
        soc_min_kwh: float,
        soc_max_kwh: float,
        max_charge_kw: float,
        max_discharge_kw: float,
    ) -> float:
        # forecast is aligned to df index and includes load_kw_f
        price_now = float(df.iloc[t_idx]["price_per_kwh"])
        H = self.horizon_steps
        end = min(len(df), t_idx + H)

        future_prices = df.iloc[t_idx:end]["price_per_kwh"].to_numpy(dtype=float)
        if len(future_prices) < 3:
            return 0.0

        low_th = float(np.quantile(future_prices, self.low_q))
        high_th = float(np.quantile(future_prices, self.high_q))

        # Main logic
        if price_now >= high_th and soc_kwh > soc_min_kwh:
            return +max_discharge_kw
        if price_now <= low_th and soc_kwh < soc_max_kwh:
            return -max_charge_kw

        # Middle case: gently steer based on relative future extremes
        future_max = float(np.max(future_prices))
        future_min = float(np.min(future_prices))
        # If prices likely to rise soon, charge a bit
        if (future_max - price_now) > 0.06 and soc_kwh < soc_max_kwh:
            return -0.5 * max_charge_kw
        # If prices likely to drop soon, discharge a bit (if you have energy)
        if (price_now - future_min) > 0.06 and soc_kwh > soc_min_kwh:
            return +0.5 * max_discharge_kw

        return 0.0

    def explain(
        self,
        t_idx: int,
        df: pd.DataFrame,
        forecast: pd.DataFrame,
        dt_hours: float,
        soc_kwh: float,
        soc_min_kwh: float,
        soc_max_kwh: float,
        max_charge_kw: float,
        max_discharge_kw: float,
    ) -> dict:
        """
        Returns a dict with reason, thresholds, variables used for decision at t_idx.
        Essentially a mirror of decide_kw but returning metadata.
        """
        price_now = float(df.iloc[t_idx]["price_per_kwh"])
        H = self.horizon_steps
        end = min(len(df), t_idx + H)
        
        future_prices = df.iloc[t_idx:end]["price_per_kwh"].to_numpy(dtype=float)
        if len(future_prices) < 3:
            return {"action": "hold", "reason": "End of horizon"}

        low_th = float(np.quantile(future_prices, self.low_q))
        high_th = float(np.quantile(future_prices, self.high_q))

        future_max = float(np.max(future_prices))
        future_min = float(np.min(future_prices))

        variables = {
            "price_now": price_now,
            "future_min_price": future_min,
            "future_max_price": future_max,
            "low_price_th": low_th,
            "high_price_th": high_th,
            "soc_kwh": soc_kwh,
        }

        # Re-eval logic for explanation
        if price_now >= high_th and soc_kwh > soc_min_kwh:
            return {**variables, "action": "discharge", "reason": "Price is high (>= 75th percentile)"}
        
        if price_now <= low_th and soc_kwh < soc_max_kwh:
            return {**variables, "action": "charge", "reason": "Price is low (<= 25th percentile)"}

        if (future_max - price_now) > 0.06 and soc_kwh < soc_max_kwh:
            return {**variables, "action": "charge_slow", "reason": "Price spike expected soon"}
        
        if (price_now - future_min) > 0.06 and soc_kwh > soc_min_kwh:
            return {**variables, "action": "discharge_slow", "reason": "Price drop expected soon"}

        return {**variables, "action": "hold", "reason": "Price is moderate"}

    def decide_with_hvac(
        self,
        t_idx: int,
        df: pd.DataFrame,
        forecast: pd.DataFrame,
        dt_hours: float,
        soc_kwh: float,
        temp_indoor_f: Optional[float],
        soc_min_kwh: float,
        soc_max_kwh: float,
        max_charge_kw: float,
        max_discharge_kw: float,
        building: BuildingConfig,
    ) -> Tuple[float, float]:
        """
        Decide battery and HVAC control.

        Returns:
            (p_batt_kw, hvac_kw) tuple
        """
        # Battery decision (same as before)
        p_batt_kw = self.decide_kw(
            t_idx, df, forecast, dt_hours, soc_kwh,
            soc_min_kwh, soc_max_kwh,
            max_charge_kw, max_discharge_kw
        )

        # HVAC decision: simple thermostat
        hvac_kw = 0.0
        if building.enabled and temp_indoor_f is not None:
            hvac_kw = simple_thermostat_control(
                temp_indoor_f,
                building.temp_target_f,
                building.hvac_kw_max,
                deadband_f=1.0,
            )

        return p_batt_kw, hvac_kw
