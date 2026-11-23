"""Generate explicitly illustrative simulated fuel costs for Fairview edges."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

import networkx as nx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.fuel_simulation import (  # noqa: E402
    AIR_DENSITY_KG_PER_M3,
    DIESEL_LHV_J_PER_L,
    GRAVITY_M_PER_S2,
    SIMULATION_ID,
    VehicleProfile,
    simulate_edge_fuel,
)
from src.speeds import summarize_edge_speeds  # noqa: E402
from src.study_area import DEFAULT_GRAPH_PATH  # noqa: E402


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile",
        type=Path,
        default=ROOT / "data/simulation/fairview_van_profile.example.json",
        help="JSON file of explicit vehicle parameters (default: illustrative example).",
    )
    parser.add_argument(
        "--graph",
        type=Path,
        default=ROOT / DEFAULT_GRAPH_PATH,
        help="Prepared Fairview GraphML with speed_kph, length, and grade.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "data/processed",
        help="Directory for generated ignored artifacts.",
    )
    parser.add_argument(
        "--allow-provisional",
        action="store_true",
        help="Required to generate output from a profile not yet approved.",
    )
    args = parser.parse_args()

    if not args.profile.is_file():
        parser.error(f"Vehicle profile not found: {args.profile}")
    if not args.graph.is_file():
        parser.error(f"Prepared graph not found: {args.graph}")

    try:
        profile_data = json.loads(args.profile.read_text(encoding="utf-8"))
        profile = VehicleProfile.from_mapping(profile_data)
        if not isinstance(profile_data.get("sources"), dict):
            raise ValueError("Vehicle profile sources must be an object.")
        if not profile_data["sources"].get("diesel_lower_heating_value"):
            raise ValueError("Vehicle profile must cite the diesel lower heating value.")
        if profile.approval_status != "approved" and not args.allow_provisional:
            parser.error(
                "Vehicle profile is not approved. Review the assumptions and "
                "pass --allow-provisional only for an explicitly labeled prototype."
            )
        graph = nx.read_graphml(args.graph, force_multigraph=True)
        speed_summary = summarize_edge_speeds(graph)
        simulated_graph = simulate_edge_fuel(graph, profile)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        parser.error(str(exc))

    args.output_dir.mkdir(parents=True, exist_ok=True)
    graph_output = args.output_dir / "fairview_simulated.graphml"
    csv_output = args.output_dir / "fairview_simulated_edge_fuel.csv"
    metadata_output = args.output_dir / "fairview_simulation_metadata.json"
    outputs = (graph_output, csv_output, metadata_output)
    existing = [path for path in outputs if path.exists()]
    if existing:
        parser.error(
            "Refusing to overwrite existing output(s): "
            + ", ".join(str(path) for path in existing)
        )

    temporary_graph = args.output_dir / "fairview_simulated.tmp.graphml"
    try:
        nx.write_graphml(simulated_graph, temporary_graph)
        verified = nx.read_graphml(temporary_graph, force_multigraph=True)
        if (verified.number_of_nodes(), verified.number_of_edges()) != (
            simulated_graph.number_of_nodes(),
            simulated_graph.number_of_edges(),
        ):
            raise ValueError("Generated GraphML changed graph topology.")
        for u, v, key, data in verified.edges(keys=True, data=True):
            cost = float(data["fuel_liters"])
            if not (cost >= 0 and math.isfinite(cost)):
                raise ValueError(f"Invalid simulated fuel cost on {(u, v, key)}.")
        temporary_graph.replace(graph_output)
    finally:
        temporary_graph.unlink(missing_ok=True)

    profile_bytes = args.profile.read_bytes()
    graph_edges = list(simulated_graph.edges(keys=True, data=True))
    with csv_output.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=(
                "u",
                "v",
                "key",
                "length_m",
                "speed_kph",
                "speed_source",
                "grade_rise_run",
                "simulated_fuel_liters",
                "simulated_fuel_l_per_km",
            ),
        )
        writer.writeheader()
        for u, v, key, data in graph_edges:
            writer.writerow(
                {
                    "u": u,
                    "v": v,
                    "key": key,
                    "length_m": data["length"],
                    "speed_kph": data["speed_kph"],
                    "speed_source": data["speed_source"],
                    "grade_rise_run": data["grade"],
                    "simulated_fuel_liters": data["fuel_liters"],
                    "simulated_fuel_l_per_km": data["simulated_fuel_l_per_km"],
                }
            )

    metadata = {
        "status": "illustrative_simulation_not_measured_fuel",
        "simulation_id": SIMULATION_ID,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_graph": str(args.graph.relative_to(ROOT))
        if args.graph.is_relative_to(ROOT)
        else str(args.graph),
        "source_graph_sha256": digest(args.graph),
        "simulated_graph_sha256": digest(graph_output),
        "vehicle_profile": profile_data,
        "vehicle_profile_sha256": hashlib.sha256(profile_bytes).hexdigest(),
        "speed_assignment": speed_summary,
        "constants": {
            "gravity_m_per_s2": GRAVITY_M_PER_S2,
            "air_density_kg_per_m3": AIR_DENSITY_KG_PER_M3,
            "diesel_lower_heating_value_j_per_l": DIESEL_LHV_J_PER_L,
            "diesel_lhv_source": profile_data["sources"]["diesel_lower_heating_value"],
        },
        "method": {
            "wheel_force": "Crr*m*g*cos(atan(grade)) + m*g*sin(atan(grade)) + 0.5*rho*CdA*v^2",
            "wheel_energy": "max(0, wheel_force * edge_length_m)",
            "fuel_liters": "wheel_energy / (engine_efficiency * drivetrain_efficiency * diesel_LHV_J_per_L)",
            "speed_interpretation": "Constant edge speed from OSM posted limits or provisional road-class assumptions; not observed speed.",
        },
        "limitations": [
            "Illustrative, unapproved generic vehicle parameters.",
            "No acceleration, idling, stops, traffic, payload changes, accessories, or engine efficiency map.",
            "Downhill negative wheel work is clipped to zero; no fuel cut or energy recovery model.",
            "Endpoint-average graph grade is not a full road elevation profile.",
            "Simulation output is not measured fuel use, a trained ML prediction, or evidence of real-world savings.",
        ],
        "outputs": {
            "graphml": graph_output.name,
            "edge_csv": csv_output.name,
            "source_edge_count": len(graph_edges),
        },
    }
    with metadata_output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(metadata, stream, indent=2)
        stream.write("\n")

    total_liters = sum(float(data["fuel_liters"]) for *_, data in graph_edges)
    print(f"Generated {len(graph_edges)} simulated edge costs; sum={total_liters:.6f} L.")
    print("Outputs are illustrative simulation only, not measured fuel or trained predictions.")
    print(f"Graph: {graph_output}")
    print(f"CSV: {csv_output}")
    print(f"Metadata: {metadata_output}")
if __name__ == "__main__":
    main()
