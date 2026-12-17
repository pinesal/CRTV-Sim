"""Length-neutral commercial selection and compact published usage history."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta


ADVERTISING_REVISION = 1
HISTORY_DAYS = 7
COMPLETION_ATTEMPTS = 16
PREVIOUS_DAY_MULTIPLIER = 0.25


class AdvertisingUsage:
    def __init__(self, connection, channel_id: int, target: date):
        self.connection = connection
        self.channel_id = channel_id
        self.target = target
        self.daypart = ""
        self.counts = Counter()
        self.previous_day = set()
        self.last_used = {}
        self.backfills = []
        start = (target - timedelta(days=HISTORY_DAYS)).isoformat()
        end = target.isoformat()
        days = {r['schedule_date']: r['generation_id'] for r in connection.execute(
            "SELECT schedule_date,generation_id FROM advertising_usage_days "
            "WHERE channel_id=? AND schedule_date>=? AND schedule_date<?",
            (channel_id, start, end))}
        rows = [dict(r) for r in connection.execute(
            "SELECT schedule_date,daypart_slug,asset_id,airing_count,last_ends_at "
            "FROM advertising_daily_usage WHERE channel_id=? AND schedule_date>=? AND schedule_date<?",
            (channel_id, start, end))]
        # Only published generations count. A pruned generation's compact ledger
        # remains useful; a replacement still on disk replaces its old ledger.
        for generation in connection.execute(
            "SELECT id,schedule_date FROM schedule_generations WHERE channel_id=? "
            "AND schedule_date>=? AND schedule_date<? AND status='active' ORDER BY schedule_date",
            (channel_id, start, end)).fetchall():
            day, identity = generation['schedule_date'], generation['id']
            if days.get(day) == identity:
                continue
            values = self.generation_rows(connection, identity)
            rows = [r for r in rows if r['schedule_date'] != day]
            rows.extend(dict(r, schedule_date=day) for r in values)
            self.backfills.append((day, identity, values))
        signature = []
        previous = (target - timedelta(days=1)).isoformat()
        for row in rows:
            key = (row['daypart_slug'], row['asset_id'])
            self.counts[key] += row['airing_count']
            if row['schedule_date'] == previous:
                self.previous_day.add(key)
            used = datetime.fromisoformat(row['last_ends_at'])
            if used > self.last_used.get(row['asset_id'], used - timedelta(seconds=1)):
                self.last_used[row['asset_id']] = used
            signature.append(tuple(row[k] for k in (
                'schedule_date', 'daypart_slug', 'asset_id', 'airing_count', 'last_ends_at')))
        self.input_fingerprint = hashlib.sha256(json.dumps(sorted(signature)).encode()).hexdigest()

    @staticmethod
    def generation_rows(connection, generation_id):
        return [dict(r) for r in connection.execute(
            """SELECT daypart_slug,asset_id,COUNT(*) AS airing_count,
                      strftime('%Y-%m-%dT%H:%M:%f+00:00',MAX(julianday(ends_at))) AS last_ends_at
               FROM schedule_entries WHERE generation_id=? AND asset_id IS NOT NULL
                 AND is_program=0 AND entry_type IN ('commercial','promo')
               GROUP BY daypart_slug,asset_id""", (generation_id,))]

    def weight(self, candidate):
        key = (self.daypart, candidate.asset_id)
        value = candidate.weight / (1 + self.counts[key])
        return value * (PREVIOUS_DAY_MULTIPLIER if key in self.previous_day else 1.0)

    def record(self, asset_id, daypart, ends_at):
        self.counts[(daypart, asset_id)] += 1
        self.last_used[asset_id] = ends_at

    @staticmethod
    def replace_day(connection, channel_id, day, generation_id, rows):
        connection.execute("DELETE FROM advertising_usage_days WHERE channel_id=? AND schedule_date=?",
                           (channel_id, day))
        connection.execute("INSERT INTO advertising_usage_days VALUES (?,?,?)",
                           (channel_id, day, generation_id))
        connection.executemany(
            "INSERT INTO advertising_daily_usage VALUES (?,?,?,?,?,?)",
            [(channel_id, day, r['daypart_slug'], r['asset_id'], r['airing_count'], r['last_ends_at'])
             for r in rows])

    def publish(self, generation_id):
        # Caller owns the schedule-activation transaction, including backfill.
        for day, identity, rows in self.backfills:
            self.replace_day(self.connection, self.channel_id, day, identity, rows)
        self.replace_day(self.connection, self.channel_id, self.target.isoformat(), generation_id,
                         self.generation_rows(self.connection, generation_id))


def prune_advertising_usage(connection, today: date):
    """Snapshot retained recent schedules before housekeeping removes detail."""
    cutoff = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    for row in connection.execute(
        "SELECT sg.id,sg.channel_id,sg.schedule_date FROM schedule_generations sg "
        "LEFT JOIN advertising_usage_days d ON d.channel_id=sg.channel_id "
        "AND d.schedule_date=sg.schedule_date WHERE sg.status='active' "
        "AND sg.schedule_date>=? AND sg.schedule_date<? "
        "AND (d.generation_id IS NULL OR d.generation_id<>sg.id)",
        (cutoff, today.isoformat())).fetchall():
        AdvertisingUsage.replace_day(connection, row['channel_id'], row['schedule_date'], row['id'],
                                     AdvertisingUsage.generation_rows(connection, row['id']))
    connection.execute("DELETE FROM advertising_usage_days WHERE schedule_date<?", (cutoff,))


def commercial_pack(pool, rng, cursor, last_used, budget_ms, maximum, holiday_slots,
                    cooldown, *, reserved_ids=None, usage=None, preferred_minimum=1, anchor=None):
    """Choose one fair anchor, then pack around it without replacing it."""
    if maximum <= 0 or budget_ms <= 0:
        return []
    # Stable identity ordering gives reproducibility without duration ordering.
    fitting = sorted({c.asset_id: c for c in pool if 0 < c.duration_ms <= budget_ms
                      and (c.collection_type != 'holiday' or holiday_slots is None or holiday_slots > 0)
                      }.values(), key=lambda c: c.asset_id)
    fresh = [c for c in fitting if not reserved_ids or c.asset_id not in reserved_ids]
    if fresh:
        fitting = fresh
    cooled = [c for c in fitting if c.asset_id not in last_used or
              (cursor - last_used[c.asset_id]).total_seconds() >=
              (c.cooldown_seconds if c.cooldown_seconds is not None else cooldown)]
    # A commercial pod may reuse its only fitting promo. The separate filler
    # picker retains its stricter rule against immediate cross-role promo reuse.
    available = cooled or fitting
    if anchor is not None:
        # The anchor already passed the full-budget eligibility/cooldown check.
        if anchor.duration_ms > budget_ms or anchor not in fitting:
            return []
        if anchor not in available:
            available = [anchor, *available]
    elif available:
        anchor = rng.choices(available, weights=[usage.weight(c) if usage else c.weight
                                               for c in available], k=1)[0]
    if anchor is None:
        return []
    others = [c for c in available if c.asset_id != anchor.asset_id]
    if maximum == 1 or not others:
        return [anchor]
    weights = {c.asset_id: usage.weight(c) if usage else c.weight for c in others}
    best, best_ms, ties = [anchor], anchor.duration_ms, 1
    for _ in range(COMPLETION_ATTEMPTS):
        chosen = [anchor]
        remaining = budget_ms - anchor.duration_ms
        holiday_count = int(anchor.collection_type == 'holiday')
        candidates = others.copy()
        while len(chosen) < maximum:
            candidates = [c for c in candidates if c.duration_ms <= remaining and
                          (c.collection_type != 'holiday' or holiday_slots is None or
                           holiday_count < holiday_slots)]
            if not candidates:
                break
            selected = rng.choices(candidates, weights=[weights[c.asset_id] for c in candidates], k=1)[0]
            chosen.append(selected)
            remaining -= selected.duration_ms
            holiday_count += int(selected.collection_type == 'holiday')
            candidates.remove(selected)
        filled = budget_ms - remaining
        # Minimum is a preference only among equally full completions of the
        # SAME anchor. It never excludes a one-commercial pod or rewards max count.
        rank = (filled, len(chosen) >= preferred_minimum)
        best_rank = (best_ms, len(best) >= preferred_minimum)
        if rank > best_rank:
            best, best_ms, ties = chosen, filled, 1
        elif rank == best_rank:
            ties += 1
            if rng.randrange(ties) == 0:
                best = chosen
    return best
