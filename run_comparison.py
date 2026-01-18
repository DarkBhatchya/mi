#!/usr/bin/env python
"""
Run comparison simulations for July 2025:
1. Baseline (no battery, no HVAC control)
2. HVAC-only control (no battery, with demand response)
3. Battery + HVAC control (full optimization)
"""

import sys
import json
import pandas as pd
from pathlib import Path

sys.path.insert(0, 'src')

from microgrid_ai.experiments.run_sim import run_simulation

def run_all_scenarios():
    print("=" * 80)
    print("ICSI BUILDING SIMULATION - JULY 2025 COMPARISON")
    print("Real building data: 59,700 kWh total, 126 kW peak demand")
    print("=" * 80)
    print()

    scenarios = []

    # scenario 1: baseline (no battery, no hvac control)
    print("Running Scenario 1: Baseline (no control)...")
    out1 = run_simulation(
        start_date="2025-07-01",
        days=31,
        freq="15min",
        battery_enabled=False,
        demand_response_enabled=False,
        controller_type="mpc",
        mpc_lambda_peak=5.0,
        demand_charge_per_kw=10.88,
        electricity_price=0.085,
        output_base_dir="outputs"
    )
    scenarios.append(("Baseline (no control)", out1))
    print(f"✓ Completed: {out1}\n")

    # scenario 2: hvac-only control (no battery)
    print("Running Scenario 2: HVAC Pre-cooling Only...")
    out2 = run_simulation(
        start_date="2025-07-01",
        days=31,
        freq="15min",
        battery_enabled=False,
        demand_response_enabled=True,
        building_temp_min_c=21.0,
        building_temp_max_c=24.0,
        building_temp_target_c=22.5,
        controller_type="mpc",
        mpc_lambda_peak=5.0,
        demand_charge_per_kw=10.88,
        electricity_price=0.085,
        output_base_dir="outputs"
    )
    scenarios.append(("HVAC Control Only", out2))
    print(f"✓ Completed: {out2}\n")

    # scenario 3: battery + hvac control
    print("Running Scenario 3: Battery + HVAC Control...")
    out3 = run_simulation(
        start_date="2025-07-01",
        days=31,
        freq="15min",
        battery_capacity_kwh=300.0,
        battery_enabled=True,
        demand_response_enabled=True,
        building_temp_min_c=21.0,
        building_temp_max_c=24.0,
        building_temp_target_c=22.5,
        controller_type="mpc",
        mpc_lambda_peak=5.0,
        demand_charge_per_kw=10.88,
        electricity_price=0.085,
        output_base_dir="outputs"
    )
    scenarios.append(("Battery + HVAC Control", out3))
    print(f"✓ Completed: {out3}\n")

    # generate comparison report
    print("=" * 80)
    print("COMPARISON REPORT")
    print("=" * 80)
    print()

    results = []
    for name, out_path in scenarios:
        with open(Path(out_path) / "metrics.json") as f:
            metrics = json.load(f)

        # use ai metrics for controlled scenarios
        m = metrics["ai_metrics"]

        # check for comfort violations if hvac control was enabled
        comfort_violations = 0
        comfort_deg_hours = 0.0
        if "comfort_violations_count" in m:
            comfort_violations = m["comfort_violations_count"]
            comfort_deg_hours = m.get("comfort_violation_deg_hours", 0.0)

        results.append({
            "scenario": name,
            "import_kwh": m["import_kwh"],
            "peak_kw": m["peak_import_kw"],
            "cost_usd": m["net_cost_usd"],
            "energy_cost": m["import_cost_usd"],
            "demand_cost": m["demand_charge_usd"],
            "comfort_violations": comfort_violations,
            "comfort_deg_hours": comfort_deg_hours,
            "battery_cycles": m.get("batt_cycles_approx", 0.0)
        })

    # create dataframe for easy comparison
    df = pd.DataFrame(results)

    # calculate savings vs baseline
    baseline_cost = df.iloc[0]["cost_usd"]
    baseline_peak = df.iloc[0]["peak_kw"]

    print(f"{'Scenario':<30} {'Energy (kWh)':<15} {'Peak (kW)':<12} {'Total Cost':<15} {'Savings vs Baseline':<20}")
    print("-" * 100)

    for i, row in df.iterrows():
        savings = baseline_cost - row["cost_usd"]
        savings_pct = (savings / baseline_cost * 100) if baseline_cost > 0 else 0
        peak_reduction = baseline_peak - row["peak_kw"]
        peak_pct = (peak_reduction / baseline_peak * 100) if baseline_peak > 0 else 0

        print(f"{row['scenario']:<30} {row['import_kwh']:>10.1f} kWh {row['peak_kw']:>8.1f} kW "
              f"${row['cost_usd']:>10.2f}     ${savings:>7.2f} ({savings_pct:>5.1f}%)")

    print()
    print("=" * 80)
    print("DETAILED METRICS")
    print("=" * 80)
    print()

    for i, row in df.iterrows():
        print(f"{row['scenario']}:")
        print(f"  Energy Import: {row['import_kwh']:,.1f} kWh")
        print(f"  Peak Demand: {row['peak_kw']:.1f} kW")
        print(f"  Total Cost: ${row['cost_usd']:.2f}")
        print(f"    - Energy Cost: ${row['energy_cost']:.2f}")
        print(f"    - Demand Charge: ${row['demand_cost']:.2f}")

        if row['comfort_violations'] > 0:
            print(f"  ⚠️  Comfort Violations: {row['comfort_violations']} timesteps ({row['comfort_deg_hours']:.1f} °C-hours)")
        elif i > 0:  # only show for controlled scenarios
            print(f"  ✓ Comfort Violations: 0 (maintained comfort)")

        if row['battery_cycles'] > 0:
            print(f"  Battery Cycles: {row['battery_cycles']:.1f}")

        print()

    # calculate improvements
    print("=" * 80)
    print("SUMMARY")
    print("=" * 80)
    print()

    hvac_only = df.iloc[1]
    battery_hvac = df.iloc[2]

    hvac_savings = baseline_cost - hvac_only["cost_usd"]
    hvac_peak_reduction = baseline_peak - hvac_only["peak_kw"]

    battery_savings = baseline_cost - battery_hvac["cost_usd"]
    battery_peak_reduction = baseline_peak - battery_hvac["peak_kw"]

    print(f"HVAC Pre-cooling Only:")
    print(f"  Cost Savings: ${hvac_savings:.2f} ({hvac_savings/baseline_cost*100:.1f}%)")
    print(f"  Peak Reduction: {hvac_peak_reduction:.1f} kW ({hvac_peak_reduction/baseline_peak*100:.1f}%)")
    print(f"  Comfort Violations: {hvac_only['comfort_violations']} timesteps")
    print()

    print(f"Battery + HVAC Control:")
    print(f"  Cost Savings: ${battery_savings:.2f} ({battery_savings/baseline_cost*100:.1f}%)")
    print(f"  Peak Reduction: {battery_peak_reduction:.1f} kW ({battery_peak_reduction/baseline_peak*100:.1f}%)")
    print(f"  Comfort Violations: {battery_hvac['comfort_violations']} timesteps")
    print(f"  Battery Utilization: {battery_hvac['battery_cycles']:.1f} cycles/month")
    print()

    print("=" * 80)
    print("✓ Analysis complete! View detailed results in the Streamlit dashboard.")
    print("  Run: streamlit run app/streamlit_app.py")
    print("=" * 80)

if __name__ == "__main__":
    run_all_scenarios()
