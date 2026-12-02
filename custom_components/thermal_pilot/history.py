"""Bounded local SQLite history. All calls run in HA's executor threads."""
from typing import Any
from pathlib import Path
import json
import sqlite3
from bisect import bisect_left
from datetime import datetime, timezone
from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass

from .const import HISTORY_DAYS
from .cop import (
    COP_HISTORY_DAYS, COP_MAX_READING, COP_READING_SECONDS, COP_SAMPLE_SECONDS,
    summarize_cop_interval,
)

OBSERVATION_BUCKET_SECONDS = 300
HISTORY_HOUR_SECONDS = 3600


@dataclass
class HourlyValues:
    total: float = 0.0
    count: int = 0
    minimum: float = float('inf')
    maximum: float = float('-inf')

    def add(self, value: float) -> None:
        self.total += value
        self.count += 1
        self.minimum = min(self.minimum, value)
        self.maximum = max(self.maximum, value)

    def summary(self, field: str) -> dict:
        return {
            field: round(self.total / self.count, 3),
            f'{field}_min': self.minimum,
            f'{field}_max': self.maximum,
        }


def _hour_start(time: float) -> int:
    return int(time // HISTORY_HOUR_SECONDS) * HISTORY_HOUR_SECONDS


def _add_hourly_durations(row_for_hour, previous, next_time, cutoff, now, zone):
    time = previous['time']
    # Brief gaps can be covered by the preceding observation. Longer gaps
    # only carry one sample interval, so outages cannot become heating time.
    end = min(now, next_time if 0 < next_time - time <= 600 else time + OBSERVATION_BUCKET_SECONDS)
    mode = previous.get('zone_mode' if zone else 'pump_mode',
                        'heat' if previous.get('activity') == 1 else None)
    fields = []
    if mode in ('heat', 'cool'):
        fields.append(f'{mode}_seconds')
    if not zone and previous.get('suggested_heat'):
        fields.append('suggested_seconds')
    if not fields:
        return
    start = max(time, cutoff)
    while start < end:
        hour = _hour_start(start)
        stop = min(end, hour + HISTORY_HOUR_SECONDS)
        row = row_for_hour(hour)
        for field in fields:
            row[field] = row.get(field, 0) + stop - start
        start = stop


def _match_forecast(rows, times, forecast):
    """Attach the comparison to the nearest observation, keeping the earlier tie."""
    if forecast.keys() == {'prediction'}:
        # Older archives have no observed baseline or heating context for comparison.
        return
    insertion_index = bisect_left(times, forecast['due'])
    candidates = [index for index in (insertion_index - 1, insertion_index)
                  if 0 <= index < len(rows)]
    nearest_index = min(candidates, key=lambda index: abs(rows[index]['time'] - forecast['due']))
    actual = rows[nearest_index]
    if (abs(actual['time'] - forecast['due']) > 300
            or actual['time'] < forecast['issued']
            or actual.get('forecast_context') != forecast.get('context')):
        return

    first_index = bisect_left(times, forecast['issued'])
    history = rows[first_index:nearest_index + 1]
    complete = (
        bool(history) and history[0]['time'] - forecast['issued'] <= 900
        and all(following['time'] - previous['time'] <= 900
                for previous, following in zip(history, history[1:]))
    )
    compared = matching = 0
    for observed in history:
        expected = next((interval['on'] for interval in forecast['demand']
                         if interval['start'] <= observed['time'] < interval['end']), None)
        if expected is None:
            continue
        if (observed.get('activity') is None
                or observed.get('forecast_context') != forecast.get('context')):
            complete = False
        else:
            compared += 1
            matching += bool(observed['activity']) == expected
    # Missing relay data or long recording gaps cannot count as similar heating.
    match = matching / compared if complete and compared else None
    key = f"forecast_{forecast['horizon']}h"
    actual[key] = forecast['temperature']
    actual[key + '_details'] = {
        'issued': forecast['issued'], 'due': forecast['due'],
        'error': abs(actual['temperature'] - forecast['temperature']),
        'persistence_error': abs(actual['temperature'] - forecast['initial_temperature']),
        'heating_match': match,
    }


class HistoryDatabase:
    def __init__(self, path):
        self.path = str(path)
        self.chart_revision = object()

    def invalidate_chart(self) -> None:
        """Mark completed writes or a database replacement for chart readers."""
        self.chart_revision = object()

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(self.path, timeout=20)
        con.execute('PRAGMA journal_mode=WAL')
        try:
            with con:
                yield con
        finally:
            con.close()

    def initialize(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            con.execute("INSERT OR IGNORE INTO metadata VALUES ('schema_version','1')")
            version = con.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0]
            if version != '1':
                raise ValueError('Unsupported history database schema version')
            con.execute('CREATE TABLE IF NOT EXISTS observations (room_id TEXT NOT NULL, time INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(room_id,time))')
            con.execute('CREATE INDEX IF NOT EXISTS observations_time ON observations(time)')
            con.execute('CREATE TABLE IF NOT EXISTS zone_observations (zone_id TEXT NOT NULL, time INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(zone_id,time))')
            con.execute('CREATE INDEX IF NOT EXISTS zone_observations_time ON zone_observations(time)')
            con.execute('CREATE TABLE IF NOT EXISTS forecasts (room_id TEXT NOT NULL, issued_bucket INTEGER NOT NULL, horizon INTEGER NOT NULL, due REAL NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(room_id,issued_bucket,horizon))')
            con.execute('CREATE INDEX IF NOT EXISTS forecasts_due ON forecasts(due)')
            con.execute('CREATE TABLE IF NOT EXISTS season_accumulators (season TEXT NOT NULL, room_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(season,room_id))')
            con.execute('CREATE TABLE IF NOT EXISTS season_summaries (season TEXT NOT NULL, room_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(season,room_id))')
            # Recover the original collection date from retained season aggregates.
            if not con.execute("SELECT 1 FROM metadata WHERE key='collection_started_at'").fetchone():
                times = []
                first = con.execute('SELECT MIN(time) FROM observations').fetchone()[0]
                if first is not None:
                    times.append(first)
                for payload, in con.execute('SELECT payload FROM season_accumulators'):
                    value = json.loads(payload).get('first_time')
                    if value is not None:
                        times.append(value)
                for payload, in con.execute('SELECT payload FROM season_summaries'):
                    value = json.loads(payload).get('statistics', {}).get('first_time')
                    if value is not None:
                        times.append(value)
                if times:
                    con.execute("INSERT INTO metadata VALUES ('collection_started_at',?)",(str(min(times)),))

    def save_weather_forecasts(self, rows, issued, now):
        """Keep the last forecast known before each hour, frozen once that hour begins.

        This small, shared cache has at most seven past and seven future days.
        Metadata keeps it inside existing SQLite backups without changing their
        schema or duplicating forecasts for every room.
        """
        cutoff = now - 7 * 86400
        with self._connect() as con:
            stored = con.execute("SELECT value FROM metadata WHERE key='weather_forecast_hours'").fetchone()
            previous = stored[0] if stored else '[]'
            records = {row['time']: row for row in json.loads(previous)
                       if cutoff <= row['time'] <= now + 7 * 86400}
            for row in rows:
                hour = int(datetime.fromisoformat(row['datetime'].replace('Z', '+00:00')).timestamp()) // 3600 * 3600
                # Never manufacture a past forecast from a newly fetched result.
                if issued > hour or issued > now or not cutoff <= hour <= now + 7 * 86400:
                    continue
                existing = records.get(hour)
                if existing and (hour < now or existing['issued'] >= issued):
                    continue
                records[hour] = {
                    'time': hour,
                    'datetime': datetime.fromtimestamp(hour, timezone.utc).isoformat(),
                    'issued': issued,
                    'temperature': row['temperature'],
                    'condition': row['condition'],
                }
            ordered = [records[hour] for hour in sorted(records)]
            encoded = json.dumps(ordered, separators=(',', ':'), allow_nan=False)
            # Cached forecast responses do not need another database write.
            if encoded != previous:
                con.execute("INSERT OR REPLACE INTO metadata VALUES ('weather_forecast_hours',?)", (encoded,))
        return [row for row in ordered if row['time'] < now]

    def record_heat_pump_cop(
        self, sources: tuple[str, str], now: float, cop: float | None, outdoor: float | None,
        reported: float | None = None,
    ) -> list[dict]:
        """Save a 15-minute summary and the inputs for the current interval."""
        bucket = int(now) // COP_SAMPLE_SECONDS * COP_SAMPLE_SECONDS
        reading_time = int(now) // COP_READING_SECONDS * COP_READING_SECONDS
        cutoff = bucket - COP_HISTORY_DAYS * 86400
        with self._connect() as con:
            stored = con.execute("SELECT value FROM metadata WHERE key='heat_pump_cop'").fetchone()
            previous = stored[0] if stored else '{}'
            record = json.loads(previous)
            # A different pump sensor or outdoor sensor needs its own calibration.
            readings = record['readings'] if record.get('sources') == list(sources) else []
            readings = [row for row in readings if cutoff < row['time'] <= bucket]
            same_interval = bool(readings and readings[-1]['time'] == bucket)
            samples = record.get('samples', []) if same_interval else []
            if same_interval and not samples:
                # A backup from the earlier single-reading format has no raw inputs.
                samples = [readings[-1]]
            last_report = samples[-1].get('reported') if samples else None
            if not same_interval and readings:
                last_report = readings[-1].get('reported')
            new_report = reported is None or reported != last_report
            if (cop is not None and 0 < cop <= COP_MAX_READING and outdoor is not None
                    and new_report and (not samples or samples[-1]['time'] < reading_time)):
                sample = {'time': reading_time, 'cop': cop, 'outdoor': outdoor}
                if reported is not None:
                    sample['reported'] = reported
                samples.append(sample)
                summary = summarize_cop_interval(bucket, samples)
                if same_interval:
                    readings[-1] = summary
                else:
                    readings.append(summary)
            encoded = json.dumps(
                {'sources': sources, 'readings': readings, 'samples': samples},
                separators=(',', ':'), allow_nan=False,
            )
            if encoded != previous:
                con.execute("INSERT OR REPLACE INTO metadata VALUES ('heat_pump_cop',?)", (encoded,))
        return readings

    def append(self, rows, cutoff, season='unknown'):
        with self._connect() as con:
            if rows:
                first = min((r['time'] for r in rows))
                con.execute(
                    "INSERT OR IGNORE INTO metadata VALUES ('collection_started_at',?)",
                    (str(first),)
                )
            # Five-minute buckets prevent unbounded growth from manual refreshes.
            for r in rows:
                bucket = int(r['time']) // OBSERVATION_BUCKET_SECONDS * OBSERVATION_BUCKET_SECONDS
                exists = con.execute(
                    'SELECT 1 FROM observations WHERE room_id=? AND time=?',
                    (r['room_id'], bucket)
                ).fetchone()
                con.execute(
                    'INSERT OR REPLACE INTO observations VALUES (?,?,?)',
                    (r['room_id'],bucket,json.dumps(r,separators=(',',':'),allow_nan=False))
                )
                if exists:
                    continue
                old = con.execute(
                    'SELECT payload FROM season_accumulators WHERE season=? AND room_id=?',
                    (season, r['room_id'])
                ).fetchone()
                stat = json.loads(old[0]) if old else {}
                if not stat or stat.keys() == {'samples'}:
                    # Counts alone cannot seed sums or temperature ranges.
                    legacy_samples = stat.get('samples')
                    stat = {
                        'samples': 0,
                        'temperature_sum': 0.0,
                        'temperature_squared_sum': 0.0,
                        'heating_samples': 0,
                        'idle_samples': 0,
                        'unknown_activity_samples': 0,
                        'prediction_error_sum': 0.0,
                        'prediction_samples': 0,
                        'first_time': r['time'],
                        'last_time': r['time'],
                        'outdoor_min': r['outdoor'],
                        'outdoor_max': r['outdoor'],
                    }
                    if legacy_samples is not None:
                        stat['legacy_samples'] = legacy_samples
                stat['samples'] += 1
                stat['temperature_sum'] += r['temperature']
                stat['temperature_squared_sum'] += r['temperature'] ** 2
                stat['last_time'] = r['time']
                stat['outdoor_min'] = min(stat['outdoor_min'], r['outdoor'])
                stat['outdoor_max'] = max(stat['outdoor_max'], r['outdoor'])
                stat['heating_samples' if r['activity'] == 1 else 'idle_samples' if r['activity'] == 0 else 'unknown_activity_samples'] += 1
                if r.get('prediction') is not None:
                    stat['prediction_error_sum'] += abs(r['prediction'] - r['temperature'])
                    stat['prediction_samples'] += 1
                con.execute(
                    'INSERT OR REPLACE INTO season_accumulators VALUES (?,?,?)',
                    (season,r['room_id'],json.dumps(stat,separators=(',',':')))
                )
            con.execute('DELETE FROM observations WHERE time < ?', (int(cutoff),))
            changed = con.total_changes
        if changed:
            self.invalidate_chart()

    def append_zones(self, rows, cutoff):
        """Keep zone identity separate from changing room membership and main room."""
        with self._connect() as con:
            for row in rows:
                con.execute('INSERT OR REPLACE INTO zone_observations VALUES (?,?,?)',
                            (
                                row['zone_id'],
                                int(row['time']) // OBSERVATION_BUCKET_SECONDS * OBSERVATION_BUCKET_SECONDS,
                                json.dumps(row,separators=(',',':'),allow_nan=False)
                            ))
            con.execute('DELETE FROM zone_observations WHERE time < ?',(int(cutoff),))
            changed = con.total_changes
        if changed:
            self.invalidate_chart()

    def record_forecasts(
        self, rooms: dict[str, Any], issued: float, cutoff: float,
    ) -> None:
        """Freeze each hour's first 1/3/6-hour forecasts before outcomes are known."""
        from .model import stamp
        with self._connect() as connection:
            for room_id, room in rooms.items():
                planned = room.get('plan') or {}
                slots = planned.get('slots', [])
                if not slots or room.get('temperature') is None:
                    continue
                for hours in (1, 3, 6):
                    due = issued + hours * 3600
                    left_time = issued
                    left_temperature = room['temperature']
                    predicted = None
                    for slot in slots:
                        end = stamp(slot['end']).timestamp()
                        if left_time < due <= end:
                            predicted = (
                                left_temperature + (slot['temperature'] - left_temperature)
                                * (due - left_time) / (end - left_time)
                            )
                            break
                        left_time = end
                        left_temperature = slot['temperature']
                    if predicted is None:
                        continue  # Never extrapolate beyond the plan's coverage.
                    demand = []
                    for slot in slots:
                        start = stamp(slot['start']).timestamp()
                        if start < due:
                            demand.append({
                                'start': max(issued, start),
                                'end': min(due, stamp(slot['end']).timestamp()),
                                'on': bool(slot['predicted_demand']),
                            })
                    payload = {
                        'issued': issued, 'due': due, 'horizon': hours,
                        'temperature': predicted, 'initial_temperature': room['temperature'],
                        'context': room.get('forecast_context'), 'demand': demand,
                    }
                    # IGNORE is intentional: later plans must not rewrite an earlier forecast.
                    connection.execute(
                        'INSERT OR IGNORE INTO forecasts VALUES (?,?,?,?,?)',
                        (room_id, int(issued) // 3600 * 3600, hours, due,
                         json.dumps(payload, allow_nan=False)),
                    )
            connection.execute('DELETE FROM forecasts WHERE due < ?', (cutoff,))

    def recent_room_observations(
        self, room_ids: list[str], start: float, end: float,
    ) -> dict[str, list[dict[str, Any]]]:
        """Read a bounded run of observations per room without matching forecasts."""
        with self._connect() as connection:
            return {
                room_id: [json.loads(payload) for payload, in connection.execute(
                    'SELECT payload FROM observations WHERE room_id=? AND time BETWEEN ? AND ? ORDER BY time',
                    (room_id, int(start), int(end)),
                )]
                for room_id in room_ids
            }

    def read(self, cutoff: float) -> list[dict[str, Any]]:
        """Return complete observations and forecast comparisons for the period."""
        return self._read_observations(cutoff, cutoff)

    def read_chart(
        self, cutoff: float, forecast_cutoff: float | None = None, include_prices: bool = False,
    ) -> list[dict[str, Any]]:
        """Return the chart fields, matching forecasts only for the room charts."""
        fields = (
            'room_id', 'time', 'activity', 'suggested_heat', 'pump_mode', 'pump_basis', 'pump_entity',
            'zone_id', 'zone_mode', 'zone_basis', 'zone_entity', 'outdoor', 'water',
        )
        if include_prices and forecast_cutoff is None:
            fields += ('price',)
        if forecast_cutoff is not None:
            # A forecast due just before the room chart starts can still match
            # an observation inside it.
            forecast_cutoff = max(cutoff, forecast_cutoff - 300)
            fields += ('price', 'temperature')
            fields += tuple(f'forecast_{hours}h{suffix}'
                            for hours in (1, 3, 6) for suffix in ('', '_details'))
        rows = self._read_observations(cutoff, forecast_cutoff)
        return [{key: row[key] for key in fields if key in row} for row in rows]

    def read_hourly_chart(self, cutoff: float, now: float, include_room_temperatures: bool = True) -> dict:
        """Summarize long history on the server without materializing raw rows."""
        rows = {}
        temperatures = defaultdict(HourlyValues)
        price_intervals = {}
        outdoor_samples = {}
        # Include the preceding ten minutes only to establish activity at the left edge.
        first_bucket = int((cutoff - 600) // OBSERVATION_BUCKET_SECONDS) * OBSERVATION_BUCKET_SECONDS
        with self._connect() as connection:
            connection.execute('BEGIN')
            for table, identity_column in (('observations', 'room_id'), ('zone_observations', 'zone_id')):
                zone = identity_column == 'zone_id'
                previous = {}
                query = (f'SELECT {identity_column},payload FROM {table} WHERE time BETWEEN ? AND ? '
                         f'ORDER BY time,{identity_column}')

                def row_for_hour(identity, hour):
                    return rows.setdefault((zone, identity, hour), {identity_column: identity, 'time': hour})

                for identity, payload in connection.execute(query, (first_bucket, int(now))):
                    observed = json.loads(payload)
                    time = observed['time']
                    if time > now:
                        continue

                    if identity in previous:
                        _add_hourly_durations(lambda hour: row_for_hour(identity, hour),
                                              previous[identity], time, cutoff, now, zone)
                    previous[identity] = observed
                    if time < cutoff or zone:
                        continue

                    hour = _hour_start(time)
                    if include_room_temperatures and (value := observed.get('temperature')) is not None:
                        temperatures[identity, hour].add(value)
                    # Shared readings appear in multiple room rows. Count each
                    # market quarter and each outdoor sample only once.
                    for key, bucket_size, samples in (
                        ('price', 900, price_intervals), ('outdoor', OBSERVATION_BUCKET_SECONDS, outdoor_samples),
                    ):
                        bucket = int(time // bucket_size) * bucket_size
                        value = observed.get(key)
                        if value is not None and (bucket not in samples or time >= samples[bucket][0]):
                            samples[bucket] = (time, value)

                for identity, observed in previous.items():
                    _add_hourly_durations(lambda hour: row_for_hour(identity, hour),
                                          observed, observed['time'] + OBSERVATION_BUCKET_SECONDS, cutoff, now, zone)

        for (identity, hour), values in temperatures.items():
            row = rows.setdefault((False, identity, hour), {'room_id': identity, 'time': hour})
            row.update(values.summary('temperature'))

        def shared_hours(samples, field):
            hours = defaultdict(HourlyValues)
            for time, value in samples.values():
                hours[_hour_start(time)].add(value)
            return [{'time': hour, **values.summary(field)} for hour, values in sorted(hours.items())]

        return {
            'rows': sorted(rows.values(), key=lambda row: row['time']),
            'prices': shared_hours(price_intervals, 'price'),
            'outdoor': shared_hours(outdoor_samples, 'outdoor'),
        }

    @staticmethod
    def trim_plan_chart(rows: list[dict[str, Any]], cutoff: float) -> list[dict[str, Any]]:
        """Apply the same room and zone boundaries as a direct chart read."""
        zone_cutoff = int(cutoff)
        bucket_seconds = OBSERVATION_BUCKET_SECONDS
        return [
            row for row in rows
            if (int(row['time']) // bucket_seconds * bucket_seconds >= zone_cutoff
                if row.get('zone_id') else row['time'] >= cutoff)
        ]

    def _read_observations(
        self, cutoff: float, forecast_cutoff: float | None,
    ) -> list[dict[str, Any]]:
        """Match frozen forecasts to observations within five minutes of their due time.

        Include earlier observations while matching so heating-context checks cover
        the full forecast interval, then return only the requested display period.
        """
        # The indexed timestamp is the bucket start, while payloads hold the
        # actual observation time. Include the cutoff bucket, then trim by time.
        read_from = int(cutoff) // OBSERVATION_BUCKET_SECONDS * OBSERVATION_BUCKET_SECONDS
        if forecast_cutoff is not None:
            read_from = min(read_from, int(forecast_cutoff - 6 * 3600 - 300))
        with self._connect() as connection:
            connection.execute('BEGIN')
            all_rows = [json.loads(row[0]) for row in connection.execute(
                'SELECT payload FROM observations WHERE time >= ? ORDER BY time,room_id',
                (read_from,),
            )]
            zone_rows = [json.loads(row[0]) for row in connection.execute(
                'SELECT payload FROM zone_observations WHERE time >= ? ORDER BY time,zone_id',
                (int(cutoff),),
            )]
            forecasts = []
            if forecast_cutoff is not None:
                forecasts = [(room_id, json.loads(payload)) for room_id, payload in connection.execute(
                    'SELECT room_id,payload FROM forecasts WHERE due >= ? ORDER BY due,rowid', (forecast_cutoff,),
                )]
        grouped = {}
        if forecasts:
            for row in all_rows:
                grouped.setdefault(row['room_id'], []).append(row)
        times = {room_id: [row['time'] for row in rows] for room_id, rows in grouped.items()}
        for room_id, forecast in forecasts:
            if rows := grouped.get(room_id):
                _match_forecast(rows, times[room_id], forecast)
        visible_rows = [row for row in all_rows if row['time'] >= cutoff]
        return sorted(visible_rows + zone_rows, key=lambda row: (row['time'], row['room_id']))

    def _forecast_accuracy_rows(self, cutoff: float):
        """Yield matched observations a room at a time from one SQLite snapshot."""
        read_from = int(cutoff - 6 * 3600 - 300)
        with self._connect() as connection:
            connection.execute('BEGIN')
            rooms = connection.execute(
                'SELECT DISTINCT room_id FROM forecasts WHERE due >= ? ORDER BY room_id', (cutoff,),
            )
            for room_id, in rooms:
                rows = [json.loads(payload) for payload, in connection.execute(
                    'SELECT payload FROM observations WHERE room_id=? AND time>=? ORDER BY time',
                    (room_id, read_from),
                )]
                if not rows:
                    continue
                times = [row['time'] for row in rows]
                for payload, in connection.execute(
                    'SELECT payload FROM forecasts WHERE room_id=? AND due>=? ORDER BY due,rowid',
                    (room_id, cutoff),
                ):
                    _match_forecast(rows, times, json.loads(payload))
                # Keep the same per-room summation order as read(cutoff).
                yield from (row for row in sorted(rows, key=lambda row: row['time']) if row['time'] >= cutoff)

    def forecast_accuracy(self, cutoff: float) -> dict[str, Any]:
        """Aggregate absolute errors separately for each room and forecast horizon."""
        results = {}
        with closing(self._forecast_accuracy_rows(cutoff)) as observations:
            for row in observations:
                self._accumulate_forecast_accuracy(results, row)
        for room in results.values():
            for statistics in room.values():
                statistics['mae'] = statistics.pop('error_sum') / statistics['count']
                statistics['persistence_mae'] = statistics.pop('persistence_sum') / statistics['count']
                if statistics['similar_heating_count']:
                    statistics['similar_heating_mae'] = (
                        statistics.pop('similar_error_sum') / statistics['similar_heating_count']
                    )
                else:
                    statistics['similar_heating_mae'] = None
        return results

    @staticmethod
    def _accumulate_forecast_accuracy(results, row):
        for hours in (1, 3, 6):
            detail = row.get(f'forecast_{hours}h_details')
            if not detail:
                continue
            statistics = results.setdefault(row['room_id'], {}).setdefault(str(hours), {
                'count': 0, 'error_sum': 0, 'persistence_sum': 0,
                'similar_heating_count': 0, 'similar_error_sum': 0,
            })
            statistics['count'] += 1
            statistics['error_sum'] += detail['error']
            statistics['persistence_sum'] += detail['persistence_error']
            if detail['heating_match'] is not None and detail['heating_match'] >= 0.9:
                statistics['similar_heating_count'] += 1
                statistics['similar_error_sum'] += detail['error']

    def collection_summary(self, rooms: dict[str, str], now: float) -> dict[str, Any]:
        """Get the latest stored measurement and rooms observed in the last day."""
        latest = None
        missing = []
        cutoff = now - 86400
        with self._connect() as con:
            first = con.execute(
                "SELECT value FROM metadata WHERE key='collection_started_at'"
            ).fetchone()
            for room_id, name in rooms.items():
                observed_at = None
                # The primary key indexes each room's time buckets. Use the
                # payload timestamp so a sample near the 24-hour boundary is counted correctly.
                for (payload,) in con.execute(
                    'SELECT payload FROM observations WHERE room_id=? AND time<=? ORDER BY time DESC',
                    (room_id, int(now)),
                ):
                    sample_at = json.loads(payload)['time']
                    if sample_at <= now:
                        observed_at = sample_at
                        break
                if observed_at is not None and (latest is None or observed_at > latest):
                    latest = observed_at
                if observed_at is None or observed_at < cutoff:
                    missing.append(name)
        return {
            'started_at': float(first[0]) if first else None,
            'latest_at': latest,
            'rooms_total': len(rooms),
            'rooms_observed': len(rooms) - len(missing),
            'rooms_missing': missing,
            'retention_days': HISTORY_DAYS,
        }

    def size(self):
        with self._connect() as con:
            count = con.execute('SELECT COUNT(*) FROM observations').fetchone()[0]
            first = con.execute("SELECT value FROM metadata WHERE key='collection_started_at'").fetchone()
            started_at = float(first[0]) if first else None
        files = [Path(self.path), Path(self.path + '-wal'), Path(self.path + '-shm')]
        return {
            'rows': count,
            'started_at': started_at,
            'bytes': sum((p.stat().st_size for p in files if p.exists()))
        }

    def compact_season(self, season, models, fingerprints, keep_since):
        """Keep sufficient learning statistics and full-season aggregates, not raw rows.

VACUUM runs only on season transition, off HA's event loop. Model state in
HA Store remains the active warm-start source; archive snapshots are auditable.
"""
        with self._connect() as con:
            stats = {
                rid: json.loads(payload) for rid,
                payload in con.execute('SELECT room_id,payload FROM season_accumulators WHERE season=?', (season,))
            }
            for rid, model in models.items():
                snapshot = {
                    'season': season,
                    'room_id': rid,
                    'model': model,
                    'mapping_fingerprint': fingerprints.get(rid),
                    'statistics': stats.get(rid, {})
                }
                con.execute(
                    'INSERT OR REPLACE INTO season_summaries VALUES (?,?,?)',
                    (season,rid,json.dumps(snapshot,separators=(',',':'),allow_nan=False))
                )
            con.execute('DELETE FROM observations WHERE time < ?',(int(keep_since),))
        self.invalidate_chart()
        with self._connect() as con:
            con.execute('VACUUM')

    def summaries(self):
        with self._connect() as con:
            return [json.loads(r[0]) for r in con.execute('SELECT payload FROM season_summaries ORDER BY season DESC,room_id')]
