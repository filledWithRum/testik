"""Fit the public-data forecasts and write the model and holdout metrics."""

import argparse
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path

import numpy as np

from planning.files import FORECAST_DATA, MODEL_PATH, read_csv, write_json
from planning.forecast import (
    DAY, HORIZONS, ICE_EVENTS, ICE_FEATURES, WATER_SERIES, interval, linear_predict,
    water_features,
)


@dataclass(frozen=True)
class Example:
    issued_on: date
    target_on: date
    features: list[float]
    expected: float
    reference: float = 0.0


def errors(estimated, expected) -> dict:
    residuals = np.asarray(expected) - np.asarray(estimated)
    return {
        "n": int(len(residuals)),
        "mae": round(float(np.abs(residuals).mean()), 3),
        "rmse": round(float(np.sqrt(np.square(residuals).mean())), 3),
        "mean_error_prediction_minus_actual": round(float(-residuals.mean()), 3),
    }


def ridge(examples: list[Example], *, fit_intercept: bool) -> dict:
    features = np.asarray([row.features for row in examples])
    target = np.asarray([row.expected - row.reference for row in examples])
    center = features.mean(axis=0) if fit_intercept else np.zeros(features.shape[1])
    target_center = target.mean() if fit_intercept else 0.0
    scale = np.where(features.std(axis=0) > 0, features.std(axis=0), 1)
    normalized = (features - center) / scale
    # Standardized ridge with a fixed penalty; do not tune on the test period.
    coefficients = np.linalg.solve(
        normalized.T @ normalized + 3 * np.eye(features.shape[1]),
        normalized.T @ (target - target_center),
    ) / scale
    return {"intercept": float(target_center - center @ coefficients), "weights": coefficients.tolist()}


def fit(train: list[Example], calibration: list[Example], test: list[Example], baseline: str) -> dict:
    if min(len(train), len(calibration), len(test)) < 5:
        raise ValueError(f"Too few observations: {len(train)}, {len(calibration)}, {len(test)}")
    baseline_offset = float(np.median([row.expected - row.reference for row in train]))
    candidates = {
        "ridge": ridge(train, fit_intercept=(baseline != "persistence")),
        baseline: {
            "intercept": 0.0 if baseline == "persistence" else baseline_offset,
            "weights": [0.0] * len(train[0].features),
        },
    }
    actual_cal = np.array([row.expected for row in calibration])
    actual_test = [row.expected for row in test]
    metrics = {}
    for name, coefficients in candidates.items():
        cal = [row.reference + linear_predict(coefficients, row.features) for row in calibration]
        estimated = [row.reference + linear_predict(coefficients, row.features) for row in test]
        metrics[name] = {
            "calibration": errors(cal, actual_cal),
            "test": errors(estimated, actual_test),
            "residual_interval": np.quantile(actual_cal - cal, [0.1, 0.9]).tolist(),
        }
    selected = min((baseline, "ridge"), key=lambda name: metrics[name]["calibration"]["mae"])
    result = {
        "selected": selected,
        "coefficients": candidates[selected],
        "residual_interval": metrics[selected]["residual_interval"],
        "n_train": len(train),
        "metrics": metrics,
    }
    bands = [interval(result, row.features, row.reference) for row in test]
    result["test_interval_coverage"] = round(
        sum(low <= row.expected <= high for row, (low, _, high) in zip(test, bands, strict=True))
        / len(test), 3
    )
    return result


def water_model(rows: list[dict]) -> dict:
    # Fit, calibrate and score on consecutive blocks without crossing target boundaries.
    train_end = date(2026, 8, 2)
    calibration_end = date(2026, 8, 23)
    test_end = date(2026, 9, 19)
    models = {}
    for series in WATER_SERIES:
        history = {date.fromisoformat(row["date"]): float(row[series]) for row in rows if row[series]}
        models[series] = {}
        for horizon in HORIZONS:
            examples = []
            for issue, latest in sorted(history.items()):
                target = issue + horizon * DAY
                features = water_features(history, issue)
                if features is not None and target in history:
                    examples.append(Example(issue, target, features, history[target], latest))
            train = [row for row in examples if row.target_on <= train_end]
            calibration = [
                row for row in examples if train_end < row.issued_on and row.target_on <= calibration_end
            ]
            test = [
                row for row in examples if calibration_end < row.issued_on and row.target_on <= test_end
            ]
            models[series][str(horizon)] = fit(train, calibration, test, "persistence")
    return {
        "station": "Усть-Куйга",
        "source": "ФБУ «Администрация Ленского бассейна», северные радиобюллетени РЕЧ-22",
        "splits": {
            "train_target_through": train_end.isoformat(),
            "calibration_issue_after": train_end.isoformat(),
            "calibration_target_through": calibration_end.isoformat(),
            "test_issue_after": calibration_end.isoformat(),
            "test_target_through": test_end.isoformat(),
        },
        "models": models,
    }


def ice_model(rows: list[dict]) -> dict:
    models = {}
    for event, season in ICE_EVENTS.items():
        examples = []
        for row in rows:
            if row["season"] != season or not row[event]:
                continue
            issue = date.fromisoformat(row["issue_on"])
            target = date.fromisoformat(row[event])
            examples.append(Example(issue, target, [float(row[key]) for key in ICE_FEATURES],
                                    (target - issue).days))
        train = [row for row in examples if row.issued_on.year <= 1975]
        calibration = [row for row in examples if 1976 <= row.issued_on.year <= 1983]
        test = [row for row in examples if 1984 <= row.issued_on.year <= 1992]
        models[event] = fit(train, calibration, test, "seasonal_median")
    return {
        "station": "Яна — Юбилейная (NSIDC 69)",
        "source": "NSIDC G01187 / Copernicus ERA5 (через Open-Meteo)",
        "splits": {"train_through": 1975, "calibration": [1976, 1983], "test": [1984, 1992]},
        "models": models,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=MODEL_PATH)
    args = parser.parse_args()
    water_path = FORECAST_DATA / "water_2026.csv"
    ice_path = FORECAST_DATA / "ice_yubileynaya.csv"
    artifact = {
        "schema_version": 1,
        "data_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (water_path, ice_path)},
        "water": water_model(read_csv(water_path)),
        "ice": ice_model(read_csv(ice_path)),
    }
    write_json(args.output, artifact)
    print(f"Trained {len(WATER_SERIES) * len(HORIZONS)} water forecasts and "
          f"{len(ICE_EVENTS)} ice forecasts: {args.output}")


if __name__ == "__main__":
    main()
