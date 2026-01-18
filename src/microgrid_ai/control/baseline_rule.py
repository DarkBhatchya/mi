from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple
import numpy as np
import pandas as pd

from microgrid_ai.config import BuildingConfig
from microgrid_ai.thermal import simple_thermostat_control

@dataclass
class BaselineRuleController:
    """
    Simple heuristic:
    - If price is high, discharge
    - If price is low, charge
    - Else idle
    """
    low_price_quantile: float = 0.30
    high_price_quantile: float = 0.70
    lookback_steps: int = 96  # ~1 day for 15min

    def decide_kw(
        self,
        t_idx: int,
        df: pd.DataFrame,
        soc_kwh: float,
        capacity_kwh: float,
        soc_min_kwh: float,
        soc_max_kwh: float,
        max_charge_kw: float,
        max_discharge_kw: float,
    ) -> float:
        row = df.iloc[t_idx]
        load_kw = float(row["load_kw"])
        price = float(row["price_per_kwh"])

        # rolling price thresholds
        start = max(0, t_idx - self.lookback_steps)
        hist = df.iloc[start:t_idx+1]["price_per_kwh"].to_numpy(dtype=float)
        if len(hist) < 10:
            low_th, high_th = np.quantile(df["price_per_kwh"].to_numpy(), [self.low_price_quantile, self.high_price_quantile])
        else:
            low_th, high_th = np.quantile(hist, [self.low_price_quantile, self.high_price_quantile])

        net_load = load_kw

        # If price high, discharge
        if price >= high_th and soc_kwh > soc_min_kwh:
            return +max_discharge_kw

        # If price low, charge a bit
        if price <= low_th and soc_kwh < soc_max_kwh:
            return -0.6 * max_charge_kw

        return 0.0

    def decide_with_hvac(
        self,
        t_idx: int,
        df: pd.DataFrame,
        soc_kwh: float,
        temp_indoor_f: Optional[float],
        capacity_kwh: float,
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
            t_idx, df, soc_kwh, capacity_kwh,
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
