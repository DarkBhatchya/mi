from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class BatteryConfig:
    enabled: bool = True
    capacity_kwh: float = 200.0
    soc_min_frac: float = 0.10
    soc_max_frac: float = 0.95
    max_charge_kw: float = 100.0
    max_discharge_kw: float = 100.0
    eff_charge: float = 0.95
    eff_discharge: float = 0.95
    soc_init_frac: float = 0.50

@dataclass(frozen=True)
class GridConfig:
    feed_in_tariff_frac: float = 0.50  # export revenue = price * this fraction
    allow_export: bool = True

@dataclass(frozen=True)
class SimConfig:
    dt_minutes: int = 15
    outage_probability_per_day: float = 0.0  # set >0 to test outages
    outage_duration_minutes: int = 120

@dataclass(frozen=True)
class ForecastConfig:
    horizon_steps: int = 16  # 16*15min = 4 hours lookahead

@dataclass(frozen=True)
class BuildingConfig:
    """Configuration for building thermal model (demand response / pre-cooling)."""
    enabled: bool = False
    # Thermal model parameters (first-order RC model)
    tau_hours: float = 4.0  # building thermal time constant (hours)
    k_cool_degf_per_kwh: float = 0.9  # cooling efficiency (degf per kwh)

    # comfort constraints - legacy/fallback (used when occupancy_aware=false)
    temp_min_f: float = 70.0  # minimum indoor temperature (°F)
    temp_max_f: float = 75.0  # Maximum indoor temperature (°F)
    temp_target_f: float = 72.5  # Target temperature for baseline thermostat (°F)
    temp_init_f: float = 72.5  # Initial indoor temperature (°F)

    # occupancy-aware comfort bands (new)
    occupancy_aware_comfort: bool = True  # enable occupancy-based comfort bands

    # occupied comfort band (weekdays 08:00-17:00)
    temp_min_occ_f: float = 70.0  # 70°F
    temp_max_occ_f: float = 73.4  # 73.4°F
    temp_target_occ_f: float = 72.0  # 72°F (teacher preference)

    # unoccupied comfort band (all other times)
    temp_min_unocc_f: float = 68.0  # 68°F
    temp_max_unocc_f: float = 78.8  # 78.8°F
    temp_target_unocc_f: float = 76.0  # 76°F

    # hard safety limits (always enforced)
    temp_min_hard_f: float = 60.0  # Equipment safety
    temp_max_hard_f: float = 85.0  # Equipment safety

    # pre-cooling strategy (new)
    precool_enabled: bool = False
    precool_start_hour: int = 12  # 12:00 (noon)
    precool_end_hour: int = 15    # 15:00 (3pm)
    precool_delta_f: float = 1.0  # Target cooler end of band (approx 0.5C)
    max_setpoint_rate_f_per_step: float = 0.5  # Anti-chatter smoothing (approx 0.3C)

    # HVAC limits
    hvac_kw_max: float = 50.0  # Maximum HVAC cooling power (kW)
    hvac_ramp_kw_per_step: float = 10.0  # Max HVAC power change per timestep (kW)

    # demand cap (new) - soft constraint for grid import peak control
    demand_cap_enabled: bool = False
    demand_cap_pct_of_baseline: float = 0.90  # 90% of baseline peak
    demand_cap_kw: float = 0.0  # Computed from baseline, or set explicitly
