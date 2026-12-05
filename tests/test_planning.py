import unittest
from datetime import date
from hashlib import sha256

from pydantic import ValidationError

from planning.files import FORECAST_DATA, MODEL_PATH, read_json
from planning.navigation import build_forecast, load_limit
from planning.optimizer import optimize
from planning.retrospective import CASE_FILE, demo_inputs, run_demo, water_rows
from planning.schemas import PlanningInput, PublishedWindow, Restriction


class PlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = read_json(MODEL_PATH)
        cls.plan = demo_inputs(read_json(CASE_FILE), water_rows())

    def test_artifact_matches_public_training_snapshots(self):
        for filename, hash_value in self.model["data_sha256"].items():
            self.assertEqual(sha256((FORECAST_DATA / filename).read_bytes()).hexdigest(), hash_value)
        self.assertEqual(len(self.model["water"]["models"]["stage_cm"]), 10)
        self.assertEqual(self.model["ice"]["models"]["spring_drift"]["n_train"], 30)

    def test_rejects_observations_and_restrictions_unknown_on_decision_date(self):
        payload = self.plan.model_dump(mode="json")
        payload["observations"].append({"date": "2026-09-21", "stage_cm": 463})
        with self.assertRaises(ValidationError):
            PlanningInput.model_validate(payload)
        payload["observations"].pop()
        payload["restrictions"] = [{
            "reach": "kuyga_severny_cm", "known_on": "2026-09-25",
            "starts_on": "2026-09-25", "ends_on": "2026-09-30", "closed": True,
            "basis": "Поздняя информация",
        }]
        with self.assertRaises(ValidationError):
            PlanningInput.model_validate(payload)

    def test_missing_depth_does_not_get_replaced_by_the_gauge_level(self):
        observations = [row.model_copy(update={"kuyga_severny_cm": None}) for row in self.plan.observations]
        plan = self.plan.model_copy(update={"observations": observations})
        forecast = build_forecast(self.model, plan)
        self.assertIn("stage_cm", forecast["water"]["2026-09-22"])
        self.assertNotIn("kuyga_severny_cm", forecast["water"]["2026-09-22"])
        capacity, _ = load_limit(plan.trips[1], forecast, plan, "base")
        self.assertEqual(capacity, 0)

    def test_official_closure_overrides_predicted_depth(self):
        forecast = build_forecast(self.model, self.plan)
        trip = self.plan.trips[1]
        self.assertGreater(load_limit(trip, forecast, self.plan, "base")[0], 0)
        limit = Restriction(
            reach="kuyga_severny_cm", known_on=self.plan.as_of,
            starts_on=date(2026, 9, 22), ends_on=date(2026, 9, 22),
            closed=True, basis="Проверка приоритета запрета",
        )
        restricted_plan = self.plan.model_copy(update={"restrictions": [limit]})
        self.assertEqual(load_limit(trip, forecast, restricted_plan, "base")[0], 0)

    def test_published_navigation_window_can_cover_missing_ice_forecast(self):
        trip = self.plan.trips[1]
        plan = self.plan.model_copy(update={"ice_inputs": []})
        forecast = build_forecast(self.model, plan)
        self.assertEqual(load_limit(trip, forecast, plan, "base")[0], 0)
        windows = [PublishedWindow(
            reach=passage.reach, known_on=plan.as_of, opens_on=plan.as_of,
            closes_on=date(2026, 9, 24), basis="Учебный календарь навигации",
        ) for passage in trip.passages]
        plan = plan.model_copy(update={"published_windows": windows})
        self.assertGreater(load_limit(trip, forecast, plan, "base")[0], 0)

    def test_shared_capacity_goes_to_critical_cargo_first(self):
        trip = self.plan.trips[1]
        plan = self.plan.model_copy(update={"trips": [trip], "shipments": self.plan.shipments[:2]})
        # A category 2 shipment cannot consume the scarce slot before category 1.
        deadlines = {row.id: row.due_on for row in plan.shipments}
        self.assertEqual(optimize(plan, {trip.id: 5000}, deadlines), {("food", trip.id): 5000})

    def test_overlapping_vehicle_cannot_be_dispatched_twice(self):
        first = self.plan.trips[1]
        second = first.model_copy(update={"id": "second-departure"})
        plan = self.plan.model_copy(update={"trips": [first, second], "shipments": self.plan.shipments[:2]})
        result = optimize(plan, {first.id: 6000, second.id: 6000}, {row.id: row.due_on for row in plan.shipments})
        self.assertEqual(sum(result.values()), 6000)
        self.assertEqual(len({trip for _, trip in result}), 1)

    def test_shared_handling_capacity_applies_across_trips(self):
        first, second = self.plan.trips[1:3]
        handling = [row.model_copy(update={"capacity_kg": 10000}) if row.id == "ust-23" else row
                    for row in self.plan.handling]
        plan = self.plan.model_copy(update={
            "trips": [first, second], "shipments": self.plan.shipments[:2], "handling": handling,
        })
        result = optimize(plan, {first.id: 6000, second.id: 6000}, {row.id: row.due_on for row in plan.shipments})
        self.assertEqual(sum(result.values()), 10000)

    def test_replay_preserves_committed_fact_and_checks_later_depth_separately(self):
        baseline = run_demo(self.model, "base")
        cautious = run_demo(self.model, "cautious")
        self.assertEqual(baseline["retrospective"]["reference"]["air_kg"], 11000)
        self.assertEqual(baseline["proposed"]["on_time_kg"], 45000)
        self.assertEqual(cautious["proposed"]["to_deliver_kg"], 45000)
        self.assertLess(cautious["proposed"]["on_time_kg"], baseline["proposed"]["on_time_kg"])
        for report in (baseline, cautious):
            self.assertEqual(report["shipments"][1]["delivered_kg"], 2000)
            self.assertEqual(report["shipments"][1]["fixed_arrivals"][0]["mass_kg"], 1000)
            self.assertTrue(report["retrospective"]["proposed_crossings"])
            self.assertTrue(all(row["depth_check"] for row in report["retrospective"]["proposed_crossings"]))
            self.assertEqual(len(report["retrospective"]["forecast_check"]["observations"]), 10)

    def test_demo_compares_both_policies_with_the_same_adjusted_resources(self):
        baseline = run_demo(self.model, "base")
        restricted = run_demo(self.model, "base", allow_air=False, lightering_kg=0, compare=True)
        self.assertEqual(restricted["comparison"]["base"], restricted["proposed"])
        for policy in ("base", "cautious"):
            self.assertEqual(restricted["comparison"][policy]["air_kg"], 0)
        self.assertNotIn("lightering", {trip["id"] for trip in restricted["trips"]})
        self.assertEqual(restricted["forecast"], baseline["forecast"])
        self.assertEqual(restricted["retrospective"]["reference"], baseline["retrospective"]["reference"])
        self.assertLess(restricted["proposed"]["on_time_kg"], baseline["proposed"]["on_time_kg"])

    def test_replay_scores_compare_the_same_days_and_keep_the_sign_of_bias(self):
        result = run_demo(self.model, "base")
        replay = result["retrospective"]["forecast_check"]
        key = "kuyga_severny_cm"
        last = result["forecast"]["observed_today"][key]
        rows = replay["observations"]
        errors = [result["forecast"]["water"][row["date"].isoformat()][key]["value_cm"] - row[key] for row in rows]
        metrics = replay["mae_cm"][key]
        self.assertEqual(metrics["n"], len(rows))
        self.assertEqual(metrics["last_measurement_mae"], round(sum(abs(last - row[key]) for row in rows) / len(rows), 1))
        self.assertEqual(metrics["bias"], round(sum(errors) / len(errors), 1))
        self.assertGreater(metrics["bias"], 0)


if __name__ == "__main__":
    unittest.main()
