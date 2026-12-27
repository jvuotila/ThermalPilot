"""Compare slow slab responses against recorded room temperatures."""
from dataclasses import dataclass

from .model import effective_loss, number, response_step, solar_enabled, solar_gain


@dataclass
class FloorResponse:
    lag: float
    response: float
    time: float
    activity: float

    def advance(self, current: dict) -> bool:
        """Only carry stored heat forward across observed relay intervals."""
        hours = (current['time'] - self.time) / 3600
        if not 0 <= hours <= .25 or current.get('activity') not in (0, 1):
            return False
        if hours:
            self.response, _ = response_step(self.response, self.activity, hours, self.lag)
        self.time = current['time']
        self.activity = current['activity']
        return True


def estimate_floor_response(rows, fingerprint, room, model) -> FloorResponse | None:
    """Replay the same relay inputs at different lags over six-hour windows.

    Compare against the configured lag with fixed loss and gain. This is a
    planning estimate only, independent of the persistent parameter fit.
    """
    configured = room['lag_hours']
    lags = [configured] + [lag for lag in (6, 9, 12, 15, 18) if lag > configured]
    warmup_hours = 3 * max(lags)
    errors = {lag: [] for lag in lags}
    responses = dict.fromkeys(lags, 0.0)
    previous = None
    continuous = window = heated = idle = 0.0
    starts = 0
    for row in rows:
        if (row.get('excluded') or row.get('activity') not in (0, 1)
                or number(row.get('temperature')) is None or number(row.get('outdoor')) is None
                or (row.get('forecast_context') or [])[:len(fingerprint)] != fingerprint):
            previous = None
            continue
        hours = (row['time'] - previous['time']) / 3600 if previous else 0
        if not 0 < hours <= .25:
            continuous = window = 0.0
            responses = dict.fromkeys(lags, 0.0)
            previous = row
            continue

        # Warm up every profile for three time constants before comparing
        # them. The unknown initial heat then contributes at most 5%.
        scoring = continuous >= warmup_hours
        if scoring and not window:
            temperatures = dict.fromkeys(lags, previous['temperature'])
        activity = previous['activity']
        loss = effective_loss(model, previous.get('wind'))
        gain = model['gain'] * number(previous.get('water_factor'), 1.0)
        background = model.get('base_gain', 0) + solar_gain(model, previous.get('solar'), solar_enabled(room))
        for lag in lags:
            responses[lag], average = response_step(responses[lag], activity, hours, lag)
            if scoring:
                temperatures[lag] += hours * (
                    loss * (previous['outdoor'] - temperatures[lag]) + gain * average + background
                )
        if scoring:
            heated += hours * activity
            idle += hours * (1 - activity)
            starts += int(not activity and row['activity'])
            window += hours
            if window >= 6 - 1e-6:
                for lag in lags:
                    errors[lag].append(abs(temperatures[lag] - row['temperature']))
                window = 0.0
        continuous += hours
        previous = row

    count = len(errors[configured])
    if (not previous or continuous < warmup_hours or count < 20
            or starts < 3 or min(heated, idle) < 12):
        return None

    # Select on earlier windows and require a real improvement on newer ones.
    # Prefer the shorter response when the scores are nearly tied.
    split = count * 2 // 3
    training = {lag: sum(values[:split]) / split for lag, values in errors.items()}
    best = min(training.values())
    selected = next(lag for lag in lags if training[lag] <= best * 1.05)
    validation = {lag: sum(values[split:]) / (count - split) for lag, values in errors.items()}
    required_improvement = max(.03, .1 * validation[configured])
    if room.get('house_foundation') != 'slab_on_ground':
        # A concrete floor can also be suspended. Give the configured lag
        # one extra validation window's weight until room evidence dominates.
        required_improvement += validation[configured] / (count - split)
    if validation[configured] - validation[selected] < required_improvement:
        return None
    return FloorResponse(selected, responses[selected], previous['time'], previous['activity'])
