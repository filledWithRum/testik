import copy
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from app import as_geojson, load_network
from route_search import dated_connections, find_paths


class NetworkTests(unittest.TestCase):
    def test_geojson_uses_longitude_then_latitude_and_preserves_uncertainty(self):
        network = load_network()
        result = as_geojson(network)
        self.assertEqual(len(result["features"]), len(network["points"]) + len(network["routes"]))
        first = result["features"][0]
        self.assertEqual(first["geometry"]["coordinates"],
                         [network["points"][0]["lon"], network["points"][0]["lat"]])
        connections = [f for f in result["features"] if f["geometry"]["type"] == "LineString"]
        for connection in connections:
            self.assertFalse(connection["properties"]["ready_for_optimization"])
            self.assertIsNone(connection["properties"]["total_cost_rub"])
            self.assertEqual(connection["properties"]["geometry_kind"], "schematic_connection")
            self.assertIn("geometry_notice", connection["properties"])

    def assert_invalid(self, mutate):
        network = copy.deepcopy(load_network())
        mutate(network)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "network.json"
            path.write_text(json.dumps(network), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_network(path)

    def test_unknown_endpoint_is_rejected(self):
        self.assert_invalid(lambda n: n["routes"][0].update(destination="missing"))

    def test_unsourced_connection_is_rejected(self):
        self.assert_invalid(lambda n: n["routes"][0].update(source_ids=[]))

    def test_invalid_coordinate_is_rejected(self):
        self.assert_invalid(lambda n: n["points"][0].update(lat=100))

    def test_reference_network_cannot_claim_optimization_readiness(self):
        self.assert_invalid(lambda n: n["routes"][0].update(ready_for_optimization=True))

    def test_find_paths_uses_selected_modes_and_does_not_invent_reverse_services(self):
        network = load_network()
        day = date(2026, 12, 5)
        modes = {"rail", "road", "air"}
        result = find_paths(network, "berkakit", "ust_kuyga", modes, day, limit=12)
        self.assertEqual([[leg["mode"] for leg in path["legs"]] for path in result["paths"]],
                         [["rail", "rail", "road", "air"]])
        self.assertEqual(find_paths(network, "ust_kuyga", "berkakit", modes, day, limit=12)["paths"], [])
        self.assertEqual(find_paths(network, "berkakit", "ust_kuyga", {"rail", "air"}, day, limit=12)["paths"], [])

    def test_candidates_and_unpublished_sources_are_excluded(self):
        network = load_network()
        day = date(2026, 9, 23)
        self.assertEqual(find_paths(network, "yakutsk", "ust_kuyga", {"air"}, day, limit=12)["paths"], [])
        result = find_paths(network, "tiksi", "nizhneyansk", {"water"}, date(2026, 12, 5), limit=12)
        self.assertEqual(result["paths"], [])

    def test_dated_closure_excludes_a_leg_only_during_its_validity(self):
        network = load_network()
        day = date(2026, 12, 5)
        route = next(row for row in network["routes"] if row["id"] == "yana-river")
        route["notices"].append({
            "known_on": "2026-12-03", "starts_on": "2026-12-04", "ends_on": "2026-12-06",
            "source_id": "navigation", "status": "closed", "text": "Test closure.",
        })
        closed = find_paths(network, route["origin"], route["destination"], {"water"}, day, limit=12)
        self.assertEqual(closed["paths"], [])
        later = dated_connections(network, date(2026, 12, 7))
        leg = next(row for row in later if row["id"] == route["id"])
        self.assertEqual(leg["availability"], "unknown")
        self.assertEqual(leg["latest_notice"]["text"], "Test closure.")

    def test_pass_through_point_is_drawn_but_does_not_create_an_interchange(self):
        network = load_network()
        day = date(2026, 12, 5)
        result = find_paths(network, "dzhebariki_khaya", "batagay", {"winter", "water"}, day, limit=1)
        self.assertEqual(result["paths"][0]["legs"][0]["via_point_ids"], ["topolinoye"])
        self.assertTrue(result["truncated"])
        self.assertEqual(find_paths(network, "topolinoye", "batagay", {"winter"}, day, limit=12)["paths"], [])


if __name__ == "__main__":
    unittest.main()
