"""Reproduce the 20 September 2026 decision, then compare against later observations."""

import argparse
from datetime import date
from pathlib import Path
from statistics import mean

from fastapi.encoders import jsonable_encoder

from planning.files import FORECAST_DATA, MODEL_PATH, SCENARIO_DATA, read_csv, read_json, write_json
from planning.forecast import ICE_FEATURES, LOOKBACK, WATER_SERIES, DAY
from planning.schemas import PlanningInput, Policy, ReferenceArrival
from planning.service import Delivery, fixed_deliveries, plan_delivery, summarize


CASE_FILE = SCENARIO_DATA / "yana_2026.json"


def water_rows() -> list[dict]:
    return [{
        "date": date.fromisoformat(row["date"]),
        **{series: int(row[series]) if row[series] else None for series in WATER_SERIES},
        "source_url": row["source_url"],
    } for row in read_csv(FORECAST_DATA / "water_2026.csv")]


def demo_inputs(case: dict, observations: list[dict]) -> PlanningInput:
    snapshot = case["snapshot"]
    as_of = date.fromisoformat(snapshot["as_of"])
    return PlanningInput.model_validate({
        **snapshot,
        "observations": [
            {"date": row["date"], **{series: row[series] for series in WATER_SERIES}}
            for row in observations if as_of - (LOOKBACK - 1) * DAY <= row["date"] <= as_of
        ],
        "ice_inputs": [
            {"issued_on": row["issue_on"], **{key: float(row[key]) for key in ICE_FEATURES}}
            for row in read_csv(FORECAST_DATA / "ice_yubileynaya.csv")
            if date.fromisoformat(row["issue_on"]).year == as_of.year and row["issue_on"] <= snapshot["as_of"]
        ],
    })


def reference_deliveries(plan: PlanningInput, rows: list[dict]) -> list[Delivery]:
    available = {row.id: row.editable_kg for row in plan.shipments}
    deliveries = fixed_deliveries(plan)
    for row in rows:
        receipt = ReferenceArrival.model_validate(row)
        if (receipt.shipment_id not in available or receipt.mass_kg > available[receipt.shipment_id]
                or not plan.as_of <= receipt.arrives_on <= plan.horizon_end):
            raise ValueError(f"Invalid reference delivery: {receipt}")
        available[receipt.shipment_id] -= receipt.mass_kg
        deliveries.append(Delivery(receipt.shipment_id, receipt.mass_kg, receipt.arrives_on,
                                   receipt.cost_rub, receipt.mode))
    return deliveries


def score_replay(forecast: dict, observations: list[dict]) -> dict:
    rows = []
    errors = {series: [] for series in WATER_SERIES}
    for observed in observations:
        predictions = forecast["water"].get(observed["date"].isoformat())
        if predictions is None:
            continue
        rows.append(observed)
        for series in WATER_SERIES:
            if observed[series] is not None and series in predictions:
                errors[series].append(abs(observed[series] - predictions[series]["value_cm"]))
    return {
        "observations": rows,
        "mae_cm": {series: {"n": len(values), "mae": round(mean(values), 1) if values else None}
                   for series, values in errors.items()},
    }


def check_water_recommendations(result: dict, plan: PlanningInput, observations: list[dict]) -> list[dict]:
    trips = {row.id: row for row in plan.trips}
    observed = {row["date"]: row for row in observations}
    checks = []
    for booked in result["trips"]:
        trip = trips[booked["id"]]
        for passage in trip.passages:
            measured = observed.get(passage.on, {}).get(passage.reach)
            load = booked["mass_kg"] / trip.capacity_kg
            needed = passage.empty_draft_cm + load * (passage.full_draft_cm - passage.empty_draft_cm)
            needed += passage.clearance_cm
            checks.append({
                "trip_id": trip.id, "on": passage.on, "reach": passage.reach,
                "needed_cm": round(needed, 2), "observed_cm": measured,
                "depth_check": None if measured is None else measured >= needed,
            })
    return checks


def check_windows(result: dict, observed: list[dict]) -> dict:
    windows = result["windows"]
    needed = windows["draft_cm"] + windows["clearance_cm"]
    checks = {}
    for reach, spans in windows["reaches"].items():
        counts = {"checked_days": 0, "false_open_days": 0, "missed_depth_days": 0}
        for row in observed:
            depth = row[reach]
            if depth is None:
                continue
            counts["checked_days"] += 1
            adequate = depth >= needed
            predicted_open = any(span["from"] <= row["date"] <= span["to"] for span in spans)
            counts["false_open_days"] += int(predicted_open and not adequate)
            counts["missed_depth_days"] += int(not predicted_open and adequate)
        checks[reach] = counts
    return checks


def run_demo(model: dict, policy: Policy) -> dict:
    case = read_json(CASE_FILE)
    observations = water_rows()
    plan = demo_inputs(case, observations)
    result = plan_delivery(model, plan, policy)
    forecast_check = score_replay(result["forecast"], observations)
    result["retrospective"] = {
        "reference": summarize(plan, reference_deliveries(plan, case["reference"])),
        "evidence": case["evidence"],
        "forecast_check": forecast_check,
        "window_check": check_windows(result, forecast_check["observations"]),
        "proposed_crossings": check_water_recommendations(result, plan, observations),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Save complete reports as JSON")
    args = parser.parse_args()
    model = read_json(MODEL_PATH)
    reports = {policy: run_demo(model, policy) for policy in ("base", "cautious")}
    if args.output:
        write_json(args.output, jsonable_encoder(reports))
    for policy, report in reports.items():
        proposal = report["proposed"]
        print(f'{policy}: {proposal["on_time_kg"]} kg on time, {proposal["air_kg"]} kg by air, '
              f'{proposal["cost_rub"]} RUB, {proposal["stocks"][0]["days_short"]} shortage days')


if __name__ == "__main__":
    main()
