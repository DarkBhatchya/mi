from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple
import numpy as np
import pandas as pd

from microgrid_ai.config import BatteryConfig, GridConfig, SimConfig, BuildingConfig
from microgrid_ai.thermal import update_indoor_temp, compute_comfort_violation

@dataclass
class SimResult:
    timeseries: pd.DataFrame
    metrics: Dict[str, float]

def _clip_batt_power(
    p_cmd_kw: float,
    soc_kwh: float,
    soc_min_kwh: float,
    soc_max_kwh: float,
    max_charge_kw: float,
    max_discharge_kw: float,
    dt_hours: float,
    eff_charge: float,
    eff_discharge: float,
) -> float:
    """Clip by inverter limits and energy limits."""
    p = float(np.clip(p_cmd_kw, -max_charge_kw, +max_discharge_kw))

    # Energy constraints
    if p > 0:
        # discharging: energy decrease = (p*dt)/eff_discharge
        max_possible = (soc_kwh - soc_min_kwh) * eff_discharge / dt_hours
        p = min(p, max_possible)
    elif p < 0:
        # charging: energy increase = (-p*dt)*eff_charge
        max_possible = (soc_max_kwh - soc_kwh) / (eff_charge * dt_hours)
        p = max(p, -max_possible)  # p is negative
    return float(p)

def simulate(
    df: pd.DataFrame,
    controller_fn: Callable[[int, pd.DataFrame, float, Optional[float]], Tuple[float, float]],
    battery: BatteryConfig = BatteryConfig(),
    grid: GridConfig = GridConfig(),
    sim: SimConfig = SimConfig(),
    building: BuildingConfig = BuildingConfig(),
    forecast_df: Optional[pd.DataFrame] = None,
    controller_name: str = "controller",
    demand_charge_per_kw: float = 0.0,
) -> SimResult:
    """
    df columns required:
      timestamp, load_kw, price_per_kwh
      If building.enabled: also requires temp_f (outdoor), base_kw, occupancy_kw

    controller_fn signature:
      decide(t_idx, df, soc_kwh, temp_indoor_f) -> (p_batt_kw, hvac_kw)
    Positive p_batt_kw = discharge to serve load. Negative = charge.
    hvac_kw = HVAC cooling power (0 if building not enabled)
    """
    dt_hours = sim.dt_minutes / 60.0

    cap = battery.capacity_kwh
    soc_min = cap * battery.soc_min_frac
    soc_max = cap * battery.soc_max_frac
    soc = cap * battery.soc_init_frac
    if not battery.enabled:
        soc = 0.0

    # Initialize thermal state
    temp_indoor_f = building.temp_init_f if building.enabled else None
    hvac_kw_prev = 0.0

    # outage schedule (optional)
    outage = np.zeros(len(df), dtype=int)
    if sim.outage_probability_per_day > 0:
        rng = np.random.default_rng(123)
        steps_per_day = int((24 * 60) / sim.dt_minutes)
        for day_start in range(0, len(df), steps_per_day):
            if rng.random() < sim.outage_probability_per_day:
                dur_steps = max(1, int(sim.outage_duration_minutes / sim.dt_minutes))
                s = day_start + rng.integers(0, max(1, steps_per_day - dur_steps))
                outage[s:s+dur_steps] = 1

    rows = []
    cum_cost = 0.0
    cum_export_rev = 0.0
    unmet_kwh = 0.0
    peak_import_kw = 0.0
    cum_comfort_violation = 0.0
    cum_comfort_violation_occ = 0.0
    cum_comfort_violation_unocc = 0.0
    comfort_violations_occ_count = 0
    comfort_violations_unocc_count = 0

    for t_idx in range(len(df)):
        row = df.iloc[t_idx]
        load = float(row["load_kw"])
        price = float(row["price_per_kwh"])

        # Get outdoor temperature if building enabled
        temp_outdoor_f = float(row["temp_f"]) if building.enabled and "temp_f" in row else None

        # Controller decision
        p_cmd, hvac_kw = controller_fn(t_idx, df, soc, temp_indoor_f)

        # Apply HVAC constraints if building enabled
        if building.enabled:
            # Apply max power constraint
            hvac_kw = float(np.clip(hvac_kw, 0.0, building.hvac_kw_max))
            # Apply ramp rate constraint
            max_ramp = building.hvac_ramp_kw_per_step
            hvac_kw = float(np.clip(hvac_kw, hvac_kw_prev - max_ramp, hvac_kw_prev + max_ramp))

            # Recompute load with controlled HVAC
            base_kw = float(row.get("base_kw", 0.0))
            occupancy_kw = float(row.get("occupancy_kw", 0.0))
            load = base_kw + occupancy_kw + hvac_kw
        else:
            hvac_kw = 0.0

        net_load = load  # positive means need energy

        # Battery power
        if battery.enabled:
            p_batt = _clip_batt_power(
                p_cmd, soc, soc_min, soc_max,
                battery.max_charge_kw, battery.max_discharge_kw,
                dt_hours, battery.eff_charge, battery.eff_discharge
            )
        else:
            p_batt = 0.0


        # Grid interaction
        grid_available = (outage[t_idx] == 0)
        grid_power = net_load - p_batt  # positive import; negative export

        if not grid_available:
            # Cannot import from grid.
            if grid_power > 0:
                unmet_kwh += grid_power * dt_hours
                grid_power = 0.0  # forced
            # export is allowed but irrelevant; keep it 0 for simplicity
            if grid_power < 0:
                grid_power = 0.0

        if grid_power > 0:
            cost = grid_power * dt_hours * price
            cum_cost += cost
            peak_import_kw = max(peak_import_kw, grid_power)
            export_rev = 0.0
        else:
            export_rev = 0.0
            if grid.allow_export and grid_power < 0:
                export_rev = (-grid_power) * dt_hours * price * grid.feed_in_tariff_frac
                cum_export_rev += export_rev

        # Update SOC (kWh)
        if battery.enabled:
            if p_batt > 0:
                # discharging
                soc = soc - (p_batt * dt_hours) / battery.eff_discharge
            elif p_batt < 0:
                soc = soc + (-p_batt * dt_hours) * battery.eff_charge
            soc = float(np.clip(soc, soc_min, soc_max))
        else:
            soc = 0.0

        # Update thermal state
        comfort_violation = 0.0
        is_occ = False
        if building.enabled and temp_outdoor_f is not None:
            # Determine occupancy status and get appropriate bounds
            from microgrid_ai.thermal import is_occupied, get_comfort_bounds
            ts = pd.Timestamp(row["timestamp"])
            is_occ = is_occupied(ts)
            temp_min, temp_max, _ = get_comfort_bounds(ts, building)

            # Compute comfort violation before update (using time-varying bounds)
            comfort_violation = compute_comfort_violation(
                temp_indoor_f, temp_min, temp_max
            )
            cum_comfort_violation += comfort_violation * dt_hours

            # Track occupied vs unoccupied violations separately
            if is_occ:
                cum_comfort_violation_occ += comfort_violation * dt_hours
                if comfort_violation > 0:
                    comfort_violations_occ_count += 1
            else:
                cum_comfort_violation_unocc += comfort_violation * dt_hours
                if comfort_violation > 0:
                    comfort_violations_unocc_count += 1

            # Update indoor temperature
            temp_indoor_f = update_indoor_temp(
                temp_indoor_f,
                temp_outdoor_f,
                hvac_kw,
                building.tau_hours,
                building.k_cool_degf_per_kwh,
                dt_hours,
            )

            # Update previous HVAC power for ramp constraint
            hvac_kw_prev = hvac_kw

        # Build result row
        result_row = {
            "timestamp": row["timestamp"],
            "load_kw": load,
            "price_per_kwh": price,
            "net_load_kw": net_load,
            "p_batt_kw": p_batt,
            "soc_kwh": soc,
            "grid_power_kw": grid_power,
            "is_outage": int(outage[t_idx]),
            "cum_cost_usd": cum_cost,
            "cum_export_revenue_usd": cum_export_rev,
        }

        # Add thermal columns if building enabled
        if building.enabled:
            result_row["temp_indoor_f"] = temp_indoor_f
            result_row["temp_outdoor_f"] = temp_outdoor_f if temp_outdoor_f is not None else np.nan
            result_row["hvac_kw"] = hvac_kw
            result_row["comfort_violation_f"] = comfort_violation
            result_row["is_occupied"] = int(is_occ)

        rows.append(result_row)

    out = pd.DataFrame(rows)

    # Calculate demand charge ($/kW-month converted to simulation period)
    # demand_charge_per_kw is monthly, so we scale by simulation days
    simulation_days = (df["timestamp"].iloc[-1] - df["timestamp"].iloc[0]).total_seconds() / 86400
    demand_charge_usd = peak_import_kw * demand_charge_per_kw * (simulation_days / 30.0)

    # Final net cost: energy cost + demand charge - export revenue
    net_cost = cum_cost + demand_charge_usd - cum_export_rev
    metrics = {
        "net_cost_usd": float(net_cost),
        "import_cost_usd": float(cum_cost),
        "demand_charge_usd": float(demand_charge_usd),
        "export_revenue_usd": float(cum_export_rev),
        "peak_import_kw": float(peak_import_kw),
        "unmet_load_kwh": float(unmet_kwh),
        "controller_name": controller_name,
    }

    # Add thermal metrics if building enabled
    if building.enabled:
        metrics["comfort_violation_deg_hours"] = float(cum_comfort_violation)
        metrics["comfort_violation_deg_hours_occ"] = float(cum_comfort_violation_occ)
        metrics["comfort_violation_deg_hours_unocc"] = float(cum_comfort_violation_unocc)
        if len(out) > 0 and "comfort_violation_f" in out.columns:
            metrics["comfort_violations_count"] = int((out["comfort_violation_f"] > 0).sum())
            metrics["comfort_violations_count_occ"] = int(comfort_violations_occ_count)
            metrics["comfort_violations_count_unocc"] = int(comfort_violations_unocc_count)
            metrics["max_comfort_violation_f"] = float(out["comfort_violation_f"].max())

    return SimResult(timeseries=out, metrics=metrics)
