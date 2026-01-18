from __future__ import annotations

import json
import os

# enable solver (osqp, ecos, scs) multithreading
os.environ["OMP_NUM_THREADS"] = "8"

import sys

from pathlib import Path
from datetime import datetime, date, timedelta

import pandas as pd
import streamlit as st
import plotly.express as px
import plotly.graph_objects as go

# add src to path so we can import microgrid_ai
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../src"))

import importlib
import microgrid_ai.experiments.run_sim
import microgrid_ai.data.synthetic
importlib.reload(microgrid_ai.data.synthetic)
importlib.reload(microgrid_ai.experiments.run_sim)

from microgrid_ai.experiments.run_sim import run_simulation
from microgrid_ai.metrics import get_top_peak_windows, get_recommendations
from microgrid_ai.reporting import generate_ai_report

st.set_page_config(page_title="Microgrid Control Room", layout="wide")

def list_runs(outputs_dir: str) -> list[str]:
    p = Path(outputs_dir)
    if not p.exists():
        return []
    runs = sorted([d.name for d in p.iterdir() if d.is_dir() and d.name.startswith("run_")], reverse=True)
    return runs

def load_run(outputs_dir: str, run_name: str):
    base = Path(outputs_dir) / run_name
    
    with open(base / "metrics.json", "r", encoding="utf-8") as f:
        metrics = json.load(f)
        
    baseline = pd.read_csv(base / "sim_baseline.csv")
    ai = pd.read_csv(base / "sim_ai.csv")
    baseline["timestamp"] = pd.to_datetime(baseline["timestamp"])
    ai["timestamp"] = pd.to_datetime(ai["timestamp"])
    
    forecast = None
    if (base / "forecast_test.csv").exists():
        forecast = pd.read_csv(base / "forecast_test.csv")
        forecast["timestamp"] = pd.to_datetime(forecast["timestamp"])
        
    explanations = None
    if (base / "explanations.csv").exists():
        try:
            explanations = pd.read_csv(base / "explanations.csv")
            if explanations.empty:
                explanations = None
            else:
                explanations["timestamp"] = pd.to_datetime(explanations["timestamp"])
        except pd.errors.EmptyDataError:
            explanations = None  # File exists but is empty
    
    test_df = None
    if (base / "data_test.csv").exists():
        test_df = pd.read_csv(base / "data_test.csv")
        test_df["timestamp"] = pd.to_datetime(test_df["timestamp"])
        
    return metrics, baseline, ai, forecast, explanations, test_df

def generate_markdown_report(run_name, metrics, base_ts, ai_ts, explanations, test_df):
    ai_metrics = metrics['ai_metrics']
    base_metrics = metrics['baseline_metrics']
    
    # costs
    cost_base = base_metrics['net_cost_usd']
    cost_ai = ai_metrics['net_cost_usd']
    savings = cost_base - cost_ai
    savings_pct = (savings / cost_base * 100) if cost_base > 0 else 0
    
    # peaks
    peak_base = base_metrics['peak_import_kw']
    peak_ai = ai_metrics['peak_import_kw']
    peak_red = peak_base - peak_ai
    
    lines = []
    lines.append(f"# Microgrid Simulation Report")
    lines.append(f"**Run ID:** `{run_name}`  ")
    lines.append(f"**Date Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}  ")
    
    lines.append("## 1. Executive Summary")
    lines.append("| Metric | Baseline | AI | Change |")
    lines.append("| :--- | :--- | :--- | :--- |")
    
    # cost row
    c_icon = "✅" if savings > 0 else "❌"
    lines.append(f"| **Total Cost** | **${cost_base:,.2f}** | **${cost_ai:,.2f}** | **{c_icon} -${savings:,.2f} ({savings_pct:.1f}%)** |")
    
    # peak row
    p_icon = "✅" if peak_red > 0 else "❌"
    lines.append(f"| Peak Demand | {peak_base:.1f} kW | {peak_ai:.1f} kW | {p_icon} -{peak_red:.1f} kW |")
    
    # energy row (total latent energy)
    # note: ai usually uses more energy to cool (pre-cooling penalty)
    e_base = base_metrics.get('import_kwh', 0)
    e_ai = ai_metrics.get('import_kwh', 0)
    e_diff = e_ai - e_base
    e_icon = "⚠️" if e_diff > 0 else "✅" # Warning if using more energy
    lines.append(f"| Grid Energy | {e_base:,.0f} kWh | {e_ai:,.0f} kWh | {e_icon} +{e_diff:,.0f} kWh |")
    
    lines.append("")
    lines.append("## 2. 🚨 Top 5 Peak Events")
    lines.append("These are the moments of highest stress on the grid. The controller aims to minimize these.")
    lines.append("")
    
    top_peaks = get_top_peak_windows(ai_ts, top_n=5)
    lines.append("| Timestamp | Grid Import (kW) | Building Load (kW) | Battery SoC (kWh) |")
    lines.append("|---|---|---|---|")
    for _, row in top_peaks.iterrows():
        ts = row['timestamp'].strftime('%Y-%m-%d %H:%M')
        grid = f"{row['grid_power_kw']:.1f}"
        load = f"{row['load_kw']:.1f}"
        soc = f"{row.get('soc_kwh', 0):.1f}"
        lines.append(f"| {ts} | {grid} | {load} | {soc} |")
        
    lines.append("")
    lines.append("## 3. 📅 Daily Breakdown")
    lines.append("Daily aggregated statistics.")
    lines.append("")
    
    # resample daily
    # need to handle unit conversion for sum
    dt_str = metrics.get('freq', '15min')
    if 'min' in dt_str:
        dt_val = int(dt_str.replace('min', '')) / 60.0
    else:
        dt_val = 1.0 # assume 1h
        
    daily = ai_ts.set_index('timestamp').resample('D').agg({
        'grid_power_kw': 'max',
        'load_kw': 'mean' # mean rate
    })
    # Calc total energy approx: mean MW * 24h
    daily['energy_kwh'] = daily['load_kw'] * 24.0 
    
    lines.append("| Date | Peak Import (kW) | Approx Energy (kWh) |")
    lines.append("|---|---|---|")
    for date, row in daily.iterrows():
        d_str = date.strftime('%Y-%m-%d')
        peak = f"{row['grid_power_kw']:.1f}"
        energy = f"{row['energy_kwh']:,.0f}"
        lines.append(f"| {d_str} | {peak} | {energy} |")

    lines.append("")
    lines.append("## 4. 📈 Forecast Training")

    # training metadata
    training_meta = metrics.get('training_metadata', {})
    if training_meta:
        lines.append(f"- **Training Mode:** {training_meta.get('mode', 'Historical Lookback')}")
        lines.append(f"- **Lookback Days:** {training_meta.get('lookback_days', 'N/A')}")
        lines.append(f"- **Training Period:** {training_meta.get('train_start', 'N/A')} to {training_meta.get('train_end', 'N/A')}")
        lines.append(f"- **Training Steps:** {training_meta.get('train_steps', 'N/A')}")
        if training_meta.get('fallback_used'):
            lines.append(f"- **⚠️ Fallback Applied:** {training_meta.get('fallback_reason', 'Insufficient historical data')}")

    # simulation metadata
    sim_meta = metrics.get('simulation_metadata', {})
    if sim_meta:
        lines.append(f"- **Simulation Period:** {sim_meta.get('actual_start', 'N/A')} to {sim_meta.get('actual_end', 'N/A')}")
        lines.append(f"- **Simulated Days:** {sim_meta.get('actual_duration_days', 'N/A'):.1f}")
        lines.append(f"- **Simulation Steps:** {sim_meta.get('actual_steps', 'N/A')}")

    lines.append("")
    lines.append("## 5. ⚙️ Configuration")
    lines.append(f"- **Controller:** {metrics.get('ai_metrics', {}).get('controller_name', 'Unknown')}")
    lines.append(f"- **Battery:** {metrics.get('battery_capacity_kwh')} kWh")
    lines.append(f"- **Comfort Range:** {metrics.get('building_temp_min_f')}°F - {metrics.get('building_temp_max_f')}°F")
    lines.append(f"- **Demand Charge:** ${metrics.get('demand_charge_per_kw', 0):.2f}/kW")
    
    if explanations is not None and not explanations.empty:
        lines.append("")
        lines.append("## 6. 🧠 Controller Explanations (Sample)")
        lines.append("Why did the AI make these decisions? (Top 5 actions)")
        lines.append("")
        # Show top 5 distinct actions that are not 'hold' if possible, or just top 5 by magnitude
        # Filter for non-zero actions
        actions = explanations[explanations['action'] != 'hold'].head(5)
        if actions.empty:
             actions = explanations.head(5)
             
        for _, row in actions.iterrows():
            ts = row['timestamp'].strftime('%Y-%m-%d %H:%M') if isinstance(row['timestamp'], datetime) else str(row['timestamp'])
            lines.append(f"- **{ts}**: {row['action']} ({row['reason']})")

    return "\n".join(lines)

# --- ui layout ---

st.title("⚡ Microgrid Control Room")

with st.sidebar:
    st.header("🎮 Simulation Control")
    
    with st.form("sim_form"):
        # date range selection - restrict to 2025 calendar year
        default_start = date(2025, 7, 1)
        default_end = default_start + timedelta(days=30)  # Default to full July month

        date_range = st.date_input(
            "Simulation Dates",
            value=(default_start, default_end),
            min_value=date(2025, 1, 1),
            max_value=date(2025, 12, 31),
            help="Simulation is calibrated for calendar year 2025 using real building data"
        )
        
        # handle date range logic
        if isinstance(date_range, tuple):
            if len(date_range) == 2:
                start_d, end_d = date_range
                days = (end_d - start_d).days + 1  # Inclusive
            elif len(date_range) == 1:
                start_d = date_range[0]
                days = 1
                st.warning("Please select an end date.")
            else:
                start_d = default_start
                days = 14
        else:
             # fallback
             start_d = default_start
             days = 14
             
        start_date_str = start_d.strftime("%Y-%m-%d")
        freq = st.selectbox("Frequency", ["15min", "30min", "1h"], index=0)
        # Controller selection simplified below

        
        

        
        st.subheader("🤖 Controller Configuration")
        # fixed controller and model
        ctrl_type = "mpc"
        forecast_model = "ridge"

        st.markdown(f"""
        **Strategy:** `{ctrl_type.upper()}` (Model Predictive Control)
        **Forecast Model:** `{forecast_model.capitalize()}`
        """)

        st.subheader("📈 Forecast Training Configuration")
        training_lookback_days = st.number_input(
            "Training Lookback (days)",
            min_value=7,
            max_value=180,
            value=60,
            step=1,
            help="Days of historical data to use for training the forecast model (before simulation start). Recommended: 60-90 days for seasonal coverage."
        )


        # mpc optimization parameters
        mpc_lambda_peak = st.slider("MPC Peak Weight", min_value=0.0, max_value=20.0, value=5.0, step=0.5,
                                    help="How strongly MPC optimizes to reduce peak demand. Higher = more aggressive peak shaving.")

        st.subheader("💲 Pricing & Tariff Model")

        tariff_mode = st.selectbox(
            "Tariff Mode",
            options=["cps_llp", "tou_stress"],
            format_func=lambda x: "CPS LLP Published (Realistic)" if x == "cps_llp" else "TOU Stress Test (Synthetic)",
            index=0,
            help="CPS LLP: Conservative published tariff rates. TOU Stress Test: Aggressive synthetic pricing with volatility."
        )

        # show tariff mode explanation
        if tariff_mode == "cps_llp":
            st.info("📋 **CPS LLP Mode**: Uses published CPS Energy Large L&P commercial tariff structure with conservative, realistic rates. No random spikes - baseline energy price + peak hour premium (3pm-7pm weekdays).")
        else:
            st.warning("⚡ **Stress Test Mode**: Synthetic pricing with 2x peak premiums to test system resilience under extreme price volatility. Optional random price spikes.")
            enable_random_spikes = st.checkbox("Enable Random Price/Load Spikes", value=False,
                                              help="Add random price and load spikes for stress testing (not recommended for baseline evaluation)")

        if tariff_mode == "cps_llp":
            enable_random_spikes = False  # Force disable in published mode

        elec_price = st.number_input("Base Electricity Price ($/kWh)", value=0.085, min_value=0.0, step=0.005, format="%.3f")
        demand_charge = st.number_input("Demand Charge ($/kW-month)", value=10.88, min_value=0.0, step=0.5,
                                       help="CPS Energy summer demand charge. Default: $10.88/kW (Large L&P tariff)")

        st.subheader("🌡️ Demand Response / Pre-cooling")
        demand_response = st.checkbox("Enable HVAC Pre-cooling", value=True,
                                      help="Allow controller to optimize HVAC schedule to shift cooling load away from expensive periods")

        # occupancy-aware comfort bands (new)
        occupancy_aware = st.checkbox("Occupancy-aware comfort bands", value=True,
                                     help="Use different temperature bands for occupied (weekdays 8am-5pm) vs unoccupied hours")

        if occupancy_aware:
            st.info("📅 **Occupied Schedule:** Weekdays 08:00-17:00 (Mon-Fri only)")

            with st.expander("Occupied Comfort Settings (Weekdays 8am-5pm)", expanded=False):
                col1, col2 = st.columns(2)
                with col1:
                    temp_min_occ = st.slider("Min Temp - Occupied (°F)", 66.0, 74.0, 70.0, 0.5,
                                           help="Occupied minimum")
                    temp_max_occ = st.slider("Max Temp - Occupied (°F)", 72.0, 78.0, 74.0, 0.5,
                                           help="Occupied maximum")
                with col2:
                    temp_target_occ = st.slider("Target - Occupied (°F)", temp_min_occ, temp_max_occ, 72.0, 0.5,
                                              help="Teacher preference")

            with st.expander("Unoccupied Comfort Settings (Nights/Weekends)", expanded=False):
                col1, col2 = st.columns(2)
                with col1:
                    temp_min_unocc = st.slider("Min Temp - Unoccupied (°F)", 60.0, 72.0, 68.0, 0.5,
                                             help="Energy savings mode")
                    temp_max_unocc = st.slider("Max Temp - Unoccupied (°F)", 75.0, 85.0, 79.0, 0.5,
                                             help="Relaxed bound")
                with col2:
                    temp_target_unocc = st.slider("Target - Unoccupied (°F)", temp_min_unocc, temp_max_unocc, 76.0, 0.5,
                                                 help="Drift allowed")

            # legacy values (for fallback)
            temp_min = temp_min_occ
            temp_max = temp_max_occ
            temp_target = temp_target_occ
        else:
            with st.expander("Temperature Controls (Fixed)"):
                temp_min = st.slider("Min Indoor Temp (°F)", min_value=65.0, max_value=74.0, value=70.0, step=0.5)
                temp_max = st.slider("Max Indoor Temp (°F)", min_value=72.0, max_value=80.0, value=75.0, step=0.5)
                temp_target = st.slider("Target Temp (°F)", min_value=temp_min, max_value=temp_max, value=72.5, step=0.5)
            # Set occupancy values to match fixed values
            temp_min_occ = temp_min
            temp_max_occ = temp_max
            temp_target_occ = temp_target
            temp_min_unocc = temp_min
            temp_max_unocc = temp_max
            temp_target_unocc = temp_target

        # pre-cooling window strategy (new)
        with st.expander("Pre-cooling Window Strategy", expanded=False):
            precool_enabled = st.checkbox("Enable strategic pre-cooling", value=False,
                                         help="Pre-cool before peak hours to reduce load during expensive periods")
            if precool_enabled:
                col1, col2 = st.columns(2)
                with col1:
                    precool_start = st.number_input("Pre-cool start (hour)", 0, 23, 12, 1,
                                                   help="Start hour for pre-cooling window (default 12:00)")
                    precool_delta = st.number_input("Pre-cool delta (°F)", 0.0, 5.0, 1.0, 0.5,
                                                   help="How much cooler to target (default 1.0°F)")
                with col2:
                    precool_end = st.number_input("Pre-cool end (hour)", 0, 23, 15, 1,
                                                 help="End hour for pre-cooling window (default 15:00)")
                    max_setpoint_rate = st.number_input("Max setpoint rate (°F/step)", 0.2, 2.0, 0.5, 0.1,
                                                       help="Anti-chatter: limit setpoint changes per timestep")
            else:
                precool_start = 12
                precool_end = 15
                precool_delta = 1.0
                max_setpoint_rate = 0.5

        # demand cap soft constraint (new)
        with st.expander("Demand Cap (Peak Control)", expanded=False):
            demand_cap_enabled = st.checkbox("Enable demand cap", value=False,
                                            help="Soft constraint to limit grid import peak")
            if demand_cap_enabled:
                demand_cap_pct = st.slider("Demand cap (% of baseline peak)", 50, 100, 90, 5,
                                          help="Set cap as percentage of baseline peak demand")
                st.info(f"⚡ Cap will be computed from baseline peak × {demand_cap_pct}%")
            else:
                demand_cap_pct = 90

        st.subheader("🔋 Battery Retrofit (Optional)")
        use_battery = st.checkbox("Include Battery Storage", value=False, help="Simulate adding a battery system. Uncheck to see results with load shifting only.")
        
        # battery size selection
        batt_options = {
            "Small (100 kWh)": 100.0,
            "Normal (300 kWh)": 300.0,
            "Large (600 kWh)": 600.0
        }
        batt_selection = st.selectbox("Battery Size", options=list(batt_options.keys()), index=1)
        battery_cap = batt_options[batt_selection]

        submitted = st.form_submit_button("Run New Simulation")

        if submitted:
            with st.spinner("Running simulation..."):
                try:
                    out_path = run_simulation(
                        days=days,
                        start_date=start_date_str,
                        freq=freq,
                        battery_capacity_kwh=battery_cap,
                        battery_enabled=use_battery,
                        controller_type=ctrl_type,
                        forecast_model=forecast_model,
                        mpc_lambda_peak=mpc_lambda_peak,
                        demand_charge_per_kw=demand_charge,
                        electricity_price=elec_price,
                        demand_response_enabled=demand_response,
                        building_temp_min_f=temp_min,
                        building_temp_max_f=temp_max,
                        building_temp_target_f=temp_target,
                        # occupancy-aware comfort bands (new)
                        occupancy_aware_comfort=occupancy_aware,
                        temp_min_occ_f=temp_min_occ,
                        temp_max_occ_f=temp_max_occ,
                        temp_target_occ_f=temp_target_occ,
                        temp_min_unocc_f=temp_min_unocc,
                        temp_max_unocc_f=temp_max_unocc,
                        temp_target_unocc_f=temp_target_unocc,
                        # pre-cooling strategy (new)
                        precool_enabled=precool_enabled,
                        precool_start_hour=precool_start,
                        precool_end_hour=precool_end,
                        precool_delta_f=precool_delta,
                        max_setpoint_rate_f_per_step=max_setpoint_rate,
                        # demand cap (new)
                        demand_cap_enabled=demand_cap_enabled,
                        demand_cap_pct_of_baseline=demand_cap_pct / 100.0,
                        tariff_mode=tariff_mode,
                        enable_random_spikes=enable_random_spikes,
                        training_lookback_days=training_lookback_days,
                        output_base_dir="outputs"
                    )
                    st.success(f"Simulation completed: {out_path}")
                    # Force reload of run list
                    st.rerun()
                except Exception as e:
                    st.error(f"Error running simulation: {e}")

    st.divider()
    
    outputs_dir = st.text_input("Outputs folder", value="outputs")
    runs = list_runs(outputs_dir)
    
    if not runs:
        st.warning("No runs found.")
        selected_run = None
    else:
        selected_run = st.selectbox("Select Run to Inspect", runs, index=0)

if not selected_run:
    st.stop()

# load data
metrics, base_ts, ai_ts, forecast_df, explanations, test_df = load_run(outputs_dir, selected_run)

# --- configuration card ---
with st.expander("Run Configuration", expanded=False):
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.write(f"**Controller:** {metrics.get('ai_metrics', {}).get('controller_name', 'Unknown')}")
        st.write(f"**Forecast Model:** {metrics.get('forecast_model', 'Unknown')}")
    with c2:
        if metrics.get('battery_enabled', True):
            st.write(f"**Battery:** {metrics.get('battery_capacity_kwh')} kWh")
        else:
            st.write("**Battery:** Disabled")
        st.write(f"**MPC Peak Weight:** {metrics.get('mpc_lambda_peak')}")
    with c3:
        st.write(f"**Freq:** {metrics.get('freq')}")
        tariff_label = "CPS LLP" if metrics.get('tariff_mode') == 'cps_llp' else "TOU Stress"
        st.write(f"**Tariff:** {tariff_label}")
    with c4:
        # Compute actual simulated days from metadata (more accurate than config 'days')
        sim_meta = metrics.get('simulation_metadata', {})
        actual_days = sim_meta.get('actual_duration_days', metrics.get('days'))
        st.write(f"**Days:** {actual_days:.1f}")
        if metrics.get('enable_random_spikes', False):
            st.write("**Spikes:** ⚡ Enabled")

# --- data validation card ---
with st.expander("Data Validation (Calibration Check)", expanded=True):
    # Display actual simulation period to prevent silent errors
    sim_meta = metrics.get('simulation_metadata', {})
    if sim_meta:
        st.markdown("#### ✅ Simulation Period Verification")
        vcol1, vcol2, vcol3, vcol4 = st.columns(4)
        with vcol1:
            st.metric("Requested Days", sim_meta.get('requested_days', '?'))
        with vcol2:
            actual_days = sim_meta.get('actual_duration_days', 0)
            st.metric("Actual Days", f"{actual_days:.1f}")
        with vcol3:
            st.metric("Steps", f"{sim_meta.get('actual_steps', 0):,}")
        with vcol4:
            start = sim_meta.get('actual_start', '')
            end = sim_meta.get('actual_end', '')
            if start and end:
                start_date = start.split()[0]  # Extract date part
                end_date = end.split()[0]
                st.metric("Period", f"{start_date} → {end_date}")

        # Warning if mismatch
        requested = sim_meta.get('requested_days', 0)
        actual = sim_meta.get('actual_duration_days', 0)
        if abs(requested - actual) > 0.5:
            st.error(f"⚠️ MISMATCH: Requested {requested} days but simulated {actual:.1f} days!")

        st.divider()

    # calculate stats for the full run (using test set ai_ts as it represents the simulation realization)
    # ideally we'd screen the whole generated period, but ai_ts is good enough proxy for intensity

    avg_load = ai_ts["load_kw"].mean()
    sim_monthly_kwh = avg_load * 730  # approx monthly hours
    sim_peak = ai_ts["load_kw"].max()

    # validation ranges
    valid_monthly = (35000, 60000)
    valid_peak = (70, 130)

    v1, v2, v3 = st.columns(3)
    with v1:
        st.metric("Simulated Monthly Energy", f"{sim_monthly_kwh:,.0f} kWh", help="Target: 35k - 60k kWh")
        if valid_monthly[0] <= sim_monthly_kwh <= valid_monthly[1]:
            st.success("✅ Monthly Energy in Range")
        else:
            st.warning(f"⚠️ Monthly Energy Out of Range ({valid_monthly[0]/1000}k-{valid_monthly[1]/1000}k)")

    with v2:
        st.metric("Simulated Peak Load", f"{sim_peak:.1f} kW", help="Target: 70 - 130 kW")
        if valid_peak[0] <= sim_peak <= valid_peak[1]:
            st.success("✅ Peak Load in Range")
        elif sim_peak < valid_peak[0]:
            st.warning("⚠️ Peak too Low (Target >70 kW)") # Winter min
        else:
             st.warning("⚠️ Peak too High")

    with v3:
        price_val = metrics.get('electricity_price', 0.085)
        st.metric("Effective Price Used", f"${price_val:.3f} /kWh")
        st.info("Validation based on 2025 Utility Data")

# --- top level metrics ---
col1, col2, col3, col4, col5 = st.columns(5)
with col1:
    cost_base = metrics['baseline_metrics']['net_cost_usd']
    cost_ai = metrics['ai_metrics']['net_cost_usd']
    saving = cost_base - cost_ai
    if saving > 0:
        st.metric("Total Cost", f"${cost_ai:.2f}", delta=f"${saving:.2f} saved", delta_color="off")
        st.markdown("<span style='color:#00cc66;font-size:0.9em'>✓ AI saved money</span>", unsafe_allow_html=True)
    else:
        st.metric("Total Cost", f"${cost_ai:.2f}", delta=f"${abs(saving):.2f} extra", delta_color="off")
        st.markdown("<span style='color:#ff4444;font-size:0.9em'>✗ AI cost more</span>", unsafe_allow_html=True)
with col2:
    peak_ai = metrics['ai_metrics']['peak_import_kw']
    peak_base = metrics['baseline_metrics']['peak_import_kw']
    peak_reduction = peak_base - peak_ai
    st.metric("Peak Import (AI)", f"{peak_ai:.1f} kW",
              delta=f"-{peak_reduction:.1f} kW vs Base" if peak_reduction > 0 else f"+{abs(peak_reduction):.1f} kW",
              delta_color="inverse")
with col3:
    st.metric("Load MAE", f"{metrics['forecast_metrics']['load_mae']:.3f} kW")
with col4:
    # Reserved for future metrics
    pass
with col5:
    # find peak time
    peak_idx = ai_ts["grid_power_kw"].idxmax()
    peak_time = ai_ts.loc[peak_idx, "timestamp"]
    st.metric("Peak Event", peak_time.strftime("%d %b %H:%M"), help="Time of highest grid demand")

# --- peak metrics panel ---
with st.expander("🔌 Peak Demand Analysis (Baseline vs AI)", expanded=True):
    st.markdown("""
    **Understanding Peak Metrics:**
    - **Peak Campus Load**: Maximum total building power demand (kW)
    - **Peak Grid Import Baseline**: Maximum power drawn from grid with baseline controller (kW)
    - **Peak Grid Import AI**: Maximum power drawn from grid with AI controller (kW)

    *Peak load = campus demand; peak import = grid draw after battery/HVAC actions*
    """)

    p1, p2, p3 = st.columns(3)

    with p1:
        # campus peak load (should be same for both)
        peak_campus_load = ai_ts["load_kw"].max()
        st.metric("Peak Campus Load", f"{peak_campus_load:.1f} kW",
                 help="Maximum building demand (same for baseline and AI)")

    with p2:
        # baseline peak import
        peak_base = metrics['baseline_metrics']['peak_import_kw']
        st.metric("Peak Grid Import (Baseline)", f"{peak_base:.1f} kW",
                 help="Maximum grid draw with baseline controller")

    with p3:
        # ai peak import
        peak_ai = metrics['ai_metrics']['peak_import_kw']
        peak_reduction = peak_base - peak_ai
        reduction_pct = (peak_reduction / peak_base * 100) if peak_base > 0 else 0

        delta_str = f"-{peak_reduction:.1f} kW ({reduction_pct:.1f}%)" if peak_reduction > 0 else f"+{abs(peak_reduction):.1f} kW"
        st.metric("Peak Grid Import (AI)", f"{peak_ai:.1f} kW",
                 delta=delta_str,
                 delta_color="inverse",
                 help="Maximum grid draw with AI controller")

    # explanation text with proper period-based calculation
    demand_charge_per_kw = metrics.get('demand_charge_per_kw', 10.88)
    sim_meta = metrics.get('simulation_metadata', {})
    actual_days = sim_meta.get('actual_duration_days', metrics.get('days', 30))

    # monthly equivalent savings (full month)
    demand_savings_monthly = peak_reduction * demand_charge_per_kw

    # actual simulation period savings (prorated)
    demand_savings_sim = demand_savings_monthly * (actual_days / 30.0)

    if peak_reduction > 0:
        st.success(f"✅ **AI reduced peak demand by {peak_reduction:.1f} kW ({reduction_pct:.1f}%)**")
        st.markdown(f"""
        **Demand Charge Savings:**
        - This simulation period ({actual_days:.1f} days): **${demand_savings_sim:.2f}**
        - Monthly equivalent (30 days): **${demand_savings_monthly:.2f}/month**
        """)
    else:
        st.warning(f"⚠️ AI did not reduce peak demand. Consider adjusting MPC peak weight or battery capacity.")

# --- tabs ---
# hide export tab? no keep it.
tab_names = ["🌦️ Weather Impact", "📊 Evaluation", "💡 Risks & Recommendations", "🧠 Explainability", "📤 Export"]
tab_weather, tab_eval, tab_risks, tab_explain, tab_export = st.tabs(tab_names)

with tab_weather:
    st.subheader("Weather Drives Demand")
    st.markdown("Extreme weather drives HVAC usage, creating power peaks. This tool uses AI to predict these peaks and take action.")
    
    if test_df is not None and "temp_f" in test_df.columns:
        # 1. temp vs load scatter/line
        # identify hottest day
        daily_max_temp = test_df.set_index("timestamp").resample("D")["temp_f"].max()
        hottest_day_date = daily_max_temp.idxmax().date()
        
        st.info(f"🔥 **Hottest Day Identified:** {hottest_day_date.strftime('%A, %B %d')}. The system anticipates high loads on this day.")
        
        # dual axis plot
        fig_w = go.Figure()
        fig_w.add_trace(go.Scatter(x=test_df["timestamp"], y=test_df["load_kw"], name="Campus Load (kW)", line=dict(color="#1f77b4", width=2)))
        fig_w.add_trace(go.Scatter(x=test_df["timestamp"], y=test_df["temp_f"], name="Temperature (°F)", yaxis="y2", line=dict(color="#ff7f0e", width=2, dash="dot")))
        
        # annotate peak load on hottest day
        hottest_day_mask = test_df["timestamp"].dt.date == hottest_day_date
        hottest_day_data = test_df[hottest_day_mask]
        if not hottest_day_data.empty:
            peak_load_idx = hottest_day_data["load_kw"].idxmax()
            peak_load_val = hottest_day_data.loc[peak_load_idx, "load_kw"]
            peak_load_ts = hottest_day_data.loc[peak_load_idx, "timestamp"]
            
            fig_w.add_annotation(x=peak_load_ts, y=peak_load_val,
                                 text=f"Peak Load: {peak_load_val:.0f} kW",
                                 showarrow=True, arrowhead=1, ax=0, ay=-40)

        fig_w.update_layout(
            title="Weather vs. Campus Load",
            xaxis_title="Time",
            yaxis=dict(title="Load (kW)"),
            yaxis2=dict(title="Temperature (°F)", overlaying="y", side="right"),
            legend=dict(x=0, y=1.1, orientation="h"),
            hovermode="x unified"
        )
        st.plotly_chart(fig_w, width='stretch')
    else:
        st.warning("Weather data not available for this run.")

with tab_risks:
    st.subheader("⚠️ Top 5 Peak Risk Windows")
    st.markdown("The AI forecasts these high-risk periods. **Recommendations** define how to save costs during these times.")
    
    risk_df = get_top_peak_windows(ai_ts, top_n=5)
    
    # Display as a nice table with recommendations
    for i, row in risk_df.iterrows():
        ts_str = row["timestamp"].strftime("%Y-%m-%d %H:%M")
        load_val = row["load_kw"]
        grid_val = row["grid_power_kw"]
        
        with st.expander(f"Risk #{i+1}: {ts_str} (Grid Import: {grid_val:.1f} kW)", expanded=(i==0)):
            cR1, cR2 = st.columns([1, 2])
            with cR1:
                st.metric("Grid Import", f"{grid_val:.1f} kW")
                st.metric("Building Load", f"{load_val:.1f} kW")
                if metrics.get('battery_enabled', False) and 'soc_kwh' in row:
                     st.metric("Battery SoC", f"{row['soc_kwh']:.1f} kWh")
            
            with cR2:
                 st.subheader("💡 Analysis & Recommendations")
                 # generate recs
                 # we need max load for context, which we have in risk_df context or general stats
                 max_load_global = ai_ts["load_kw"].max()
                 recs = get_recommendations(row, max_load_global)
                 
                 for rec in recs:
                     st.markdown(f"- {rec}")


with tab_eval:
    st.subheader("Forecast Quality")
    if forecast_df is not None:
        # load vs predicted
        fig_load = go.Figure()
        # we need actual load from ai_ts which matches forecast timestamp
        # ai_ts and forecast_df should be aligned on test set
        
        fig_load.add_trace(go.Scatter(x=forecast_df["timestamp"], y=ai_ts["load_kw"], name="Actual Load", line=dict(color="blue")))
        fig_load.add_trace(go.Scatter(x=forecast_df["timestamp"], y=forecast_df["load_kw_f"], name="Predicted Load", line=dict(color="red", dash="dash")))
        fig_load.update_layout(title="Load Forecasting", xaxis_title="Time", yaxis_title="Power (kW)")
        st.plotly_chart(fig_load, width='stretch')
        
        # weather vs load (new)
        if test_df is not None and "temp_f" in test_df.columns:
             fig_weather = go.Figure()
             fig_weather.add_trace(go.Scatter(x=test_df["timestamp"], y=test_df["load_kw"], name="Load (kW)", yaxis="y1", line=dict(color="blue", width=1)))
             fig_weather.add_trace(go.Scatter(x=test_df["timestamp"], y=test_df["temp_f"], name="Temp (°F)", yaxis="y2", line=dict(color="orange", width=1)))
             
             fig_weather.update_layout(
                 title="Load vs Temperature",
                 xaxis_title="Time",
                 yaxis=dict(title="Load (kW)"),
                 yaxis2=dict(title="Temperature (°F)", overlaying="y", side="right")
             )
             st.plotly_chart(fig_weather, width='stretch')

    st.divider()
    st.subheader("Microgrid Control")
    
    # combined plot: grid import, battery power, soc, price
    # let's show grid import for baseline vs ai
    
    fig_grid = go.Figure()
    fig_grid.add_trace(go.Scatter(x=base_ts["timestamp"], y=base_ts["grid_power_kw"], name="Baseline Grid Import", line=dict(color="gray", width=1)))
    fig_grid.add_trace(go.Scatter(x=ai_ts["timestamp"], y=ai_ts["grid_power_kw"], name="AI Grid Import", line=dict(color="green", width=2)))
    
    # highlight peak
    peak_ai = ai_ts.loc[ai_ts["grid_power_kw"].idxmax()]
    fig_grid.add_annotation(x=peak_ai["timestamp"], y=peak_ai["grid_power_kw"],
                            text=f"AI Peak: {peak_ai['grid_power_kw']:.1f} kW", showarrow=True, arrowhead=1)
    
    fig_grid.update_layout(title="Grid Import Power (kW)", xaxis_title="Time", yaxis_title="Power (kW)")
    st.plotly_chart(fig_grid, width='stretch')
    
    colA, colB = st.columns(2)
    
    show_battery = metrics.get('battery_enabled', True)
    
    if show_battery:
        # create combined dataframe for baseline vs ai comparison
        base_plot = base_ts[["timestamp", "soc_kwh", "p_batt_kw"]].copy()
        base_plot["policy"] = "Baseline"
        ai_plot = ai_ts[["timestamp", "soc_kwh", "p_batt_kw"]].copy()
        ai_plot["policy"] = "AI"
        combined = pd.concat([base_plot, ai_plot], ignore_index=True)
        
        with colA:
            fig_soc = px.line(combined, x="timestamp", y="soc_kwh", color="policy", title="Battery SoC (kWh)")
            st.plotly_chart(fig_soc, width='stretch')
        with colB:
            fig_pow = px.line(combined, x="timestamp", y="p_batt_kw", color="policy", title="Battery Power (kW)")
            st.plotly_chart(fig_pow, width='stretch')
    else:
        st.info("Battery is disabled for this run. No SoC or Battery Power plots.")

    # thermal / hvac charts (if demand response enabled)
    show_thermal = "temp_indoor_f" in ai_ts.columns and "hvac_kw" in ai_ts.columns
    if show_thermal:
        st.divider()
        st.subheader("🌡️ Demand Response / Pre-cooling")

        colT1, colT2 = st.columns(2)

        with colT1:
            # Indoor vs Outdoor Temperature
            fig_temp = go.Figure()
            fig_temp.add_trace(go.Scatter(
                x=ai_ts["timestamp"],
                y=ai_ts["temp_indoor_f"],
                name="Indoor Temp (AI)",
                line=dict(color="blue", width=2)
            ))
            if "temp_outdoor_f" in ai_ts.columns:
                fig_temp.add_trace(go.Scatter(
                    x=ai_ts["timestamp"],
                    y=ai_ts["temp_outdoor_f"],
                    name="Outdoor Temp",
                    line=dict(color="red", width=1, dash="dot")
                ))

            # Add comfort band
            if "comfort_violation_f" in metrics.get('ai_metrics', {}):
                temp_min = metrics.get('building_temp_min_f', 70.0)
                temp_max = metrics.get('building_temp_max_f', 75.0)
                fig_temp.add_hrect(
                    y0=temp_min, y1=temp_max,
                    fillcolor="green", opacity=0.1,
                    annotation_text="Comfort Band",
                    annotation_position="top left"
                )

            fig_temp.update_layout(
                title="Indoor Temperature Control",
                xaxis_title="Time",
                yaxis_title="Temperature (°F)",
                hovermode="x unified"
            )
            st.plotly_chart(fig_temp, width='stretch')

        with colT2:
            # HVAC Power
            fig_hvac = go.Figure()

            # Add baseline HVAC if available
            if "hvac_kw" in base_ts.columns:
                fig_hvac.add_trace(go.Scatter(
                    x=base_ts["timestamp"],
                    y=base_ts["hvac_kw"],
                    name="HVAC (Baseline)",
                    line=dict(color="gray", width=1)
                ))

            fig_hvac.add_trace(go.Scatter(
                x=ai_ts["timestamp"],
                y=ai_ts["hvac_kw"],
                name="HVAC (AI)",
                line=dict(color="purple", width=2)
            ))

            fig_hvac.update_layout(
                title="HVAC Cooling Power",
                xaxis_title="Time",
                yaxis_title="Power (kW)",
                hovermode="x unified"
            )
            st.plotly_chart(fig_hvac, width='stretch')

        # Comfort metrics - Human-readable format
        if "comfort_violations_count" in metrics.get('ai_metrics', {}):
            st.markdown("### 🌡️ Comfort Analysis")

            # Calculate human-readable metrics
            total_steps = len(ai_ts)
            freq_minutes = 15  # Assume 15-min frequency
            violation_steps = metrics['ai_metrics']['comfort_violations_count']
            violation_minutes = violation_steps * freq_minutes
            total_minutes = total_steps * freq_minutes
            comfort_pct = 100 * (1 - violation_steps / total_steps) if total_steps > 0 else 100

            # Separate occupied vs unoccupied (assuming 7am-6pm M-F as occupied)
            if "timestamp" in ai_ts.columns and "comfort_violation_f" in ai_ts.columns:
                ai_ts_copy = ai_ts.copy()
                ai_ts_copy["hour"] = pd.to_datetime(ai_ts_copy["timestamp"]).dt.hour
                ai_ts_copy["dow"] = pd.to_datetime(ai_ts_copy["timestamp"]).dt.dayofweek
                ai_ts_copy["is_occupied"] = ((ai_ts_copy["dow"] < 5) &
                                             (ai_ts_copy["hour"] >= 7) &
                                             (ai_ts_copy["hour"] < 18))

                occupied_violations = ((ai_ts_copy["is_occupied"]) &
                                      (ai_ts_copy["comfort_violation_f"] > 0)).sum()
                occupied_total = ai_ts_copy["is_occupied"].sum()
                occupied_minutes = occupied_violations * freq_minutes

                max_violation_occupied = ai_ts_copy[ai_ts_copy["is_occupied"]]["comfort_violation_f"].max()
            else:
                occupied_minutes = violation_minutes
                occupied_total = total_steps
                max_violation_occupied = metrics['ai_metrics'].get('max_comfort_violation_f', 0)

            colC1, colC2, colC3, colC4 = st.columns(4)
            with colC1:
                st.metric(
                    "Comfort Maintained",
                    f"{comfort_pct:.1f}%",
                    help="Percentage of time within comfort band"
                )
            with colC2:
                st.metric(
                    "Violations (Total)",
                    f"{violation_minutes:.0f} min",
                    delta=f"{violation_steps} timesteps",
                    help=f"Out of {total_minutes:.0f} total minutes"
                )
            with colC3:
                st.metric(
                    "Violations (Occupied)",
                    f"{occupied_minutes:.0f} min",
                    help="Violations during occupied hours (M-F 7am-6pm)"
                )
            with colC4:
                st.metric(
                    "Max Violation",
                    f"{max_violation_occupied:.1f} °F",
                    help="Maximum temperature deviation from comfort band"
                )

            # Comfort assessment
            if comfort_pct >= 98:
                st.success("✅ **Excellent comfort**: Student comfort and learning environment protected (>98% within band)")
            elif comfort_pct >= 95:
                st.info("ℹ️ **Good comfort**: Minor violations, acceptable for energy savings (95-98% within band)")
            else:
                st.warning(f"⚠️ **Comfort concerns**: {100-comfort_pct:.1f}% of time outside comfort band. Consider relaxing peak weight or adjusting comfort margins.")

    st.markdown("---")
    st.subheader("🚨 Peak Event Drilldown")
    
    # Identify Peak
    idx_max_import = ai_ts["grid_power_kw"].idxmax()
    peak_row = ai_ts.loc[idx_max_import]
    peak_ts = peak_row["timestamp"]
    
    colP1, colP2 = st.columns([1, 2])
    with colP1:
        st.write(f"**Peak Timestamp:** {peak_ts}")
        st.metric("Peak Grid Import", f"{peak_row['grid_power_kw']:.2f} kW")
        st.metric("Peak Grid Import", f"{peak_row['grid_power_kw']:.2f} kW")
        if show_battery:
            st.metric("Battery Power", f"{peak_row['p_batt_kw']:.2f} kW", help="Positive=Discharge, Negative=Charge")
            st.metric("SoC", f"{peak_row['soc_kwh']:.2f} kWh")

        
    with colP2:
        # Get explanation for this timestamp if available
        expl_text = "No explanation available."
        if explanations is not None:
            # explanation timestamp matches row timestamp
            # Use string matching or fuzzy? Usually exact match if from same run
            # explanations['timestamp'] is datetime
            expl_row = explanations[explanations["timestamp"] == peak_ts]
            if not expl_row.empty:
                r = expl_row.iloc[0]
                expl_text = f"**Action:** {r['action']}  \n**Reason:** {r['reason']}  \n"
                if 'price_now' in r and pd.notna(r.get('price_now')):
                    expl_text += f"*Price:* ${r['price_now']:.3f}/kWh  \n"
                if 'future_max_price' in r and pd.notna(r.get('future_max_price')):
                    expl_text += f"*Future Max Price:* ${r['future_max_price']:.3f}/kWh"
        
        st.info(f"Controller Status at Peak:\n\n{expl_text}")
        
        st.markdown(f"**Load:** {peak_row['load_kw']:.2f} kW")

with tab_explain:
    st.header("Controller Logic Inspector")
    if explanations is not None:
        # Time selector
        timestamp_list = explanations["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S").tolist()
        selected_ts_str = st.select_slider("Select Timestamp", options=timestamp_list)
        
        # Get row - convert string back to datetime for comparison
        selected_ts = pd.to_datetime(selected_ts_str)
        row = explanations[explanations["timestamp"] == selected_ts].iloc[0]
        
        c1, c2 = st.columns([1, 2])
        with c1:
            st.info(f"Action Taken: **{row['action']}**")
            st.markdown(f"**Reason:** {row['reason']}")
            
            # These fields only exist for ForecastInformed controller, not MPC
            if 'price_now' in row and pd.notna(row.get('price_now')):
                st.metric("Price Now", f"${row['price_now']:.3f}/kWh")
            if 'future_max_price' in row and pd.notna(row.get('future_max_price')):
                st.metric("Future Max", f"${row['future_max_price']:.3f}/kWh")
            if 'future_min_price' in row and pd.notna(row.get('future_min_price')):
                st.metric("Future Min", f"${row['future_min_price']:.3f}/kWh")
            # MPC-specific field
            if 'mpc_net_kw' in row and pd.notna(row.get('mpc_net_kw')):
                st.metric("MPC Decision (kW)", f"{row['mpc_net_kw']:.2f}")
            
        with c2:
            st.subheader("Decision Context")
            # Check for fields that may not exist with MPC controller
            if 'soc_kwh' in row and pd.notna(row.get('soc_kwh')):
                st.write(f"Current SoC: {row['soc_kwh']:.2f} kWh")
            if 'low_price_th' in row and pd.notna(row.get('low_price_th')):
                st.write(f"Low Price Threshold (25%): ${row['low_price_th']:.3f}")
            if 'high_price_th' in row and pd.notna(row.get('high_price_th')):
                st.write(f"High Price Threshold (75%): ${row['high_price_th']:.3f}")
            
            # Solar surplus removed - not part of this project
            
            # If MPC, show simpler context
            if 'mpc_net_kw' in row:
                st.info("This run used MPC (Model Predictive Control) which optimizes globally rather than using price thresholds.")
                
        # Timeline visual for this moment? Maybe later.
        
    else:
        st.warning("No explanation logs found for this run. Run a new simulation to generate them.")

with tab_export:
    st.header("📄 AI-Powered Simulation Report")

    # Check if API key is available
    has_api_key = os.environ.get('OPENROUTER_API_KEY') is not None

    if not has_api_key:
        st.error("⚠️ OpenRouter API key not found. Set OPENROUTER_API_KEY environment variable to generate AI reports.")
        st.code("export OPENROUTER_API_KEY='your-key-here'", language="bash")
        st.info("Get your API key at https://openrouter.ai/")
    else:
        # Auto-generate report if not already generated for this run
        report_key = f'ai_report_{selected_run}'

        if report_key not in st.session_state:
            with st.spinner("🧠 Grok AI is analyzing your simulation data... (15-30 seconds)"):
                try:
                    ai_report = generate_ai_report(
                        run_name=selected_run,
                        metrics=metrics,
                        base_ts=base_ts,
                        ai_ts=ai_ts,
                        explanations=explanations,
                        test_df=test_df
                    )
                    st.session_state[report_key] = ai_report
                    st.success("✅ AI Report Generated Successfully!")
                except Exception as e:
                    st.error(f"❌ Error generating AI report: {e}")
                    st.info("Falling back to basic report format...")
                    fallback = generate_markdown_report(selected_run, metrics, base_ts, ai_ts, explanations, test_df)
                    st.session_state[report_key] = fallback

        # Display the report
        if report_key in st.session_state:
            st.download_button(
                label="⬇️ Download Report (.md)",
                data=st.session_state[report_key],
                file_name=f"ai_report_{selected_run}.md",
                mime="text/markdown",
                type="primary",
                use_container_width=True
            )

            if st.button("🔄 Regenerate Report", use_container_width=True):
                del st.session_state[report_key]
                st.rerun()

            st.divider()
            st.markdown("### 📋 Report Preview")
            st.markdown(st.session_state[report_key])
