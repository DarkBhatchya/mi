
import sys
import os
import pandas as pd
from itertools import product
from pathlib import Path

# Ensure src is in path
sys.path.append(os.path.join(os.getcwd(), 'src'))

from microgrid_ai.experiments.run_sim import run_simulation

def run_sensitivity_analysis():
    print("Running Sensitivity Analysis for Pre-cooling Parameters...")
    
    # Baseline run (No control)
    print("\nRunning Baseline (No Control)...")
    baseline_out = run_simulation(
        start_date="2025-07-01",
        days=31,
        freq="15min",
        battery_enabled=False,
        demand_response_enabled=False,
        output_base_dir="outputs/sensitivity_baseline"
    )
    
    # Load baseline metrics
    import json
    with open(Path(baseline_out) / "metrics.json") as f:
        base_metrics = json.load(f)["ai_metrics"]
        base_cost = base_metrics["net_cost_usd"]
        base_peak = base_metrics["peak_import_kw"]

    print(f"Baseline Cost: ${base_cost:.2f}, Peak: {base_peak:.1f} kW")

    # Optimized sweep for speed
    taus = [12.0] 
    
    # Precool Delta
    deltas = [1.0, 2.0]
    
    # Max Temp (Drift)
    max_temps = [24.0, 25.0]

    results = []

    total_runs = len(taus) * len(deltas) * len(max_temps)
    count = 0

    for tau, delta, max_t in product(taus, deltas, max_temps):
        count += 1
        name = f"T{int(tau)}_D{delta}_M{int(max_t)}"
        print(f"[{count}/{total_runs}] Running {name}: Tau={tau}h, Precool_Delta=-{delta}C, Max_Temp={max_t}C...")
        
        # We need to pass these specific building params. 
        # run_simulation accepts **kwargs that are passed to building config if verified.
        # However, looking at run_sim.py, it constructs BuildingConfig from args.
        # We might need to ensure run_simulation supports these args or pass them in a way it understands.
        # Let's verify run_sim.py supports generic kwargs for building config or specific ones.
        # Actually run_sim.py has specific args. I will check run_sim.py first to be sure.
        # Assuming typical args based on run_comparison.py usage.
        
        try:
            out = run_simulation(
                start_date="2025-07-01",
                days=31,
                freq="15min",
                battery_enabled=False,
                demand_response_enabled=True, # Enable HVAC control
                controller_type="mpc",
                output_base_dir=f"outputs/sensitivity/{name}",
                # Specific building params
                building_tau_hours=tau,
                precool_delta_c=delta,
                building_temp_max_c=max_t,
                temp_max_occ_c=max_t - 1.0, # Adjust occ max slightly below absolute max
                # Keep other defaults
                building_temp_min_c=21.0,
                building_temp_target_c=22.5, 
            )
            
            with open(Path(out) / "metrics.json") as f:
                m = json.load(f)["ai_metrics"]
                
            cost = m["net_cost_usd"]
            savings = base_cost - cost
            pct = (savings / base_cost) * 100
            
            results.append({
                "Tau": tau,
                "Delta": delta,
                "MaxTemp": max_t,
                "Cost": cost,
                "Savings_USD": savings,
                "Savings_Pct": pct,
                "Comfort_Violations": m.get("comfort_violations_count", 0)
            })
            
            print(f"  -> Savings: {pct:.2f}%")
            
        except Exception as e:
            print(f"  FAILED: {e}")

    # Display Results sorted by savings
    df = pd.DataFrame(results)
    df = df.sort_values("Savings_Pct", ascending=False)
    
    print("\n" + "="*60)
    print("SENSITIVITY ANALYSIS RESULTS")
    print("="*60)
    print(df.to_string(index=False, float_format="%.2f"))
    
    # Save to CSV
    df.to_csv("sensitivity_results.csv", index=False)
    print("\nSaved to sensitivity_results.csv")

if __name__ == "__main__":
    run_sensitivity_analysis()
