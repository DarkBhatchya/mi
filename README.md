# Presidential AI Challenge – Track 2 Microgrid Control Room

## What this is 
This project is a **working, interactive dashboard** that demonstrates how AI can help a school or other large building **lower electricity costs and reduce peak demand**.

You click **Run**, and the app:
1) generates or loads building energy data,
2) runs a simulation of the campus interacting with the electric grid (a “microgrid” model),
3) compares a **baseline strategy** vs an **AI strategy**, and
4) shows the results in charts and a report.

If you only remember one thing:
> **It’s a “control room” that shows whether an AI controller can reduce a building’s energy bill and peak demand—without breaking comfort/constraints.**

---

## Why this matters
Many commercial electricity bills are driven by two things:
- **Energy use (kWh)**: how much electricity you used
- **Peak demand (kW)**: the highest short-term power draw in the billing period (often tied to demand charges)

A single hot afternoon can set the month’s peak. This tool is built to answer:
- “Can an AI controller reduce the peak without making the building uncomfortable?”
- “How much would that reduce the bill under a realistic tariff model?”

---

## What you can do in the dashboard
- Run a simulation over a chosen time window and timestep (e.g., 15 minutes)
- Compare **Baseline vs AI**:
  - total cost ($)
  - peak grid import / peak demand (kW)
  - total grid energy imported (kWh)
  - forecast accuracy (how well the model predicted load)
  - comfort/constraint violations (if enabled)
- Inspect “peak events” and see why the controller acted the way it did
- Export a run report (Markdown) for a submission/poster

---

## What “AI” means here (not a chatbot)
The “AI” in this project is a control method that **plans ahead**:
- A forecaster predicts near-future conditions (e.g., load)
- A controller (Model Predictive Control / MPC) chooses actions each timestep to reduce cost and peak demand while respecting constraints

For the full technical design and architecture, see the existing technical docs in the repo ( `SYSTEM_ARCHITECTURE.md`).

---

## What’s included vs what’s optional
This starter includes a complete working pipeline with **synthetic sample data** so you can demo immediately.

Depending on configuration, the simulator can model:
- building load
- grid import (and optional export)
- optional components like battery storage and other microgrid elements

---

## Features
- **Synthetic Data Generator:** Creates realistic load and price profiles.
- **Microgrid Simulator:** Simulates building load, battery dynamics, and grid interaction.
- **AI Controller:** Uses Model Predictive Control (MPC) to optimize cost and peak demand.
- **Interactive Dashboard:** Compare Baseline vs AI performance, inspect decisions, and visualize metrics.

## Installation & Setup

### 1. Clone the repository
```bash
git clone https://github.com/acrinion-oss/microgrid-control-room.git
cd paic_track2_starter
```

### 2. Create a virtual environment

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

**Windows (Command Prompt):**
```bash
python -m venv .venv
.venv\Scripts\activate.bat
```

**Windows (PowerShell):**
```bash
python -m venv .venv
.venv\Scripts\Activate.ps1
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

## Running the Dashboard

The easiest way to use the tool is via the Streamlit dashboard, which handles data generation and simulation execution for you.

```bash
streamlit run app/streamlit_app.py
```

- Open the URL shown in the terminal (usually `http://localhost:8501`).
- Configure simulation settings in the sidebar (Date parameters, Frequency, Battery size, etc.).
- Click **"Run New Simulation"** to generate data and see results.

## License
MIT
