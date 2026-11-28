"""Validate the persisted data that history readers and room models consume."""
import json
from math import isfinite

from .history import OBSERVATION_BUCKET_SECONDS


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def strict_json(raw):
    def reject(_):
        raise ValueError('Non-finite numbers are not allowed.')

    def parse_number(raw_number, convert):
        value = convert(raw_number)
        if not finite_number(value):
            reject(raw_number)
        return value

    return json.loads(
        raw, parse_constant=reject,
        parse_float=lambda value: parse_number(value, float),
        parse_int=lambda value: parse_number(value, int),
    )


def numeric_fields(record, fields):
    return isinstance(record, dict) and all(finite_number(record.get(key)) for key in fields)


def numeric_rows(rows, fields):
    return isinstance(rows, list) and all(numeric_fields(row, fields) for row in rows)


def numeric_vector(values, size):
    return isinstance(values, list) and len(values) == size and all(map(finite_number, values))


def numeric_matrix(values, size):
    return isinstance(values, list) and len(values) == size and all(
        numeric_vector(row, size) for row in values
    )


def valid_model(model):
    if not isinstance(model, dict):
        return False
    scalar_fields = (
        'loss', 'gain', 'base_gain', 'samples', 'heated_hours', 'idle_hours',
        'response', 'parameter_updates', 'xx', 'xy', 'yy', 'xz', 'yz', 'wind_loss',
        'wind_updates', 'solar_gain', 'solar_updates', 'air_response_lag_hours',
        'air_lag_updates', 'secondary_heat_until',
    )
    if any(key in model and not finite_number(model[key]) for key in scalar_fields):
        return False
    if any(model.get(key) is not None and not finite_number(model[key])
           for key in ('mae', 'response_time', 'learning_rate_since')):
        return False
    if not numeric_rows(model.get('learning_rates', []), ('time', 'heat', 'idle')):
        return False

    if 'solar_statistics' in model and not numeric_fields(model['solar_statistics'], ('xx', 'xz', 'hours')):
        return False
    if 'wind_statistics' in model:
        wind = model['wind_statistics']
        if (not numeric_fields(wind, ('hours', 'sum', 'squared'))
                or not numeric_matrix(wind.get('matrix'), 3)
                or not numeric_vector(wind.get('vector'), 3)):
            return False
    if 'air_lag_learning' in model:
        lag = model['air_lag_learning']
        if not numeric_fields(lag, ('heated_hours', 'idle_hours', 'starts', 'stops')):
            return False
        profiles = lag.get('profiles')
        if not isinstance(profiles, dict) or any(
            key not in ('5', '10', '15', '20', '30', '45', '60')
            or not numeric_fields(profile, (
                'response', 'loss', 'gain', 'xx', 'xy', 'yy', 'xz', 'yz',
                'error_sum', 'weight', 'comparisons',
            ))
            for key, profile in profiles.items()
        ):
            return False
        if any(lag.get(key) is not None and not finite_number(lag[key])
               for key in ('last_activity', 'last_time', 'transition_time')):
            return False
        if any(key in lag and not finite_number(lag[key]) for key in ('resume_time', 'last_selection_time')):
            return False
    if 'shared_air' in model:
        shared = model['shared_air']
        if not numeric_fields(shared, (
            'hours', 'heated_hours', 'idle_hours', 'updates', 'wind_hours', 'wind_sum', 'wind_squared',
        )):
            return False
        members = shared.get('members')
        couplings = shared.get('couplings')
        if (not isinstance(members, list) or any(not isinstance(member, str) for member in members)
                or not isinstance(couplings, dict) or not all(map(finite_number, couplings.values()))):
            return False
        size = 3 + len(members)
        if (not numeric_matrix(shared.get('matrix'), size) or not numeric_vector(shared.get('vector'), size)
                or not numeric_vector(shared.get('prior'), size)):
            return False
    fireplaces = model.get('fireplace_surface_gains', {})
    return isinstance(fireplaces, dict) and all(
        isinstance(profile, dict) and isinstance(profile.get('entity'), str)
        and numeric_rows(profile.get('cycles'), ('start', 'hours', 'xx', 'xy'))
        for profile in fireplaces.values()
    )


def valid_observation(table, row, payload):
    identity, bucket, _ = row
    if (not numeric_fields(payload, ('time',)) or type(bucket) is not int
            or int(payload['time']) // OBSERVATION_BUCKET_SECONDS * OBSERVATION_BUCKET_SECONDS != bucket):
        return False
    if table == 'zone_observations':
        return payload.get('zone_id') == identity and payload.get('room_id') == 'zone:' + identity
    return (
        payload.get('room_id') == identity
        and numeric_fields(payload, ('temperature',))
        and all(payload.get(key) is None or finite_number(payload[key])
                for key in ('outdoor', 'water', 'price', 'prediction'))
        and payload.get('activity') in (None, 0, 1)
        and (payload.get('forecast_context') is None or isinstance(payload['forecast_context'], list))
    )


def valid_forecast(row, payload, version):
    _, issued_bucket, horizon, due, _ = row
    if type(issued_bucket) is not int or type(horizon) is not int or horizon not in (1, 3, 6):
        return False
    if not finite_number(due):
        return False
    # Schema 1 also includes archived predictions without comparison data.
    if version == 1 and payload.keys() == {'prediction'}:
        return finite_number(payload['prediction'])
    if not numeric_fields(payload, ('issued', 'due', 'temperature', 'initial_temperature')):
        return False
    if (payload['due'] != due or payload.get('horizon') != horizon
            or int(payload['issued']) // 3600 * 3600 != issued_bucket
            or due != payload['issued'] + horizon * 3600):
        return False
    demand = payload.get('demand')
    return numeric_rows(demand, ('start', 'end')) and all(
        type(interval.get('on')) is bool and interval['start'] <= interval['end'] for interval in demand
    )


def valid_statistics(payload, version):
    if version == 1 and payload.keys() == {'samples'}:
        return finite_number(payload['samples'])
    return numeric_fields(payload, (
        'samples', 'temperature_sum', 'temperature_squared_sum', 'heating_samples', 'idle_samples',
        'unknown_activity_samples', 'prediction_error_sum', 'prediction_samples', 'first_time',
        'last_time', 'outdoor_min', 'outdoor_max',
    ))


def valid_summary(row, payload, version):
    if version == 1 and payload.keys() == {'samples'}:
        return finite_number(payload['samples'])
    statistics = payload.get('statistics')
    return (
        payload.get('season') == row[0] and payload.get('room_id') == row[1]
        and valid_model(payload.get('model'))
        and isinstance(statistics, dict)
        and (not statistics or valid_statistics(statistics, version))
    )


def valid_metadata(key, value):
    if not isinstance(key, str) or not isinstance(value, str):
        return False
    if key == 'collection_started_at':
        try:
            return isfinite(float(value))
        except ValueError:
            return False
    if key == 'weather_forecast_hours':
        rows = strict_json(value)
        return numeric_rows(rows, ('time', 'issued', 'temperature')) and all(
            isinstance(row.get('datetime'), str) and isinstance(row.get('condition'), str) for row in rows
        )
    if key == 'heat_pump_cop':
        record = strict_json(value)
        if not isinstance(record, dict):
            return False
        sources = record.get('sources', ['', ''])
        if (not isinstance(sources, list) or len(sources) != 2
                or any(not isinstance(source, str) for source in sources)
                or ('sources' in record and 'readings' not in record)):
            return False
        for key in ('readings', 'samples'):
            readings = record.get(key, [])
            if not numeric_rows(readings, ('time', 'cop', 'outdoor')) or any(
                'reported' in row and not finite_number(row['reported']) for row in readings
            ):
                return False
    return True


def validate_history_row(table, row, version):
    if table == 'metadata':
        valid = valid_metadata(*row)
    else:
        payload = strict_json(row[-1])
        if not isinstance(payload, dict) or not isinstance(row[0], str) or not row[0]:
            raise ValueError(f'Invalid backup history record in {table}.')
        if table in ('observations', 'zone_observations'):
            valid = valid_observation(table, row, payload)
        elif table == 'forecasts':
            valid = valid_forecast(row, payload, version)
        elif table == 'season_accumulators':
            valid = isinstance(row[1], str) and bool(row[1]) and valid_statistics(payload, version)
        else:
            valid = isinstance(row[1], str) and bool(row[1]) and valid_summary(row, payload, version)
    if not valid:
        raise ValueError(f'Invalid backup history record in {table}.')
