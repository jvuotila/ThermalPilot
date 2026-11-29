"""Estimate a heating window for a user-specified room temperature deadline."""
from math import exp

from .model import number, response_step, stamp

QUARTER_SECONDS = 15 * 60
PLANNING_SECONDS = 48 * 3600
MAX_RUN_SECONDS = 24 * 3600


def heating_window(now, deadline, temperature, target, outdoor, model, lag, gain_factor,
                   minimum_seconds, prices, optimize):
    """Choose a contiguous run using the room model and known total electricity prices."""
    if deadline - now > PLANNING_SECONDS or deadline - now < minimum_seconds:
        return None
    # Preserve exact starts at command checkpoints, then align future choices
    # with tariff boundaries. The first and last intervals can be partial.
    boundaries = [now, *range((int(now) // QUARTER_SECONDS + 1) * QUARTER_SECONDS,
                              int(deadline), QUARTER_SECONDS), deadline]
    loss = max(.001, min(.05, model['loss']))
    gain = max(.001, model['gain'] * gain_factor)
    background = model.get('base_gain', 0)
    response = max(0, min(1, model.get('response', 0)))
    passive = temperature
    coefficients = []
    for start, end in zip(boundaries, boundaries[1:]):
        hours = (end - start) / 3600
        retention = exp(-loss * hours)
        decay, response_average = response_step(1, 0, hours, lag)
        response, average = response_step(response, 0, hours, lag)
        passive = outdoor + (passive - outdoor) * retention + hours * (background + gain * average)
        coefficients.append((retention, decay, gain * hours * response_average,
                             gain * hours * (1 - response_average)))
    needed = target - passive
    if needed <= .05:
        return None
    # Reverse the linear room model to measure each interval's contribution at
    # the deadline, including residual output after the relay stops.
    effect = [0.]
    temperature_weight, response_weight = 1., 0.
    for retention, decay, carried, direct in reversed(coefficients):
        effect.append(effect[-1] + temperature_weight * direct + response_weight * (1 - decay))
        response_weight = temperature_weight * carried + response_weight * decay
        temperature_weight *= retention
    effect.reverse()

    costs = [0.]
    if optimize:
        known = [(stamp(row.get('start')), stamp(row.get('end')), number(row.get('price'))) for row in prices]
        known = [(start.timestamp(), end.timestamp(), price) for start, end, price in known
                 if start and end and price is not None and end > start]
        price_index = 0
        for start, end in zip(boundaries, boundaries[1:]):
            while price_index < len(known) and known[price_index][1] <= start:
                price_index += 1
            if price_index >= len(known) or not known[price_index][0] <= start < end <= known[price_index][1]:
                # With incomplete prices, use the latest recovery estimate.
                # A later refresh can optimize once the tariff is published.
                optimize = False
                break
            costs.append(costs[-1] + known[price_index][2] * (end - start))

    best, best_score = None, None
    for left, start in enumerate(boundaries[:-1]):
        for right in range(left + 1, len(boundaries)):
            end = boundaries[right]
            duration = end - start
            if duration > MAX_RUN_SECONDS:
                break
            if duration < minimum_seconds or (not optimize and end != deadline):
                continue
            warming = effect[left] - effect[right]
            shortfall = max(0., needed - warming - .05)
            # Cost only ranks runs with comparable comfort. If even the
            # longest run falls short, prioritize the warmest outcome.
            cost = costs[right] - costs[left] if optimize else duration
            score = (shortfall, cost, duration, -start)
            if best_score is None or score < best_score:
                best, best_score = (start, end), score
    return best
