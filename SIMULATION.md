# Fairview simulated fuel artifacts

This is an executed simulation fallback, not measured Fairview fuel data or a model trained on VED. It enables the existing EcoRoute dashboard without changing its routing or UI code. The checkpoint PDF has not been updated with these results.

## Files and reproduction

From the EcoRoute repository root with its existing Python 3.12 environment:

```powershell
.\.venv\Scripts\python.exe -m scripts.simulate_fuel
.\.venv\Scripts\python.exe -m scripts.run_evaluation --pairs data/processed/simulation_evaluation_pairs.csv
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The generator requires an existing GIS graph at `data/processed/fairview.graphml`. On first use it preserves its exact bytes as `data/processed/fairview_gis_only.graphml`. Subsequent runs use that backup, never the already-predicted graph. The original GIS report/checksum applies to this backup. To restore GIS-only mode, copy the backup over `fairview.graphml` and remove `fuel_metadata.json`; the GIS preview will then be available. Do not run the GIS-only inspector against the fuel-modified graph expecting its old checksum.

- `data/processed/fairview.graphml`: all 1,652 directed edges have positive `length` in meters, signed `grade`, assumed `speed_kph`, and predicted `fuel_liters` per segment.
- `data/processed/fuel_metadata.json`: required graph checksum, model ID, hypothetical vehicle profile, liters, and `prediction_source: simulation-trained`, plus model checksum, assumptions, and limitations.
- `models/fairview-synthetic-van-hgb-v1.joblib`: dictionary containing fitted scikit-learn `model`, ordered `feature_names`, target units, simulation parameters, and supported feature domain.
- `data/processed/simulated_edge_predictions.csv`: exact `(u,v,key)` IDs, input features, predicted rates/segment liters, and simulator reference liters.
- `data/processed/simulation_holdout_predictions.csv`: all 2,000 held-out synthetic predictions and reference rates.
- `data/processed/simulation_evaluation_pairs.csv`, `simulation_route_evaluation.csv`, `simulation_report.json`: reproducible pairs, all route outcomes, and metrics.

Independent model use:

```python
import joblib
import numpy as np
bundle = joblib.load('models/fairview-synthetic-van-hgb-v1.joblib')
# Ordered features: speed in km/h, signed grade as rise/run (0.05 = 5%).
rate_liters_per_km = bundle['model'].predict(np.array([[40.0, 0.05]]))[0]
segment_liters = rate_liters_per_km * 250.0 / 1000.0
```

Use inputs only within 15-90 km/h and -0.25 to 0.25 grade. The generator validates this domain before inference. The dashboard consumes the prepared graph, not the Joblib file directly. Its current simulation warning remains in place. The small demo artifacts and Joblib model are allowlisted in Git; large raw datasets remain ignored. GraphML and Joblib files preserve exact bytes through `.gitattributes` so checksum validation survives a fresh checkout. No new dependencies are required.

## Simulation assumptions

The hypothetical loaded gasoline van uses 3,000 kg mass, rolling coefficient 0.012, drag area 1.1 m2, air density 1.2 kg/m3, drivetrain efficiency 0.25, fuel energy 34.2 MJ/L, and continuous idle allowance 0.9 L/hour. These are illustrative assumptions, not specifications established for a real delivery vehicle.

At constant speed `v` in m/s and `theta = arctan(grade)`:

```
F = mass*g*(rolling_coefficient*cos(theta) + sin(theta))
    + 0.5*air_density*drag_area*v**2
L/km = max(F, 0)*1000/(efficiency*fuel_energy_J_per_L) + idle_L_per_hour/speed_kph
segment_L = predicted_L_per_km * length_m/1000
```

### CP3 sensitivity scenarios

The following low/nominal/high values are exploratory perturbations around the
current simulation settings, not sourced specifications or confidence intervals
for a real van. No specific vehicle has been selected. The ranges are intended
to show how route results respond to changes in assumptions:

| Assumption | Low | Nominal | High | Scenario rule |
| --- | ---: | ---: | ---: | --- |
| Vehicle mass | 2,400 kg | 3,000 kg | 3,600 kg | 20% below/above nominal |
| Assumed road-class speed | 0.9x | 1.0x | 1.1x | Scale each existing road-class speed, then clamp to 15-90 km/h |
| Effective fuel-to-wheel efficiency | 0.20 | 0.25 | 0.30 | 20% below/above nominal |

Efficiency refers to the aggregate conversion factor used by this simplified
fuel formula (`drivetrain_efficiency`), not a measured standalone drivetrain
specification. Speeds remain assumed values, not observed traffic or vehicle
speeds. The same 20 trips in
`data/processed/simulation_evaluation_pairs.csv` will be used in every scenario.
For each scenario, simulator labels and the trained model must use matching
assumptions; the model must be retrained when those assumptions change. Report
these as sensitivity tests, not predictions of real-world operating ranges.

Run the reproducible analysis from the repository root:

```powershell
.\.venv\Scripts\python.exe -m scripts.run_sensitivity_analysis
```

The script verifies the fixed evaluation CSV checksum, reads the clean
`fairview_gis_only.graphml`, and retrains the same seeded HGB surrogate for each
of nine one-factor-at-a-time scenarios. It uses identical synthetic training
and holdout feature splits across scenarios. It writes:

- `data/processed/sensitivity_analysis_summary.csv`: one row per scenario,
  including holdout and Fairview-edge prediction error, model/simulator route
  agreement, route changes relative to nominal, estimated savings, and
  simulator-cost regret on the model-selected route.
- `data/processed/sensitivity_analysis_trips.csv`: one row per trip and
  scenario, including exact route fingerprints and per-trip fuel/distance
  metrics.
- `data/processed/sensitivity_analysis_report.json`: seed, model, input
  checksum, scenario definitions, and output references.

Executed result on the checked-in graph and fixed 20 trips: the model selected
the same fuel-minimizing route as the direct simulator for all 20 trips in all
nine scenarios. In every scenario, two of 20 simulator fuel routes differed
from the shortest-distance route, and no simulator fuel-route fingerprint
changed relative to that factor's nominal scenario. Mean simulator-estimated
savings across all 20 trips ranged from 1.299% to 1.529% for the mass scenarios,
1.418% to 1.432% for the speed scenarios, and 1.364% to 1.504% for the
efficiency scenarios. The nominal mean was 1.431%. The model's mean regret
under direct simulator costs was zero in each tested scenario. These results
describe only this fixed sample, model, graph, and illustrative simulator; they
do not establish real-world fuel savings or validate the simulator's physical
assumptions.

### The two nominal trips that chose different routes

For the nominal 3,000 kg, 1.0x-speed, 0.25-efficiency scenario, these are the
only two of the 20 trips where the direct simulator's lowest-fuel route differs
from the shortest-distance route:

| Trip | Shortest route: distance / simulated fuel | Fuel route: distance / simulated fuel | Estimated uphill gain: shortest -> fuel route | Fuel saved |
| --- | --- | --- | ---: | ---: |
| `6596571591 -> 4067941648` | 6.700 km / 0.595 L | 6.955 km / 0.507 L | 81.1 m -> 48.4 m | 0.087 L (14.66%) |
| `169518388 -> 169713313` | 7.645 km / 1.122 L | 8.400 km / 0.965 L | 198.8 m -> 138.5 m | 0.157 L (13.95%) |

The first fuel route is about 3.8% longer, but its estimated uphill gain is
about 32.7 m less. Its length-weighted assumed speed is slightly higher
(39.4 versus 37.8 km/h), so the estimated saving is not explained by a lower
speed assumption. The second fuel route is about 9.9% longer and has about
60.3 m less estimated uphill gain; its length-weighted assumed speed is
effectively unchanged (39.7 km/h on both routes).

These are simulator-derived explanations, not measured elevation profiles or
vehicle fuel readings. Uphill gain is approximated by summing positive
edge-grade times edge length; endpoint-average grades and the simplified
steady-speed fuel formula limit how literally to interpret these values. The
trained model selected the same edge-exact fuel route as the direct simulator
for both trips in every tested sensitivity scenario.

Downhill excess energy is dissipated; no regeneration or fuel cutoff is modeled. Speeds are assumed by OSM road class, not measured or extracted speed limits: motorway 80, trunk 70, primary 60, secondary 50, tertiary 40, unclassified 35, residential 30, service 20, living street 15 km/h; links and unknown classes 30. Multiple classifications take the minimum. No traffic, acceleration, stopping, engine power limits, payload variation, weather, or full elevation profiles are represented. A constant assumed speed on a steep hill may be physically infeasible.

Road-load concepts are supported by the [FASTSim vehicle modeling documentation](https://natlabrockies.github.io/fastsim/modeling-vehicles/). This implementation is a separate simplified teaching model; FASTSim is not installed, executed, or used to supply labels or parameters.

## Training and observed results

Seed 365 generates 8,000 training and 2,000 separate held-out uniform speed/grade cases over the stated domain. A HistGradientBoostingRegressor learns log(L/km), with exponentiation producing positive rates. Training uses no real graph fuel labels and no VED data. The split assesses interpolation of the synthetic generator, not independent physical accuracy. The graph provides real geometry/length/grade inputs, with assumed speeds.

Executed results: held-out MAE 0.001051 L/km; RMSE 0.001658 L/km; constant-training-mean baseline RMSE 0.296120 L/km. Graph-edge agreement with the simulator: MAE 0.001224 L/km. Runtime versions: scikit-learn 1.9.1, NumPy 2.5.4, Joblib 1.6.0. Use compatible versions when loading the saved estimator; regenerate it when changing environments.

Twenty distinct-endpoint node pairs are sampled independently of fuel outcome with seed 366. All 20 succeed; 18 select identical routes and two differ. Arithmetic mean predicted savings across all pairs is 1.4090%. These are internal simulated comparisons, not measured savings, evidence of local vehicle accuracy, or an achieved 5-15% real-world target. No positive-savings filtering is applied. The CSV retains every pair. The model and simulator share assumptions, so their agreement cannot validate those assumptions. Team review and any required instructor approval of the simulation scope remain separate from creating these artifacts.

## CP3 follow-up

The dashboard now defaults to direct calculation from this same simulation;
the original saved ML predictions remain available. This avoids approximation
error and was faster for the small graph. See [CP3_EVALUATION.md](CP3_EVALUATION.md)
for the comparison with alternatives, 200 frozen route pairs, 27 sensitivity
scenarios, revised location selection, and the distinction between CP2 and CP3
counts and scoring methods. The generator and original artifacts are unchanged.
