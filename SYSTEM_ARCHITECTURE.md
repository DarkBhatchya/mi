# Microgrid Simulation System: Technical Reference

## 1. High-Level Architecture
The system is a specific **Model-In-The-Loop (MIL)** simulation for a commercial building microgrid. It involves generating high-resolution synthetic data from monthly bills, simulating physical assets (Battery, HVAC, Building Thermal Mass), and optimizing control using Model Predictive Control (MPC).

### Technologies
*   **Language**: Python 3.10+
*   **Frontend**: Streamlit
*   **Optimization Framework**: CVXPY
*   **Solvers**: OSQP (Primary, Warm-started), ECOS (Secondary Fallback), SCS (Tertiary).
*   **Data Stack**: Pandas, NumPy, Plotly.

---

## 2. Simulation Specifications
*   **Time Step ($\Delta t$)**: 15 minutes.
*   **Simulation Horizon**: Variable (typically 14 days to 1 year).
*   **MPC Lookahead Horizon**: 24 hours (96 steps).
*   **Re-planning Frequency**: Every 1 hour (4 steps), or immediately upon huge state deviation.

---

## 3. Data Generation (Synthetic Profiling)
**Source**: `src/microgrid_ai/data/monthly_baseline_2025.csv` (contains actual monthly kWh and kW peaks).
**Logic**: `src/microgrid_ai/data/synthetic.py`

The system synthesizes 15-minute interval data by creating a normalized "shape" and scaling it to match monthly billing totals.

### 3.1 Load Components
The unscaled load shape $L_{raw}(t)$ is composed of:
1.  **Base Load**: Constant $45.0 \text{ kW}$ (Always on).
2.  **Occupancy Load**: $28.0 \text{ kW}$ peak.
    *   Modeled as a logistics step function active approx 7 AM - 6 PM, M-F.
3.  **HVAC Proxy**: Driven by synthetic or actual temperature $T_{out}$.
    *   $P_{hvac} \approx 1.4 \text{ kW} \times \max(0, T_{out} - 68.0^\circ\text{F})$.
4.  **Noise**: Multiplicative Gaussian noise, $\sigma \approx 4\%$.

### 3.2 Scaling Algorithm
To ensure the simulation aligns with historical billing data, we compute a month-specific scaling factor $S$:

$$ S = \frac{\text{Actual Monthly kWh}}{\sum_{t \in Month} L_{raw}(t) \cdot \Delta t} $$

Final Load: $L_{final}(t) = S \cdot L_{raw}(t)$.

### 3.3 Pricing Model (`cps_llp` mode)
Based on CPS Energy Large Lighting & Power tariff:
*   **Base Rate**: $0.085$ $/kWh.
*   **Peak Premium**: $+0.025$ $/kWh during **Summer Peaks** (Jun-Sep, M-F, 3 PM - 7 PM).
*   **Feed-in Tariff**: Exports are credited at $50\%$ of the retail rate.

---

## 4. Physical Models
Defined in `src/microgrid_ai/sim/simulator.py` and `config.py`.

### 4.1 Battery Parameters
*   **Capacity**: $200 \text{ kWh}$
*   **Power Rating**: $100 \text{ kW}$ (Charge & Discharge)
*   **State of Charge (SOC) Limits**: $10\% - 95\%$
*   **Round-trip Efficiency**: $\approx 90\%$ ($\eta_{ch} = 0.95, \eta_{dis} = 0.95$)

**Difference Equation**:

$$ 
E_{t+1} = \begin{cases} 
E_t + P_{batt} \cdot \Delta t \cdot \eta_{ch} & \text{if charging } (P_{batt} < 0) \\
E_t + P_{batt} \cdot \Delta t / \eta_{dis} & \text{if discharging } (P_{batt} > 0)
\end{cases} 
$$

### 4.2 Building Thermal Model (RC Circuit)
A first-order Resistance-Capacitance model approximates indoor temperature evolution.
*   **Thermal Time Constant ($\tau$)**: $4.0 \text{ hours}$ (representing insulation quality).
*   **Cooling Efficiency ($k_{cool}$)**: $0.9^\circ\text{F} / \text{kWh}$.
*   **Comfort Range**: $70.0^\circ\text{F} - 75.0^\circ\text{F}$ (Target $72.5^\circ\text{F}$).

**Difference Equation**:

$$ T_{in, t+1} = T_{in, t} + \Delta t \left( \frac{T_{out, t} - T_{in, t}}{\tau} - k_{cool} \cdot P_{hvac, t} \right) $$

---

## 5. Control Logic (MPC)
**File**: `src/microgrid_ai/control/mpc_controller.py`

### 5.1 Optimization Formulation
The controller solves a convex optimization problem over a rolling horizon $H=24h$.

**Objective Function**:

$$ 
\min \sum_{k=0}^{H} \left( 
\underbrace{C_k \cdot P_{grid, k}}_{\text{Energy}} + 
\underbrace{\lambda_{peak} \cdot P_{peak}}_{\text{Demand}} + 
\underbrace{\lambda_{cycle} \cdot |P_{batt, k}|}_{\text{Battery}} + 
\underbrace{L_{comfort}}_{\text{HVAC}} 
\right) 
$$

**Weights**:
*   $\lambda_{peak} = 5.0$ $/kW (Applied to max grid import in horizon).
*   $\lambda_{cycle} = 0.01$ $/kWh (Discourages unnecessary cycling).
*   $L_{comfort} = 0.01 \text{ (tuned for } ^\circ\text{F)} \cdot \sum (T_{k} - T_{target})^2 + 1000 \cdot \sum (\text{Slack})$.

**Constraints**:
1.  **Power Balance**: $Load_k + P_{hvac, k} + P_{batt, k} = P_{grid, k}$
2.  **Peak Tracking**: $P_{peak} \ge P_{grid, k}$ for all $k$.
3.  **Soft Comfort**: $T_{min} - \epsilon \le T_k \le T_{max} + \epsilon$.

### 5.2 Performance Optimization
*   **Parameterization**: The convex problem is compiled **once** (C++ level canonicalization). Runtime updates only modify data pointers (prices, load forecast), allowing typical solve times of **~30-50ms**.
*   **Receding Horizon caching**: If the system state ($SOC$, $T_{in}$) follows the predicted trajectory, the planner reuses the previously computed plan for up to 1 hour to save compute.

---

## 6. Financial Metrics
*   **Energy Cost**: Sum of actual import $\times$ price.
*   **Demand Charge**: Calculated monthly. For partial simulations, it is scaled:

$$ \text{Charge} = P_{max} \times Rate \times \frac{\text{Sim Days}}{30} $$

*   **Export Revenue**: $\sum |P_{export}| \times Price \times 0.5$.
