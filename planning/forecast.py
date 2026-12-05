from datetime import date, timedelta
from statistics import mean


DAY = timedelta(days=1)
LOOKBACK = 6
HORIZONS = range(1, 11)
WATER_SERIES = ("stage_cm", "kuyga_severny_cm", "severny_nizhneyansk_cm")
ICE_EVENTS = {
    "spring_drift": "spring",
    "ice_free": "spring",
    "first_ice": "autumn",
    "freeze_up": "autumn",
}
ICE_FEATURES = ("mean_last_14_c", "thaw_degree_days", "freeze_degree_days")


def water_features(history: dict[date, float], issue: date) -> list[float] | None:
    recent = [history.get(issue - offset * DAY) for offset in range(LOOKBACK)]
    if any(value is None for value in recent):
        return None
    latest = recent[0]
    return [latest - recent[1], (latest - recent[3]) / 3, (latest - recent[5]) / 5]


def ice_issue_date(year: int, season: str) -> date:
    return date(year, 5, 15) if season == "spring" else date(year, 9, 10)


def temperature_features(temperatures: dict[date, float], issue: date, season: str) -> dict:
    # Allow five calendar days between the latest daily input and the model issue.
    length = 60 if season == "spring" else 30
    values = [temperatures[issue - (5 + offset) * DAY] for offset in range(length)]
    return dict(zip(ICE_FEATURES, (
        round(mean(values[:14]), 4),
        round(sum(max(value, 0) for value in values), 4),
        round(sum(max(-value, 0) for value in values), 4),
    ), strict=True))


def linear_predict(coefficients: dict, features: list[float]) -> float:
    return coefficients["intercept"] + sum(
        weight * value for weight, value in zip(coefficients["weights"], features, strict=True)
    )


def interval(model: dict, features: list[float], reference: float) -> tuple[float, float, float]:
    point = reference + linear_predict(model["coefficients"], features)
    low, high = model["residual_interval"]
    return point + min(low, 0), point, point + max(high, 0)


def predict_water(model: dict, issue: date, history: dict[str, dict[date, float]]) -> dict:
    days = {(issue + h * DAY).isoformat(): {} for h in HORIZONS}
    for series in WATER_SERIES:
        observations = history.get(series, {})
        features = water_features(observations, issue)
        if features is None:
            continue
        series_models = model["water"]["models"][series]
        for horizon in HORIZONS:
            forecast = series_models.get(str(horizon))
            if forecast is None:
                continue
            lower, point, upper = interval(forecast, features, observations[issue])
            if series != "stage_cm":
                lower, point, upper = (max(0.0, value) for value in (lower, point, upper))
            days[(issue + horizon * DAY).isoformat()][series] = {
                "lower_cm": round(lower, 1),
                "value_cm": round(point, 1),
                "upper_cm": round(upper, 1),
                "method": forecast["selected"],
            }
    return days


def predict_ice(model: dict, as_of: date, inputs: dict[date, list[float]]) -> dict:
    events = {}
    for event, season in ICE_EVENTS.items():
        issue = ice_issue_date(as_of.year, season)
        if issue not in inputs or issue > as_of:
            continue
        lower, point, upper = interval(model["ice"]["models"][event], inputs[issue], 0)
        events[event] = {
            "issued_on": issue.isoformat(),
            "earliest": (issue + round(lower) * DAY).isoformat(),
            "estimate": (issue + round(point) * DAY).isoformat(),
            "latest": (issue + round(upper) * DAY).isoformat(),
        }
    return events
