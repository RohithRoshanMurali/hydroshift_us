"""Proposed common scoring mask and observed high-flow event support."""

from dataclasses import dataclass
from datetime import date
from math import isfinite

from src.data import development_profile as eda

HIGH_QUANTILE = 0.95
MIN_REFERENCE_DAYS = 365
MIN_HIGH_FLOW_DAYS = 20
MIN_COMPLETE_EVENTS = 5
MIN_ERROR_DAYS = 30
MIN_EFFICIENCY_DAYS = 90


@dataclass(frozen=True, slots=True)
class Observation:
    depth: float
    quality: str


@dataclass(frozen=True, slots=True)
class EventWindow:
    first: date
    last: date

    def labels(self):
        return (self.first + i * eda.DAY for i in range((self.last - self.first).days + 1))


def evaluation_observations(basin, window, history):
    """Use the date and flow on the exact successor of each eligible issue label."""
    observations = {}
    for issue, observed in zip(basin, basin[1:]):
        target = observed.label
        eda.require(issue.label + eda.DAY == target, "Scoring requires an exact next-label target.")
        if window[0] <= target <= window[1] and issue.history_days >= history:
            eda.require(issue.target_state == observed.flow_state and target not in observations,
                        "Target date or quality disagrees with the accepted common mask.")
            if observed.flow_state in ("A", "A:e"):
                eda.require(observed.observed_flow is not None and isfinite(observed.observed_flow)
                            and observed.observed_flow >= 0, "Expected a finite nonnegative scoring observation.")
                observations[target] = Observation(observed.observed_flow, observed.flow_state)
    return observations


def verify_prediction_coverage(expected, required_arms, predictions_by_arm):
    """Require exactly one finite prediction per expected key in each prespecified arm."""
    eda.require(bool(required_arms) and set(predictions_by_arm) == set(required_arms),
                "Prediction arms differ from the prespecified comparison.")
    paired = {}
    for arm, predictions in predictions_by_arm.items():
        indexed = {}
        for key, value in predictions:
            eda.require(key in expected and key not in indexed and isfinite(value),
                        f"{arm} prediction has an unexpected or duplicate key or nonfinite value: {key}.")
            indexed[key] = value
        eda.require(len(indexed) == len(expected), f"{arm} is missing expected scoring keys.")
        paired[arm] = indexed
    return paired


def event_windows(observations, high_labels):
    """Bridge one observed low day. Add one observed shoulder on each side."""
    complete = []
    censored = 0
    high = sorted(high_labels)
    if not high:
        return complete, censored
    start = previous = high[0]
    for current in [*high[1:], None]:
        if current is not None and (current - previous == eda.DAY
                                    or (current - previous == 2 * eda.DAY and previous + eda.DAY in observations)):
            previous = current
            continue
        before, after = start - eda.DAY, previous + eda.DAY
        if before in observations and after in observations:
            complete.append(EventWindow(before, after))
        else:
            censored += 1
        start = previous = current
    return complete, censored


def support_class(reference_days, high_days, complete_events):
    if reference_days < MIN_REFERENCE_DAYS:
        return "short_reference"
    if high_days < MIN_HIGH_FLOW_DAYS:
        return "too_few_high_flow_days"
    if complete_events < MIN_COMPLETE_EVENTS:
        return "too_few_complete_events"
    return "supported"


def overall_support(ordered):
    enough = len(ordered) >= MIN_ERROR_DAYS
    return {
        "MAE_RMSE_supported": enough,
        "PBIAS_observation_support": enough and ordered[-1] > 0,
        "NSE_KGE_observation_support": len(ordered) >= MIN_EFFICIENCY_DAYS and ordered[-1] > ordered[0],
    }


def scoring_support(observations):
    values = sorted(obs.depth for obs in observations.values())
    a_only = {target for target, obs in observations.items() if obs.quality == "A"}
    reference_days = len(values)
    threshold = eda.linear_quantile(values, HIGH_QUANTILE) if reference_days >= MIN_REFERENCE_DAYS else None
    high_labels = {target for target, obs in observations.items() if threshold is not None and obs.depth > threshold}
    events, censored = event_windows(observations, high_labels)
    complete_a_only = sum(all(day in a_only for day in event.labels()) for event in events)
    high_a_only = len(high_labels & a_only)
    return {
        "reference_days": reference_days, "A_only_days": len(a_only),
        **{f"overall_{key}": value for key, value in overall_support(values).items()},
        **{f"A_only_overall_{key}": value for key, value in
           overall_support(sorted(observations[target].depth for target in a_only)).items()},
        "observed_Q95_mm_day": threshold,
        "observations_tied_at_Q95": values.count(threshold) if threshold is not None else None,
        "primary_high_flow_days": len(high_labels) if threshold is not None else None,
        "primary_complete_events": len(events) if threshold is not None else None,
        "primary_censored_events": censored if threshold is not None else None,
        "primary_high_flow_support": support_class(reference_days, len(high_labels), len(events)),
        "A_only_high_flow_days": high_a_only if threshold is not None else None,
        "A_only_complete_events": complete_a_only if threshold is not None else None,
        "A_only_high_flow_support": support_class(reference_days, high_a_only, complete_a_only),
    }
