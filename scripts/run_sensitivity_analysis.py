"""Compare direct-simulator and retrained-surrogate routes across assumptions."""

import argparse
import csv
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import sys

import networkx as nx
import numpy as np
import osmnx as ox
from sklearn.compose import TransformedTargetRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.simulate_fuel import PARAMETERS, SPEEDS, simulated_rate
from src.routing import compare_routes

SEED = 365
EXPECTED_PAIRS_SHA256 = "a9e7f931af1951e17ea575322f8e3499e3780161a5c201d3c7bb7d987aa9b95f"
FEATURES = ("speed_kph", "grade")
TRAIN_ROWS = 8000
HOLDOUT_ROWS = 2000
SPEED_DOMAIN = (15.0, 90.0)


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    factor: str
    level: str
    mass_kg: float = 3000.0
    speed_scale: float = 1.0
    drivetrain_efficiency: float = 0.25

    def parameters(self) -> dict[str, float]:
        return {
            **PARAMETERS,
            "mass_kg": self.mass_kg,
            "drivetrain_efficiency": self.drivetrain_efficiency,
        }


def scenarios() -> list[Scenario]:
    """Return one-factor-at-a-time low/nominal/high scenarios."""
    values = []
    for level, mass in (("low", 2400.0), ("nominal", 3000.0), ("high", 3600.0)):
        values.append(Scenario(f"mass_{level}", "mass", level, mass_kg=mass))
    for level, scale in (("low", 0.9), ("nominal", 1.0), ("high", 1.1)):
        values.append(Scenario(f"speed_{level}", "speed", level, speed_scale=scale))
    for level, efficiency in (("low", 0.20), ("nominal", 0.25), ("high", 0.30)):
        values.append(Scenario(
            f"efficiency_{level}", "efficiency", level,
            drivetrain_efficiency=efficiency,
        ))
    return values


def read_fixed_pairs(path: Path) -> tuple[list[tuple[int, int]], str]:
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != EXPECTED_PAIRS_SHA256:
        raise ValueError(
            "Evaluation-pair file changed; expected the fixed 20-trip input "
            f"with SHA-256 {EXPECTED_PAIRS_SHA256}, got {digest}."
        )
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not {"origin", "destination"}.issubset(reader.fieldnames or []):
            raise ValueError("Pair CSV needs origin and destination columns.")
        pairs = []
        for row in reader:
            try:
                pairs.append((int(row["origin"]), int(row["destination"])))
            except (TypeError, ValueError) as exc:
                raise ValueError("Pair endpoints must be integer graph node IDs.") from exc
    if len(pairs) != 20 or len(set(pairs)) != 20:
        raise ValueError("The fixed evaluation input must contain 20 unique trips.")
    if any(origin == destination for origin, destination in pairs):
        raise ValueError("Evaluation trips must have distinct origin and destination.")
    return pairs, digest


def _edge_features(
    graph: nx.MultiDiGraph, scenario: Scenario
) -> tuple[list[tuple], np.ndarray]:
    edges = sorted(graph.edges(keys=True, data=True), key=lambda edge: edge[:3])
    features = []
    for u, v, key, attributes in edges:
        try:
            length = float(attributes["length"])
            grade = float(attributes["grade"])
            base_speed = min(
                SPEEDS.get(str(kind), 30)
                for kind in (
                    attributes.get("highway")
                    if isinstance(attributes.get("highway"), list)
                    else [attributes.get("highway", "unknown")]
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Edge {(u, v, key)!r} has invalid simulation inputs.") from exc
        if not np.isfinite([length, grade, base_speed]).all() or length <= 0:
            raise ValueError(f"Edge {(u, v, key)!r} has invalid simulation inputs.")
        speed = float(np.clip(base_speed * scenario.speed_scale, *SPEED_DOMAIN))
        features.append((speed, grade))
    return edges, np.asarray(features, dtype=float)


def _fit_surrogate(
    training_features: np.ndarray,
    training_targets: np.ndarray,
) -> TransformedTargetRegressor:
    model = TransformedTargetRegressor(
        regressor=HistGradientBoostingRegressor(
            max_iter=250,
            max_leaf_nodes=31,
            learning_rate=0.08,
            random_state=SEED,
        ),
        func=np.log,
        inverse_func=np.exp,
    )
    model.fit(training_features, training_targets)
    return model


def _route_digest(edges: tuple) -> str:
    encoded = json.dumps(edges, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def evaluate_scenario(
    graph: nx.MultiDiGraph,
    pairs: list[tuple[int, int]],
    scenario: Scenario,
    training_features: np.ndarray,
    holdout_features: np.ndarray,
) -> tuple[dict, list[dict]]:
    parameters = scenario.parameters()
    train_targets = simulated_rate(training_features, parameters)
    holdout_targets = simulated_rate(holdout_features, parameters)
    model = _fit_surrogate(training_features, train_targets)
    holdout_predictions = np.asarray(model.predict(holdout_features), dtype=float)
    if not np.isfinite(holdout_predictions).all() or np.any(holdout_predictions <= 0):
        raise ValueError(f"{scenario.scenario_id}: model returned invalid fuel rates.")

    edges, edge_features = _edge_features(graph, scenario)
    simulator_rates = simulated_rate(edge_features, parameters)
    predicted_rates = np.asarray(model.predict(edge_features), dtype=float)
    if not np.isfinite(predicted_rates).all() or np.any(predicted_rates <= 0):
        raise ValueError(f"{scenario.scenario_id}: model returned invalid edge rates.")

    simulator_graph = graph.copy()
    model_graph = graph.copy()
    simulator_edge_costs = {}
    for edge, simulator_rate, predicted_rate in zip(edges, simulator_rates, predicted_rates):
        u, v, key, attributes = edge
        length_m = float(attributes["length"])
        simulator_liters = float(simulator_rate * length_m / 1000)
        predicted_liters = float(predicted_rate * length_m / 1000)
        simulator_graph[u][v][key]["fuel_liters"] = simulator_liters
        model_graph[u][v][key]["fuel_liters"] = predicted_liters
        simulator_edge_costs[(u, v, key)] = simulator_liters

    trip_rows = []
    for trip_index, (origin, destination) in enumerate(pairs, start=1):
        simulator_comparison = compare_routes(simulator_graph, origin, destination)
        model_comparison = compare_routes(model_graph, origin, destination)
        shortest = simulator_comparison.shortest
        simulator_optimal = simulator_comparison.lowest_fuel
        model_selected = model_comparison.lowest_fuel
        simulator_cost_on_model_route = sum(
            simulator_edge_costs[edge] for edge in model_selected.edges
        )
        regret_liters = simulator_cost_on_model_route - simulator_optimal.fuel_liters
        regret_percent = (
            regret_liters / simulator_optimal.fuel_liters * 100
            if simulator_optimal.fuel_liters > 0 else None
        )
        trip_rows.append({
            "scenario_id": scenario.scenario_id,
            "factor": scenario.factor,
            "level": scenario.level,
            "trip_index": trip_index,
            "origin": origin,
            "destination": destination,
            "route_agreement": model_selected.edges == simulator_optimal.edges,
            "simulator_fuel_route_differs_from_shortest":
                simulator_optimal.edges != shortest.edges,
            "simulator_fuel_route_sha256": _route_digest(simulator_optimal.edges),
            "model_fuel_route_sha256": _route_digest(model_selected.edges),
            "shortest_distance_km": shortest.distance_m / 1000,
            "simulator_fuel_route_distance_km": simulator_optimal.distance_m / 1000,
            "model_fuel_route_distance_km": model_selected.distance_m / 1000,
            "simulator_shortest_route_fuel_liters": shortest.fuel_liters,
            "simulator_optimal_fuel_liters": simulator_optimal.fuel_liters,
            "model_predicted_fuel_on_selected_route_liters": model_selected.fuel_liters,
            "simulator_fuel_on_model_selected_route_liters": simulator_cost_on_model_route,
            "simulator_savings_percent": simulator_comparison.fuel_saved_percent,
            "model_route_savings_vs_shortest_simulator_percent": (
                (shortest.fuel_liters - simulator_cost_on_model_route)
                / shortest.fuel_liters * 100
                if shortest.fuel_liters > 0 else None
            ),
            "model_route_regret_liters": regret_liters,
            "model_route_regret_percent": regret_percent,
        })

    summary = {
        "scenario_id": scenario.scenario_id,
        "factor": scenario.factor,
        "level": scenario.level,
        "mass_kg": scenario.mass_kg,
        "speed_scale": scenario.speed_scale,
        "drivetrain_efficiency": scenario.drivetrain_efficiency,
        "trip_count": len(trip_rows),
        "route_agreement_count": sum(row["route_agreement"] for row in trip_rows),
        "route_agreement_percent": (
            sum(row["route_agreement"] for row in trip_rows) / len(trip_rows) * 100
        ),
        "simulator_fuel_route_differs_from_shortest_count": sum(
            row["simulator_fuel_route_differs_from_shortest"] for row in trip_rows
        ),
        "mean_simulator_savings_percent": float(np.mean([
            row["simulator_savings_percent"] or 0 for row in trip_rows
        ])),
        "mean_model_route_savings_vs_shortest_simulator_percent": float(np.mean([
            row["model_route_savings_vs_shortest_simulator_percent"] or 0
            for row in trip_rows
        ])),
        "mean_model_route_regret_liters": float(np.mean([
            row["model_route_regret_liters"] for row in trip_rows
        ])),
        "mean_model_route_regret_percent": float(np.mean([
            row["model_route_regret_percent"] or 0 for row in trip_rows
        ])),
        "holdout_mae_liters_per_km": float(mean_absolute_error(
            holdout_targets, holdout_predictions
        )),
        "holdout_rmse_liters_per_km": float(np.sqrt(mean_squared_error(
            holdout_targets, holdout_predictions
        ))),
        "graph_edge_mae_liters_per_km": float(mean_absolute_error(
            simulator_rates, predicted_rates
        )),
        "graph_edge_rmse_liters_per_km": float(np.sqrt(mean_squared_error(
            simulator_rates, predicted_rates
        ))),
    }
    return summary, trip_rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"Refusing to write an empty results file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run_analysis(
    graph: nx.MultiDiGraph,
    pairs: list[tuple[int, int]],
    train_rows: int = TRAIN_ROWS,
    holdout_rows: int = HOLDOUT_ROWS,
) -> tuple[list[dict], list[dict]]:
    rng = np.random.default_rng(SEED)
    training_features = np.column_stack((
        rng.uniform(*SPEED_DOMAIN, train_rows),
        rng.uniform(-0.25, 0.25, train_rows),
    ))
    holdout_features = np.column_stack((
        rng.uniform(*SPEED_DOMAIN, holdout_rows),
        rng.uniform(-0.25, 0.25, holdout_rows),
    ))
    summaries = []
    trips = []
    for scenario in scenarios():
        summary, trip_rows = evaluate_scenario(
            graph, pairs, scenario, training_features, holdout_features
        )
        summaries.append(summary)
        trips.extend(trip_rows)
    nominal_routes = {
        (row["factor"], row["trip_index"]): row["simulator_fuel_route_sha256"]
        for row in trips if row["level"] == "nominal"
    }
    for summary in summaries:
        scenario_trips = [
            row for row in trips if row["scenario_id"] == summary["scenario_id"]
        ]
        summary["simulator_fuel_route_changed_vs_nominal_count"] = sum(
            row["simulator_fuel_route_sha256"]
            != nominal_routes[(row["factor"], row["trip_index"])]
            for row in scenario_trips
        )
    return summaries, trips


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.root.resolve()
    processed = root / "data" / "processed"
    graph_path = processed / "fairview_gis_only.graphml"
    pairs_path = processed / "simulation_evaluation_pairs.csv"
    if not graph_path.is_file():
        parser.exit(1, f"Missing clean GIS graph: {graph_path}\n")
    try:
        pairs, pairs_hash = read_fixed_pairs(pairs_path)
        graph = ox.load_graphml(graph_path)
        if not isinstance(graph, nx.MultiDiGraph):
            raise ValueError("Fairview GIS graph must be a directed MultiDiGraph.")
        missing_nodes = sorted({
            node for pair in pairs for node in pair if node not in graph
        })
        if missing_nodes:
            raise ValueError(f"Evaluation endpoints are missing from the graph: {missing_nodes}")
        summaries, trips = run_analysis(graph, pairs)
    except (OSError, ValueError, TypeError, KeyError, nx.NetworkXException) as exc:
        parser.exit(1, f"Sensitivity analysis failed: {exc}\n")

    summary_path = processed / "sensitivity_analysis_summary.csv"
    trips_path = processed / "sensitivity_analysis_trips.csv"
    report_path = processed / "sensitivity_analysis_report.json"
    _write_csv(summary_path, summaries)
    _write_csv(trips_path, trips)
    report = {
        "seed": SEED,
        "training_rows_per_scenario": TRAIN_ROWS,
        "holdout_rows_per_scenario": HOLDOUT_ROWS,
        "model_fits": len(summaries),
        "model": "TransformedTargetRegressor(HistGradientBoostingRegressor), log target",
        "training_input_seed_and_split_reused_for_all_scenarios": True,
        "pair_file": str(pairs_path.relative_to(root)).replace("\\", "/"),
        "pair_file_sha256": pairs_hash,
        "graph_file": str(graph_path.relative_to(root)).replace("\\", "/"),
        "trip_count": len(pairs),
        "scenario_count": len(summaries),
        "scenarios": [asdict(scenario) for scenario in scenarios()],
        "summary_csv": str(summary_path.relative_to(root)).replace("\\", "/"),
        "trip_csv": str(trips_path.relative_to(root)).replace("\\", "/"),
        "interpretation": (
            "All values are outcomes of the stated simulator and exploratory "
            "assumptions, not measured vehicle fuel use or real-world savings."
        ),
    }
    report_path.write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(f"Saved {len(summaries)} scenario summaries and {len(trips)} trip rows.")
    print(f"Summary: {summary_path}")
    print(f"Per-trip results: {trips_path}")
    for row in summaries:
        print(
            f"{row['scenario_id']}: route agreement "
            f"{row['route_agreement_count']}/{row['trip_count']}, "
            f"mean simulator savings {row['mean_simulator_savings_percent']:.3f}%, "
            f"mean model-route regret {row['mean_model_route_regret_percent']:.4f}%"
        )


if __name__ == "__main__":
    main()
