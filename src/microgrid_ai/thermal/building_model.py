"""
Building thermal model for demand response / pre-cooling simulation.

Implements a simple first-order RC thermal model:
    dT_indoor/dt = (T_outdoor - T_indoor)/tau - k_cool * P_hvac

where:
    - T_indoor: indoor temperature (°C)
    - T_outdoor: outdoor temperature (°C)
    - tau: building thermal time constant (hours)
    - k_cool: cooling efficiency (°C per kWh)
    - P_hvac: HVAC cooling power (kW)
"""

from __future__ import annotations
import numpy as np
import pandas as pd
from typing import Optional


def update_indoor_temp(
    temp_indoor_f: float,
    temp_outdoor_f: float,
    hvac_kw: float,
    tau_hours: float,
    k_cool_degf_per_kwh: float,
    dt_hours: float,
) -> float:
    """
    Update indoor temperature using first-order RC thermal model.

    Args:
        temp_indoor_f: Current indoor temperature (°F)
        temp_outdoor_f: Current outdoor temperature (°F)
        hvac_kw: HVAC cooling power (kW, positive = cooling)
        tau_hours: Building thermal time constant (hours)
        k_cool_degf_per_kwh: Cooling efficiency (°F reduction per kWh of cooling)
        dt_hours: Timestep duration (hours)

    Returns:
        Updated indoor temperature (°F)
    """
    # Temperature change due to outdoor-indoor difference
    dt_passive = dt_hours * (temp_outdoor_f - temp_indoor_f) / tau_hours

    # Temperature change due to HVAC cooling (negative = cooling)
    dt_hvac = -dt_hours * k_cool_degf_per_kwh * hvac_kw

    # Update temperature
    temp_next = temp_indoor_f + dt_passive + dt_hvac

    return temp_next


def compute_comfort_violation(
    temp_indoor_f: float,
    temp_min_f: float,
    temp_max_f: float,
) -> float:
    """
    Compute comfort constraint violation.

    Args:
        temp_indoor_f: Indoor temperature (°F)
        temp_min_f: Minimum comfortable temperature (°F)
        temp_max_f: Maximum comfortable temperature (°F)

    Returns:
        Violation magnitude (°F), 0 if within comfort band
    """
    if temp_indoor_f < temp_min_f:
        return temp_min_f - temp_indoor_f
    elif temp_indoor_f > temp_max_f:
        return temp_indoor_f - temp_max_f
    else:
        return 0.0


def simple_thermostat_control(
    temp_indoor_f: float,
    temp_target_f: float,
    hvac_kw_max: float,
    deadband_f: float = 1.0,
) -> float:
    """
    Simple proportional thermostat controller.

    Args:
        temp_indoor_f: Current indoor temperature (°F)
        temp_target_f: Target temperature (°F)
        hvac_kw_max: Maximum HVAC power (kW)
        deadband_f: Temperature deadband around target (°F)

    Returns:
        HVAC cooling power (kW)
    """
    temp_error = temp_indoor_f - temp_target_f

    if temp_error <= -deadband_f:
        # Too cold, no cooling
        return 0.0
    elif temp_error >= deadband_f:
        # Too hot, proportional cooling
        # Full power at 2*deadband above target
        power_frac = min(1.0, (temp_error - deadband_f) / deadband_f)
        return power_frac * hvac_kw_max
    else:
        # Within deadband, no action
        return 0.0


def decompose_load(
    total_load_kw: float,
    base_kw: float,
    occupancy_kw: float,
    hvac_kw: Optional[float] = None,
) -> dict[str, float]:
    """
    Decompose total load into components.

    Args:
        total_load_kw: Total building load (kW)
        base_kw: Base load (kW)
        occupancy_kw: Occupancy load (kW)
        hvac_kw: HVAC load if known (kW), otherwise inferred

    Returns:
        Dictionary with 'base_kw', 'occupancy_kw', 'hvac_kw'
    """
    if hvac_kw is not None:
        return {
            'base_kw': base_kw,
            'occupancy_kw': occupancy_kw,
            'hvac_kw': hvac_kw,
        }
    else:
        # Infer HVAC from residual
        hvac_kw = max(0.0, total_load_kw - base_kw - occupancy_kw)
        return {
            'base_kw': base_kw,
            'occupancy_kw': occupancy_kw,
            'hvac_kw': hvac_kw,
        }


def is_occupied(timestamp: pd.Timestamp) -> bool:
    """
    Determine if building is occupied at given timestamp.
    Occupied: Weekdays (Mon-Fri) 08:00-17:00
    Unoccupied: All other times including weekends

    Args:
        timestamp: pandas Timestamp to check

    Returns:
        True if occupied, False otherwise
    """
    # Check if weekday (Monday=0, Sunday=6)
    is_weekday = timestamp.dayofweek < 5

    # Check if within occupied hours (8:00 to 17:00)
    hour = timestamp.hour
    is_occupied_hours = 8 <= hour < 17

    return is_weekday and is_occupied_hours


def is_precool_window(timestamp: pd.Timestamp, start_hour: int, end_hour: int) -> bool:
    """
    Check if timestamp is within pre-cooling window on a weekday.

    Args:
        timestamp: pandas Timestamp to check
        start_hour: Start hour for pre-cooling (e.g., 12)
        end_hour: End hour for pre-cooling (e.g., 15)

    Returns:
        True if within pre-cool window on a weekday
    """
    is_weekday = timestamp.dayofweek < 5
    hour = timestamp.hour
    in_window = start_hour <= hour < end_hour

    return is_weekday and in_window


def get_comfort_bounds(
    timestamp: pd.Timestamp,
    building_config,
) -> tuple[float, float, float]:
    """
    Get appropriate comfort bounds based on occupancy status.

    Args:
        timestamp: Current timestamp
        building_config: BuildingConfig object with occupancy settings

    Returns:
        (temp_min, temp_max, temp_target) tuple in Celsius
    """
    if not building_config.occupancy_aware_comfort:
        # Use legacy fixed bounds
        return (
            building_config.temp_min_f,
            building_config.temp_max_f,
            building_config.temp_target_f
        )

    occupied = is_occupied(timestamp)

    if occupied:
        temp_min = max(building_config.temp_min_occ_f, building_config.temp_min_hard_f)
        temp_max = min(building_config.temp_max_occ_f, building_config.temp_max_hard_f)
        temp_target = building_config.temp_target_occ_f
    else:
        temp_min = max(building_config.temp_min_unocc_f, building_config.temp_min_hard_f)
        temp_max = min(building_config.temp_max_unocc_f, building_config.temp_max_hard_f)
        temp_target = building_config.temp_target_unocc_f

    # Clamp target within bounds
    temp_target = max(temp_min, min(temp_max, temp_target))

    return temp_min, temp_max, temp_target
