from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple
import numpy as np
import pandas as pd
import cvxpy as cp

from microgrid_ai.config import BuildingConfig

@dataclass
class MPCOptimizerController:
    """
    MPC Controller that optimizes battery scheduling using a convex solver (cvxpy).

    Objective:
      Minimize Cost = Sum over horizon [
         (Price[t] * GridImport[t])
         + lambda_peak * PeakImport
         + lambda_cycle * |PowerBatt[t]|  (proxy for battery health/throughput cost)
      ]

    Constraints:
      - Power Balance: Load[t] + PowerBatt[t] = GridPower[t]
      - Battery Dynamics: Energy[t+1] = Energy[t] + PowerBatt[t] * dt * efficiency_factor
         * Note: simplified efficiency model (roundtrip usually) or separate charge/discharge eff.
         * For linear MPC, we often assume P_batt is net or use split variables P_ch, P_dis.
      - SOC Limits: SOC_min <= Energy[t] <= SOC_max
      - Power Limits: -P_max_ch <= PowerBatt[t] <= P_max_dis
      - Peak Tracking: GridImport[t] <= PeakImport (if tracking peak)
    """
    horizon_steps: int = 96  # 24 hours at 15min intervals (was 16 = 4 hours)
    lambda_peak: float = 5.0  # Demand charge penalty ($/kW per horizon period)
    lambda_cycle: float = 0.01 # Small penalty to discourage unnecessary cycling ($/kWh throughput)

    # Efficiency assumptions for linear model
    # To keep it linear/convex easily, we often approximate or split variables.
    # We'll use split variables: P_c (charge, positive), P_d (discharge, positive)
    # P_batt = P_c - P_d (net consuming from grid perspective? No, usually P_batt>0 is charging)
    # Let's align with project convention:
    # In this repo:
    #   decide_kw returns: +kw = discharge, -kw = charge
    #   Wait, let's verify baseline_rule.py:
    #     return -max_charge_kw  # charge
    #     return +max_discharge_kw # discharge
    #   So: P_batt_out (discharge) is Positive. P_batt_in (charge) is Negative.

    eta_charge: float = 0.95
    eta_discharge: float = 0.95

    # Optimization Strategy 2: Receding Horizon - solve every N steps instead of every step
    solve_every_n_steps: int = 4  # Solve every 4 steps (1 hour) for 4x speedup

    # Cache for optimization results (Strategy 1: avoid re-solving in explain())
    _last_action: Optional[float] = None
    _last_status: Optional[str] = None
    _last_t_idx: Optional[int] = None

    # Cache for receding horizon (Strategy 2: reuse planned actions)
    _plan_start_t: Optional[int] = None  # Time step when plan was created
    _planned_actions: Optional[np.ndarray] = None  # Array of planned actions

    # Pre-compiled optimization problem (Strategy 3: Parameter-based reusable formulation)
    _prob: Optional[cp.Problem] = None
    _p_c: Optional[cp.Variable] = None
    _p_d: Optional[cp.Variable] = None
    _load_param: Optional[cp.Parameter] = None
    _price_param: Optional[cp.Parameter] = None
    _soc_init_param: Optional[cp.Parameter] = None
    _soc_min_param: Optional[cp.Parameter] = None
    _soc_max_param: Optional[cp.Parameter] = None
    _max_charge_param: Optional[cp.Parameter] = None
    _max_discharge_param: Optional[cp.Parameter] = None
    _dt_param: Optional[cp.Parameter] = None
    _compiled_horizon: Optional[int] = None

    # Pre-compiled optimization problem for HVAC (Strategy 3)
    _prob_hvac: Optional[cp.Problem] = None
    _p_c_hvac: Optional[cp.Variable] = None
    _p_d_hvac: Optional[cp.Variable] = None
    _hvac_var: Optional[cp.Variable] = None
    _temp_var: Optional[cp.Variable] = None
    
    # Parameters for HVAC problem
    _load_base_param: Optional[cp.Parameter] = None
    _load_occ_param: Optional[cp.Parameter] = None
    _temp_outdoor_param: Optional[cp.Parameter] = None
    _price_hvac_param: Optional[cp.Parameter] = None
    
    # Scalar parameters for HVAC
    _soc_init_hvac_param: Optional[cp.Parameter] = None
    _temp_init_hvac_param: Optional[cp.Parameter] = None
    _soc_min_hvac_param: Optional[cp.Parameter] = None
    _soc_max_hvac_param: Optional[cp.Parameter] = None
    _max_charge_hvac_param: Optional[cp.Parameter] = None
    _max_discharge_hvac_param: Optional[cp.Parameter] = None
    
    # Building params (Constants for DPP)
    # Note: dt, tau, k_cool multiplied together make the problem non-DPP if they are all parameters.
    # checking compilation against these constants.
    _compiled_hvac_constants: Optional[Tuple[float, float, float]] = None # (dt, tau, k_cool)
    
    # Building Limits (Affine usage, so kept as parameters)
    _temp_min_param: Optional[cp.Parameter] = None
    _temp_max_param: Optional[cp.Parameter] = None
    _temp_target_param: Optional[cp.Parameter] = None
    _hvac_max_param: Optional[cp.Parameter] = None
    _hvac_ramp_param: Optional[cp.Parameter] = None

    _compiled_hvac_horizon: Optional[int] = None

    # Cache for HVAC receding horizon (Strategy 2)
    _plan_start_t_hvac: Optional[int] = None
    _planned_actions_batt_hvac: Optional[np.ndarray] = None # Net battery power
    _planned_actions_hvac: Optional[np.ndarray] = None # HVAC power
    _planned_temps: Optional[np.ndarray] = None # Planned indoor temperature trajectory

    # Soft constraint slack variables
    _slack_min_var: Optional[cp.Variable] = None
    _slack_max_var: Optional[cp.Variable] = None
    _demand_cap_slack_var: Optional[cp.Variable] = None

    # Cache for demand cap metrics
    _last_demand_cap_slack: Optional[np.ndarray] = None
    _last_demand_cap_violations: int = 0
    _last_max_demand_cap_violation: float = 0.0

    def _compile_problem(self, H: int) -> None:
        """
        Pre-compile the optimization problem structure once.
        This is called on first use and reused for all subsequent solves.
        Strategy 3: Build problem structure once, update parameters each solve.
        """
        # Define parameters that will change each solve
        self._load_param = cp.Parameter(H)
        self._price_param = cp.Parameter(H)
        self._soc_init_param = cp.Parameter()
        self._soc_min_param = cp.Parameter()
        self._soc_max_param = cp.Parameter()
        self._max_charge_param = cp.Parameter()
        self._max_discharge_param = cp.Parameter()
        self._dt_param = cp.Parameter()

        # Define optimization variables
        self._p_c = cp.Variable(H, nonneg=True)  # charge power
        self._p_d = cp.Variable(H, nonneg=True)  # discharge power
        e = cp.Variable(H + 1)  # energy state
        p_grid_import = cp.Variable(H, nonneg=True)
        p_peak = cp.Variable(nonneg=True)

        constraints = []

        # Initial state
        constraints.append(e[0] == self._soc_init_param)

        # Dynamics and constraints
        for k in range(H):
            # Battery state update
            constraints.append(
                e[k+1] == e[k] + (self._p_c[k] * self.eta_charge - self._p_d[k] / self.eta_discharge) * self._dt_param
            )

            # SOC bounds
            constraints.append(e[k+1] >= self._soc_min_param)
            constraints.append(e[k+1] <= self._soc_max_param)

            # Power bounds
            constraints.append(self._p_c[k] <= self._max_charge_param)
            constraints.append(self._p_d[k] <= self._max_discharge_param)

            # Grid import definition
            constraints.append(p_grid_import[k] >= self._load_param[k] + self._p_c[k] - self._p_d[k])

            # Peak tracking
            constraints.append(p_peak >= p_grid_import[k])

        # Objective
        energy_cost = cp.sum(cp.multiply(self._price_param, p_grid_import))
        demand_cost = self.lambda_peak * p_peak
        cycle_cost = self.lambda_cycle * cp.sum(self._p_c + self._p_d) * self._dt_param

        objective = cp.Minimize(energy_cost + demand_cost + cycle_cost)

        # Build the problem once
        self._prob = cp.Problem(objective, constraints)
        self._compiled_horizon = H

    def _compile_problem_hvac(self, H: int, dt: float, tau: float, k_cool: float) -> None:
        """
        Pre-compile the HVAC optimization problem structure once.
        dt, tau, k_cool must be constants to verify DPP compliance.
        """
        # Define parameters
        self._load_base_param = cp.Parameter(H)
        self._load_occ_param = cp.Parameter(H)
        self._temp_outdoor_param = cp.Parameter(H)
        self._price_hvac_param = cp.Parameter(H)

        self._soc_init_hvac_param = cp.Parameter()
        self._temp_init_hvac_param = cp.Parameter()

        self._soc_min_hvac_param = cp.Parameter()
        self._soc_max_hvac_param = cp.Parameter()
        self._max_charge_hvac_param = cp.Parameter()
        self._max_discharge_hvac_param = cp.Parameter()

        # Time-varying comfort bounds (occupancy-aware)
        self._temp_min_param = cp.Parameter(H)
        self._temp_max_param = cp.Parameter(H)
        self._temp_target_param = cp.Parameter(H)
        self._hvac_max_param = cp.Parameter()
        self._hvac_ramp_param = cp.Parameter()

        # Demand cap parameter (NEW)
        self._demand_cap_param = cp.Parameter(nonneg=True)

        # Decision variables
        self._p_c_hvac = cp.Variable(H, nonneg=True)  # charge
        self._p_d_hvac = cp.Variable(H, nonneg=True)  # discharge
        e = cp.Variable(H + 1)  # energy state
        
        self._hvac_var = cp.Variable(H, nonneg=True)  # HVAC cooling power
        self._temp_var = cp.Variable(H + 1)  # indoor temperature
        
        # Soft constraints slack (always non-negative)
        self._slack_min_var = cp.Variable(H, nonneg=True)
        self._slack_max_var = cp.Variable(H, nonneg=True)

        # Demand cap slack variable (NEW)
        self._demand_cap_slack_var = cp.Variable(H, nonneg=True)

        p_grid_import = cp.Variable(H, nonneg=True)
        p_peak = cp.Variable(nonneg=True)

        constraints = []

        # Initial conditions
        constraints.append(e[0] == self._soc_init_hvac_param)
        constraints.append(self._temp_var[0] == self._temp_init_hvac_param)

        # Dynamics and constraints
        for k in range(H):
            # Battery dynamics
            constraints.append(
                e[k+1] == e[k] + (self._p_c_hvac[k] * self.eta_charge - self._p_d_hvac[k] / self.eta_discharge) * dt
            )
            constraints.append(e[k+1] >= self._soc_min_hvac_param)
            constraints.append(e[k+1] <= self._soc_max_hvac_param)
            constraints.append(self._p_c_hvac[k] <= self._max_charge_hvac_param)
            constraints.append(self._p_d_hvac[k] <= self._max_discharge_hvac_param)

            # Thermal dynamics
            # temp[k+1] = temp[k] + dt*((T_out - T_in)/tau - k_cool*hvac)
            constraints.append(
                self._temp_var[k+1] == self._temp_var[k] + dt * ((self._temp_outdoor_param[k] - self._temp_var[k]) / tau - k_cool * self._hvac_var[k])
            )

            # Comfort constraints (with margin and slack) - NOW TIME-VARYING
            margin = 0.9 # approx 0.5C in F
            # temp >= min[k] - margin - slack_min
            # temp <= max[k] + margin + slack_max
            constraints.append(self._temp_var[k+1] >= self._temp_min_param[k] - margin - self._slack_min_var[k])
            constraints.append(self._temp_var[k+1] <= self._temp_max_param[k] + margin + self._slack_max_var[k])

            # HVAC constraints
            constraints.append(self._hvac_var[k] <= self._hvac_max_param)
            if k > 0:
                # Ramp rate constraint
                constraints.append(self._hvac_var[k] - self._hvac_var[k-1] <= self._hvac_ramp_param)
                constraints.append(self._hvac_var[k] - self._hvac_var[k-1] >= -self._hvac_ramp_param)

            # Total load with controlled HVAC
            total_load_k = self._load_base_param[k] + self._load_occ_param[k] + self._hvac_var[k]
            
            # Grid import constraint
            constraints.append(p_grid_import[k] >= total_load_k + self._p_c_hvac[k] - self._p_d_hvac[k])

            # Demand cap soft constraint (NEW)
            # grid_import <= demand_cap + slack
            constraints.append(p_grid_import[k] <= self._demand_cap_param + self._demand_cap_slack_var[k])

            # Peak tracking
            constraints.append(p_peak >= p_grid_import[k])

        # Objective
        energy_cost = cp.sum(cp.multiply(self._price_hvac_param, p_grid_import))
        demand_cost = self.lambda_peak * p_peak
        cycle_cost = self.lambda_cycle * cp.sum(self._p_c_hvac + self._p_d_hvac) * dt

        # Small penalty on HVAC ramp
        # Note: cp.diff not supported with parameters easily if size changes, but here H is fixed for this problem
        # We can simulate diff manually or use cp.diff on variables
        if H > 1:
            hvac_ramp_penalty = 0.001 * cp.sum(cp.abs(cp.diff(self._hvac_var)))
        else:
            hvac_ramp_penalty = 0.0

        # Comfort penalty - NOW TIME-VARYING TARGET
        # For each future timestep k+1, penalize deviation from target[k]
        comfort_deviations = [self._temp_var[k+1] - self._temp_target_param[k] for k in range(H)]
        comfort_penalty = 0.01 * cp.sum_squares(cp.hstack(comfort_deviations))

        # Slack penalty (very high to approximate hard constraints, but allow solution if needed)
        slack_cost = 1000.0 * cp.sum(self._slack_min_var + self._slack_max_var)

        # Demand cap slack penalty (NEW) - very high to discourage violations
        demand_cap_slack_cost = 10000.0 * cp.sum(self._demand_cap_slack_var)

        objective = cp.Minimize(
            energy_cost + demand_cost + cycle_cost + hvac_ramp_penalty + comfort_penalty + slack_cost + demand_cap_slack_cost
        )

        # Build the problem once
        self._prob_hvac = cp.Problem(objective, constraints)
        self._compiled_hvac_horizon = H
        self._compiled_hvac_constants = (dt, tau, k_cool)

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
        # Strategy 2: Receding Horizon - Check if we can reuse a planned action
        if (self._plan_start_t is not None and
            self._planned_actions is not None and
            t_idx >= self._plan_start_t):

            steps_since_plan = t_idx - self._plan_start_t
            if steps_since_plan < len(self._planned_actions):
                # Reuse the planned action from the previous solve
                action = float(self._planned_actions[steps_since_plan])
                # Update cache for explain() (Strategy 1)
                self._last_action = action
                self._last_status = "optimal"  # Reused from previous solve
                self._last_t_idx = t_idx
                return action

        # Check if we should solve now (every N steps) or just return 0
        should_solve = (self._plan_start_t is None or
                       t_idx >= self._plan_start_t + self.solve_every_n_steps)

        if not should_solve:
            # This shouldn't happen if logic above is correct, but safety fallback
            return 0.0

        # 1. Setup Horizon Data
        H = self.horizon_steps
        end = min(len(df), t_idx + H)
        real_H = end - t_idx

        if real_H == 0:
            return 0.0

        # We prefer using forecast data if available for the horizon
        # forecast df usually has 'load_kw_f'
        # df has actuals. In a real scenario, we'd use forecast.
        # The 'forecast' arg passed in is aligned with df index? Let's assume yes based on run_sim.py

        # Extract forecasts
        f_slice = forecast.iloc[t_idx:end]
        load_f = f_slice["load_kw_f"].to_numpy()

        # Prices are usually known or forecasted. We'll use the 'price_per_kwh' from df (assuming perfect price forecast or it's known)
        price_f = df.iloc[t_idx:end]["price_per_kwh"].to_numpy()

        # Strategy 3: Use pre-compiled problem with parameters
        # Compile problem on first use or if horizon changes
        if self._prob is None or self._compiled_horizon != real_H:
            self._compile_problem(real_H)

        # Update parameters (fast, <1ms)
        self._load_param.value = load_f
        self._price_param.value = price_f
        self._soc_init_param.value = soc_kwh
        self._soc_min_param.value = soc_min_kwh
        self._soc_max_param.value = soc_max_kwh
        self._max_charge_param.value = max_charge_kw
        self._max_discharge_param.value = max_discharge_kw
        self._dt_param.value = dt_hours

        # Solve with OSQP and warm-start for speed (30-50ms instead of 100-150ms)
        try:
            self._prob.solve(solver=cp.OSQP, warm_start=True, verbose=False)
        except cp.error.SolverError:
            try:
                self._prob.solve(solver=cp.ECOS, verbose=False)
            except cp.error.SolverError:
                self._prob.solve(solver=cp.SCS, verbose=False)

        if self._prob.status in ["infeasible", "unbounded", None]:
            # Fallback to idle or simple logic
            print(f"Warning: MPC Infeasible/Unbounded at step {t_idx}. Status: {self._prob.status}")
            # Strategy 1: Cache the failure status
            self._last_action = 0.0
            self._last_status = self._prob.status
            self._last_t_idx = t_idx
            # Strategy 2: Clear plan cache on failure
            self._plan_start_t = None
            self._planned_actions = None
            return 0.0

        # 5. Extract Actions for current step AND future steps (Strategy 2)
        # Return net signed power: +discharge, -charge
        p_c_vals = self._p_c.value
        p_d_vals = self._p_d.value

        # Clean up small values
        p_c_vals = np.where(np.abs(p_c_vals) < 1e-3, 0.0, p_c_vals)
        p_d_vals = np.where(np.abs(p_d_vals) < 1e-3, 0.0, p_d_vals)

        # Compute net power for all steps in horizon
        net_power_plan = p_d_vals - p_c_vals

        # Strategy 2: Cache the plan for next solve_every_n_steps
        self._plan_start_t = t_idx
        self._planned_actions = net_power_plan[:min(self.solve_every_n_steps, real_H)]

        # Extract action for current step
        net_power = float(net_power_plan[0])

        # Strategy 1: Cache the action and status for explain()
        self._last_action = net_power
        self._last_status = self._prob.status
        self._last_t_idx = t_idx

        return net_power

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
        Strategy 1 Optimization: Return cached results instead of re-solving.
        This provides instant 50% speedup by avoiding duplicate optimization calls.
        """
        # Use cached action if available and matches current timestep
        if self._last_t_idx == t_idx and self._last_action is not None:
            action_val = self._last_action
        else:
            # Cache miss - should not happen if decide_kw() was called first
            # Fall back to re-solving (old behavior)
            action_val = self.decide_kw(
                t_idx, df, forecast, dt_hours, soc_kwh,
                soc_min_kwh, soc_max_kwh, max_charge_kw, max_discharge_kw
            )

        action_str = "hold"
        if action_val > 1e-3:
            action_str = "discharge"
        elif action_val < -1e-3:
            action_str = "charge"

        return {
            "action": action_str,
            "reason": "Global Optimization (MPC)",
            "mpc_net_kw": action_val
        }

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
        MPC with thermal optimization for demand response / pre-cooling.

        Returns:
            (p_batt_kw, hvac_kw) tuple
        """
        # If building not enabled, fall back to battery-only MPC
        if not building.enabled or temp_indoor_f is None:
            p_batt_kw = self.decide_kw(
                t_idx, df, forecast, dt_hours, soc_kwh,
                soc_min_kwh, soc_max_kwh,
                max_charge_kw, max_discharge_kw
            )
            return p_batt_kw, 0.0

        # Strategy 2: Receding Horizon - Check if we can reuse a planned action
        if (self._plan_start_t_hvac is not None and
            self._planned_actions_batt_hvac is not None and
            self._planned_actions_hvac is not None and
            self._planned_temps is not None and
            t_idx >= self._plan_start_t_hvac):

            steps_since_plan = t_idx - self._plan_start_t_hvac
            if steps_since_plan < len(self._planned_actions_batt_hvac):
                # Verify state consistency
                planned_temp_now = float(self._planned_temps[steps_since_plan]) # current step start temp
                # If cached plan expects temp=23.0 but actual is 25.0, we must re-solve
                if abs(temp_indoor_f - planned_temp_now) < 0.4: # relax threshold for F (0.2C ~= 0.4F)
                    # Reuse the planned action
                    return (
                        float(self._planned_actions_batt_hvac[steps_since_plan]),
                        float(self._planned_actions_hvac[steps_since_plan])
                    )
                # Else: drift detected, fall through to re-solve

        # Check if we should solve now (every N steps)
        # Note: If cache missed above (e.g. data discontinuity) we solve anyway
        # Typically we align with solve_every_n_steps
        should_solve = (self._plan_start_t_hvac is None or
                       t_idx >= self._plan_start_t_hvac + self.solve_every_n_steps)

        # If not solving, we usually return 0 OR the last plan if valid (handled above).
        # If we are here, it means we either HAVE to solve, OR we ran out of plan.
        
        # Setup horizon
        H = self.horizon_steps
        end = min(len(df), t_idx + H)
        real_H = end - t_idx

        if real_H == 0:
            return 0.0, 0.0

        # Extract forecasts
        f_slice = forecast.iloc[t_idx:end]
        df_slice = df.iloc[t_idx:end]

        # Get base and occupancy loads
        load_base_f = df_slice["base_kw"].to_numpy() if "base_kw" in df_slice.columns else np.zeros(real_H)
        load_occ_f = df_slice["occupancy_kw"].to_numpy() if "occupancy_kw" in df_slice.columns else np.zeros(real_H)
        price_f = df_slice["price_per_kwh"].to_numpy()
        temp_outdoor_f = df_slice["temp_f"].to_numpy()
        
        # Check constants
        current_constants = (dt_hours, building.tau_hours, building.k_cool_degf_per_kwh)

        # Compile problem if needed
        # Re-compile if horizon changes OR constants change
        if (self._prob_hvac is None or 
            self._compiled_hvac_horizon != real_H or
            self._compiled_hvac_constants != current_constants):
            
            self._compile_problem_hvac(real_H, dt_hours, building.tau_hours, building.k_cool_degf_per_kwh)
            
        # Update parameters
        self._load_base_param.value = load_base_f
        self._load_occ_param.value = load_occ_f
        self._temp_outdoor_param.value = temp_outdoor_f
        self._price_hvac_param.value = price_f
        
        self._soc_init_hvac_param.value = soc_kwh
        self._temp_init_hvac_param.value = temp_indoor_f
        
        self._soc_min_hvac_param.value = soc_min_kwh
        self._soc_max_hvac_param.value = soc_max_kwh
        self._max_charge_hvac_param.value = max_charge_kw
        self._max_discharge_hvac_param.value = max_discharge_kw
        # _dt_hvac_param is removed, using constant valid implicitly

        # Compute time-varying comfort bounds based on occupancy and pre-cooling
        from microgrid_ai.thermal import get_comfort_bounds, is_precool_window
        temp_min_vec = np.zeros(real_H)
        temp_max_vec = np.zeros(real_H)
        temp_target_vec = np.zeros(real_H)

        for k in range(real_H):
            ts = pd.Timestamp(df_slice.iloc[k]["timestamp"])
            temp_min, temp_max, temp_target = get_comfort_bounds(ts, building)

            # Apply pre-cooling adjustment if enabled
            if building.precool_enabled and is_precool_window(ts, building.precool_start_hour, building.precool_end_hour):
                # Bias target toward cooler end
                temp_target = max(temp_min, temp_target - building.precool_delta_f)

            # Enforce hard safety limits
            temp_min = max(temp_min, building.temp_min_hard_f)
            temp_max = min(temp_max, building.temp_max_hard_f)
            temp_target = max(temp_min, min(temp_max, temp_target))

            temp_min_vec[k] = temp_min
            temp_max_vec[k] = temp_max
            temp_target_vec[k] = temp_target

        self._temp_min_param.value = temp_min_vec
        self._temp_max_param.value = temp_max_vec
        self._temp_target_param.value = temp_target_vec
        self._hvac_max_param.value = building.hvac_kw_max
        self._hvac_ramp_param.value = building.hvac_ramp_kw_per_step

        # Set demand cap parameter
        demand_cap_value = building.demand_cap_kw if building.demand_cap_enabled else 1e6  # Very large if disabled
        self._demand_cap_param.value = demand_cap_value

        try:
            self._prob_hvac.solve(solver=cp.OSQP, warm_start=True, verbose=False)
        except cp.error.SolverError:
            try:
                self._prob_hvac.solve(solver=cp.ECOS, verbose=False)
            except cp.error.SolverError:
                self._prob_hvac.solve(solver=cp.SCS, verbose=False)

        if self._prob_hvac.status in ["infeasible", "unbounded", None]:
            print(f"Warning: MPC with HVAC Infeasible/Unbounded at step {t_idx}. Status: {self._prob_hvac.status}")
            # Fall back to simple thermostat
            from microgrid_ai.thermal import simple_thermostat_control
            hvac_kw = simple_thermostat_control(
                temp_indoor_f,
                building.temp_target_f,
                building.hvac_kw_max,
                deadband_f=1.0,
            )
            return 0.0, hvac_kw

        # Extract actions
        p_c_vals = self._p_c_hvac.value
        p_d_vals = self._p_d_hvac.value
        hvac_vals = self._hvac_var.value
        temp_vals = self._temp_var.value
        demand_cap_slack_vals = self._demand_cap_slack_var.value

        if p_c_vals is None: p_c_vals = np.zeros(real_H)
        if p_d_vals is None: p_d_vals = np.zeros(real_H)
        if hvac_vals is None: hvac_vals = np.zeros(real_H)
        if temp_vals is None: temp_vals = np.zeros(real_H + 1)
        if demand_cap_slack_vals is None: demand_cap_slack_vals = np.zeros(real_H)

        # Clean up small values
        p_c_vals = np.where(np.abs(p_c_vals) < 1e-3, 0.0, p_c_vals)
        p_d_vals = np.where(np.abs(p_d_vals) < 1e-3, 0.0, p_d_vals)
        hvac_vals = np.where(np.abs(hvac_vals) < 1e-3, 0.0, hvac_vals)
        demand_cap_slack_vals = np.where(np.abs(demand_cap_slack_vals) < 1e-3, 0.0, demand_cap_slack_vals)

        # Cache demand cap slack metrics for reporting
        self._last_demand_cap_slack = demand_cap_slack_vals
        self._last_demand_cap_violations = int(np.sum(demand_cap_slack_vals > 0.01))
        self._last_max_demand_cap_violation = float(np.max(demand_cap_slack_vals))

        # Compute net power plan
        batt_plan = p_d_vals - p_c_vals
        hvac_plan = hvac_vals

        # Strategy 2: Cache the plan
        self._plan_start_t_hvac = t_idx
        # Cache up to N steps
        limit = min(self.solve_every_n_steps, real_H)
        self._planned_actions_batt_hvac = batt_plan[:limit]
        self._planned_actions_hvac = hvac_plan[:limit]
        self._planned_temps = temp_vals[:limit] # Store temp expectations

        return float(batt_plan[0]), float(hvac_plan[0])
