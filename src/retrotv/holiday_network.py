"""Persist whole-season holiday calendars shared by daily schedule builders."""
from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from retrotv.db import utc_now
from retrotv.holiday_pacing import PACING_REVISION, calendar_assignments, package_ids
from retrotv.process_control import ProcessCancelled


_locks_guard = threading.Lock()
_locks: dict[str, threading.RLock] = {}


def schedule_lock(config):
    key = str(config.database_path.resolve()).casefold()
    with _locks_guard:
        return _locks.setdefault(key, threading.RLock())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class SharedAirings:
    def __init__(self, asset_ids, timezone):
        self.asset_ids = set(asset_ids)
        self.timezone = timezone
        self.airings = defaultdict(list)
        self.identities = set()
        self.fixed = set()

    def interval(self, day, minute, footprint):
        start = datetime.combine(day, time.min, self.timezone) + timedelta(minutes=minute)
        return start.timestamp(), start.timestamp() + footprint / 1000

    def add(self, channel, asset_ids, start, end, day, *, fixed=False):
        for asset_id in self.asset_ids.intersection(asset_ids):
            identity = (channel, asset_id, start, end)
            if fixed:
                self.fixed.add(identity)
            if identity not in self.identities:
                self.identities.add(identity)
                self.airings[asset_id].append((channel, start, end, day))

    def reserve(self, channel, item, _season_start=None):
        if item.get("target_date"):
            day = date.fromisoformat(item["target_date"])
            start, end = self.interval(day, item["slot"], item["footprint_ms"])
            self.add(channel, package_ids(item), start, end, day)

    def score(self, channel, item, day, minute, footprint):
        start, end = self.interval(day, minute, footprint)
        conflicts = set()
        same_day = set()
        for asset_id in self.asset_ids.intersection(package_ids(item)):
            for other, lo, hi, other_day in self.airings[asset_id]:
                if channel == other:
                    continue
                if start < hi and lo < end:
                    conflicts.add((other, lo, hi))
                first_date = datetime.fromtimestamp(start, self.timezone).date()
                last_date = datetime.fromtimestamp(end - .001, self.timezone).date()
                other_first = datetime.fromtimestamp(lo, self.timezone).date()
                other_last = datetime.fromtimestamp(hi - .001, self.timezone).date()
                if first_date <= other_last and other_first <= last_date:
                    same_day.add((other, lo, hi))
        return len(conflicts), len(same_day)

    def fixed_overlap(self, channel, item, day, minute, footprint):
        start, end = self.interval(day, minute, footprint)
        return any(other != channel and start < hi and lo < end
                   and (other, asset, lo, hi) in self.fixed
                   for asset in self.asset_ids.intersection(package_ids(item))
                   for other, lo, hi, _ in self.airings[asset])

    def unreserve(self, channel, item):
        if not item.get("target_date"):
            return
        start, end = self.interval(date.fromisoformat(item["target_date"]), item["slot"], item["footprint_ms"])
        for asset in self.asset_ids.intersection(package_ids(item)):
            identity = (channel, asset, start, end)
            if identity in self.fixed:
                continue
            self.identities.discard(identity)
            self.airings[asset] = [row for row in self.airings[asset] if row[:3] != (channel, start, end)]

    def conflicts(self, channel, item, day, minute, footprint):
        start, end = self.interval(day, minute, footprint)
        result = []
        for asset_id in sorted(self.asset_ids.intersection(package_ids(item))):
            for other, lo, hi, _ in self.airings[asset_id]:
                if other != channel and start < hi and lo < end:
                    result.append({
                        "asset_id": asset_id, "channel": other,
                        "starts_at": datetime.fromtimestamp(lo, self.timezone).isoformat(),
                        "ends_at": datetime.fromtimestamp(hi, self.timezone).isoformat(),
                        "reason": "No non-overlapping placement fits the available seasonal capacity",
                    })
        return result


class HolidayNetworkPlanner:
    def __init__(self, builder):
        self.builder = builder
        self.connection = builder.connection
        self.config = builder.config

    def _check(self, cancelled):
        if cancelled is not None and cancelled():
            raise ProcessCancelled("Holiday planning deferred because playback or shutdown started")

    def occurrences(self, requested):
        """Include future overlapping holidays before their first scheduled day."""
        candidates = []
        for rule in self.builder.rules.holidays:
            if not rule.enabled or rule.mode == "decorate":
                continue
            month, day = map(int, rule.start_month_day.split("-"))
            for year in range(requested.year - 1, requested.year + 2):
                try:
                    anchor = date(year, month, day)
                except ValueError:
                    anchor = date(year, month, 28)
                start, end = self.builder._holiday_season_bounds(rule, anchor)
                candidates.append((rule, start, end))
        chosen = [entry for entry in candidates if entry[1] <= requested <= entry[2]]
        if not chosen:
            return []
        while True:
            start, end = min(row[1] for row in chosen), max(row[2] for row in chosen)
            expanded = [row for row in candidates if row[1] <= end and start <= row[2]]
            if len(expanded) == len(chosen):
                return sorted(expanded, key=lambda row: (-row[0].priority, row[0].slug, row[1]))
            chosen = expanded

    def _participants(self):
        from retrotv.synthetic import weather_channel_definition

        excluded = {"guide", "__guide__", "shared", weather_channel_definition(self.config).slug}
        return [str(row["slug"]) for row in self.connection.execute(
            """SELECT c.slug FROM channels c LEFT JOIN channel_playback_preferences p ON p.channel_id=c.id
               WHERE c.enabled=1 AND COALESCE(p.playback_mode,'scheduled')='scheduled' ORDER BY c.slug"""
        ) if row["slug"] not in excluded]

    def _dependency_token(self):
        return (self.connection.total_changes,
                self.connection.execute("PRAGMA data_version").fetchone()[0],
                str(self.builder.timezone),
                digest({key: self.config.data.get(key) for key in
                        ("scheduling", "seasonal", "blocks", "announcements")}))

    def accept_schedule_writes(self):
        cached = getattr(self.builder, "_network_dependency_cache", None)
        if cached:
            self.builder._network_dependency_cache = (self._dependency_token(), *cached[1:])

    def _fingerprint(self, occurrences, channels, *, force=False):
        token = self._dependency_token()
        scope = [(rule.slug, start, end) for rule, start, end in occurrences], channels
        cached = getattr(self.builder, "_network_dependency_cache", None)
        if not force and cached and cached[:2] == (token, scope):
            return cached[2]
        # Only scheduling inputs participate. Artwork, generated announcements,
        # and ordinary daily publication cannot invalidate a seasonal plan.
        locked = [tuple(row) for row in self.connection.execute(
            """SELECT c.slug,g.schedule_date,e.asset_id,e.starts_at,e.ends_at,
                      e.programming_owner,e.media_start_ms,e.media_end_ms
               FROM schedule_generations g JOIN channels c ON c.id=g.channel_id
               JOIN schedule_entries e ON e.generation_id=g.id
               WHERE g.status='active' AND g.locked=1 AND e.is_program=1
                 AND g.schedule_date BETWEEN ? AND ? ORDER BY c.slug,e.starts_at,e.id""",
            (min(row[1] for row in occurrences).isoformat(), max(row[2] for row in occurrences).isoformat()),
        )]
        tables = {}
        for table, columns in {
            "channel_schedule_preferences": "channel_id,recurring_enabled,unique_weekends,presentation_format",
            "channel_playback_preferences": "channel_id,playback_mode",
            "external_sources": "root_id,series_title,availability",
            "external_assignments": "id,root_id,channel_slug,scope,enabled",
            "storage_roots": "id,source_kind,absolute_path,enabled",
            "block_profiles": "asset_id,boundary_policy,probability_override,enabled",
        }.items():
            tables[table] = [tuple(row) for row in self.connection.execute(f"SELECT {columns} FROM {table} ORDER BY 1")]
        catalog = [tuple(row) for row in self.connection.execute(
            """SELECT a.id,a.source_root_id,a.source_relative_path,a.modified_ns,a.media_type,
                      a.channel_slug,a.daypart_slug,a.collection_type,a.collection_slug,a.holiday_slug,
                      a.holiday_weekly_slug,a.series_title,a.display_title,a.enabled_for_scheduling,
                      a.review_status,a.metadata_status,a.integrity_status,m.duration_seconds,
                      e.channel_slug,e.daypart_slug,e.enabled,e.weight
               FROM assets a LEFT JOIN asset_media_info m ON m.asset_id=a.id
               LEFT JOIN asset_eligibility e ON e.asset_id=a.id
               WHERE a.media_type IN ('episode','short','movie','complete_block')
               ORDER BY a.id,e.channel_slug,e.daypart_slug"""
        )]
        shadows = [tuple(row) for row in self.connection.execute(
            """SELECT s.id,s.shadow_relative_path,s.target_asset_id,s.media_type,s.channel_slug,
                      s.daypart_slug,s.collection_type,s.collection_slug,s.holiday_slug,s.holiday_weekly_slug,
                      s.series_title,s.display_title,s.status,e.channel_slug,e.daypart_slug,e.enabled,e.weight
               FROM shadow_files s
               LEFT JOIN shadow_eligibility e ON e.shadow_id=s.id
               WHERE s.media_type IN ('episode','short','movie','complete_block')
               ORDER BY s.id,e.channel_slug,e.daypart_slug"""
        )]
        from retrotv.iptv import IPTVService
        weekly = {window.slug for window in self.builder.rules.windows}
        fixed_weekly = []
        if weekly:
            fixed_weekly = [tuple(row) for row in self.connection.execute(
                f"""WITH packages AS (
                    SELECT c.slug,g.schedule_date,e.asset_id,e.is_program,e.programming_owner,
                        COALESCE(e.programming_block_id,-e.id) AS package_id,
                        MIN(e.starts_at) OVER (PARTITION BY g.id,COALESCE(e.programming_block_id,-e.id)) AS lo,
                        MAX(e.ends_at) OVER (PARTITION BY g.id,COALESCE(e.programming_block_id,-e.id)) AS hi
                    FROM schedule_generations g JOIN channels c ON c.id=g.channel_id
                    JOIN schedule_entries e ON e.generation_id=g.id
                    WHERE g.status='active' AND g.schedule_date BETWEEN ? AND ?
                      AND e.programming_owner IN ({','.join('?' for _ in weekly)})
                ) SELECT slug,schedule_date,asset_id,MIN(lo),MAX(hi),programming_owner
                  FROM packages WHERE is_program=1 AND asset_id IS NOT NULL
                  GROUP BY slug,schedule_date,asset_id,package_id,programming_owner
                  ORDER BY slug,MIN(lo),asset_id""",
                (min(row[1] for row in occurrences).isoformat(), max(row[2] for row in occurrences).isoformat(), *sorted(weekly)),
            )]
        result = digest({
            "revision": PACING_REVISION,
            "timezone": str(self.builder.timezone),
            "occurrences": [(rule.slug, start, end) for rule, start, end in occurrences],
            "channels": channels, "iptv": [(slug, IPTVService(self.connection,self.config).fingerprint(slug)) for slug in channels],
            "settings": {key: self.config.data.get(key) for key in ("scheduling", "seasonal", "blocks", "announcements")},
            "catalog": catalog, "shadows": shadows, "tables": tables, "locked": locked, "fixed_weekly": fixed_weekly,
        })
        self.builder._network_dependency_cache = (token, scope, result)
        return result

    def _read(self, key):
        row = self.connection.execute(
            "SELECT * FROM holiday_network_plans WHERE plan_key=?", (key,),
        ).fetchone()
        return (dict(row), json.loads(row["plan_json"])) if row else (None, None)

    def _cutoffs(self, channels, anchor, previous, *, pending_only=False):
        now = datetime.now(self.builder.timezone)
        cutoffs = copy.deepcopy(previous.get("cutoffs", {})) if previous else {}
        if anchor != now.date():
            return cutoffs
        for channel in channels:
            generation = self.builder.active_generation(channel, anchor)
            if generation is None or generation["locked"]:
                continue
            if pending_only and previous:
                snapshot = self.connection.execute(
                    "SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?", (generation["id"],)).fetchone()
                holidays = json.loads(snapshot[0]).get("holiday_lineups", {}) if snapshot else {}
                if any(saved.get("network_plan_fingerprint") == previous["fingerprint"] for saved in holidays.values()):
                    continue
            rows = self.builder.entries(generation["id"])
            current = next((row for row in rows
                            if datetime.fromisoformat(row["starts_at"]) <= now
                            < datetime.fromisoformat(row["ends_at"])), None)
            if current is None:
                continue
            group = current["programming_block_id"]
            boundary = max(datetime.fromisoformat(row["ends_at"]) for row in rows
                           if row["id"] == current["id"] or
                           (group is not None and row["programming_block_id"] == group))
            cutoffs[channel] = {"date": anchor.isoformat(), "ends_at": boundary.isoformat()}
        return cutoffs

    def _reserve_fixed(self, shared, start, end, cutoffs):
        rows = self.connection.execute(
            """SELECT c.slug,g.id AS generation_id,g.schedule_date,g.locked,e.asset_id,e.starts_at,e.ends_at,
                      e.programming_block_id,e.programming_owner
               FROM schedule_generations g JOIN channels c ON c.id=g.channel_id
               JOIN schedule_entries e ON e.generation_id=g.id
               WHERE g.status='active' AND e.is_program=1 AND e.asset_id IS NOT NULL
                 AND g.schedule_date BETWEEN ? AND ? ORDER BY c.slug,e.starts_at""",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        groups = {}
        weekly = {window.slug for window in self.builder.rules.windows}
        for row in rows:
            cutoff = cutoffs.get(row["slug"], {})
            fixed_prefix = row["schedule_date"] == cutoff.get("date") and row["starts_at"] < cutoff["ends_at"]
            if not (row["locked"] or fixed_prefix or row["programming_owner"] in weekly):
                continue
            key = (row["slug"], row["schedule_date"], row["programming_block_id"], row["asset_id"])
            group = groups.setdefault(key, {"starts_at": row["starts_at"], "ends_at": row["ends_at"],
                                            "generation_id": row["generation_id"]})
            group["starts_at"] = min(group["starts_at"], row["starts_at"])
            group["ends_at"] = max(group["ends_at"], row["ends_at"])
        for (channel, day, block, asset_id), interval in groups.items():
            if block is not None:
                bounds = self.connection.execute(
                    "SELECT MIN(starts_at),MAX(ends_at) FROM schedule_entries WHERE generation_id=? AND programming_block_id=?",
                    (interval["generation_id"], block),
                ).fetchone()
                interval["starts_at"], interval["ends_at"] = bounds
            shared.add(channel, [asset_id],
                       datetime.fromisoformat(interval["starts_at"]).timestamp(),
                       datetime.fromisoformat(interval["ends_at"]).timestamp(), date.fromisoformat(day), fixed=True)

    def prepare(self, requested, *, cancelled=None):
        from retrotv.scheduling import ScheduleBuilder

        occurrences = self.occurrences(requested)
        if not occurrences:
            return None
        channels = self._participants()
        # Editing an annual window must not create another upgrade/reset.
        key = digest([(rule.slug, start.year) for rule, start, end in occurrences])
        with schedule_lock(self.config):
            self._check(cancelled)
            season_start = min(row[1] for row in occurrences)
            season_end = max(row[2] for row in occurrences)
            today = datetime.now(self.builder.timezone).date()
            anchor = max(season_start, min(requested, today))
            old_row, old = self._read(key)
            # Future daily generations share today's whole-season plan. A new
            # actual day reconciles missed airings against projected progress.
            if old and requested < today:
                anchor = date.fromisoformat(old["anchor_date"])
            fingerprint = digest([self._fingerprint(occurrences, channels), anchor])
            if old_row and old_row["revision"] == PACING_REVISION and old_row["input_fingerprint"] == fingerprint:
                cutoffs = self._cutoffs(channels, anchor, old, pending_only=True)
                if cutoffs == old.get("cutoffs", {}):
                    return old
            else:
                cutoffs = self._cutoffs(channels, anchor, old)
            plan = {
                "key": key, "revision": PACING_REVISION, "fingerprint": fingerprint,
                "dependency_fingerprint": self._fingerprint(occurrences, channels),
                "anchor_date": anchor.isoformat(),
                "rollout_start": old.get("rollout_start", old["anchor_date"]) if old else anchor.isoformat(),
                "occurrences": {rule.slug: [start.isoformat(), end.isoformat()]
                                for rule, start, end in occurrences},
                "channels": channels, "calendars": {},
            }
            plan["cutoffs"] = cutoffs
            shared = SharedAirings(
                [row[0] for row in self.connection.execute(
                    "SELECT id FROM assets WHERE media_type IN ('episode','short','movie')"
                )], self.builder.timezone,
            )
            self._reserve_fixed(shared, anchor, season_end, plan["cutoffs"])
            contexts = []
            for channel in channels:
                self._check(cancelled)
                builder = ScheduleBuilder(self.connection, self.config)
                preferences = builder.schedule_preferences(channel)
                channel_id = self.connection.execute("SELECT id FROM channels WHERE slug=?", (channel,)).fetchone()[0]
                state, _ = builder._recurring_state_before(
                    channel_id, channel, anchor, unique_weekends=bool(preferences["unique_weekends"]),
                )
                for rule, start, end in occurrences:
                    saved = state.setdefault("holiday_lineups", {}).setdefault(rule.slug, {})
                    reset_token = digest([rule.slug, start.year, PACING_REVISION])
                    prior = old.get("calendars", {}).get(channel, {}).get(rule.slug) if old else None
                    if prior is None:
                        # A newly overlapping holiday can change the component
                        # key. Recover the already established annual calendar.
                        for row in self.connection.execute(
                            "SELECT plan_json FROM holiday_network_plans ORDER BY updated_at DESC,plan_key"
                        ):
                            candidate = json.loads(row[0]).get("calendars", {}).get(channel, {}).get(rule.slug)
                            if candidate and candidate.get("network_reset_token") == reset_token:
                                prior = candidate
                                break
                    if prior:
                        progress = saved.get("progress", {}) if saved.get("network_reset_token") == reset_token else prior.get("progress", {})
                        history = saved.get("history", []) if saved.get("network_reset_token") == reset_token else prior.get("history", [])
                        saved.update(copy.deepcopy(prior))
                        saved["progress"], saved["history"] = progress, history
                    elif saved.get("network_revision") != PACING_REVISION:
                        saved.clear()  # One upgrade reset, isolated to seasonal state.
                        # The adapter must not reconstruct the very history the
                        # approved policy upgrade deliberately resets.
                        saved["pacing_revision"] = PACING_REVISION
                    for name in ("slots", "queues", "progress", "calendar"):
                        saved.setdefault(name, {})
                    saved.update(network_revision=PACING_REVISION, network_reset_token=reset_token)
                    saved.setdefault("network_rollout_start", plan["rollout_start"])
                existing = builder.active_generation(channel, anchor)
                prefix = builder._holiday_rollout_prefix(channel, anchor, existing, plan)
                builder._seed_holiday_prefix(state, prefix, existing, {
                    **plan, "calendars": {channel: state["holiday_lineups"]}}, channel)
                builder._holiday_network_collect = contexts
                builder._holiday_network_bounds = {rule.slug: (start, end) for rule, start, end in occurrences}
                builder._holiday_network_cutoff = plan["cutoffs"].get(channel)
                builder._holiday_network_cancelled = cancelled
                template = builder._recurring_template_kind(anchor, bool(preferences["unique_weekends"]))
                builder._holiday_recurring_plans(
                    channel, anchor, state, template,
                    builder._ordinary_recurring_clock_slots(channel, anchor),
                    rules=[row[0] for row in occurrences],
                )
                plan["calendars"][channel] = {
                    rule.slug: state["holiday_lineups"][rule.slug] for rule, _, _ in occurrences
                }

            # Reserve established assignments on every channel before filling
            # any new openings. This also makes incremental imports stable.
            for channel, holidays in plan["calendars"].items():
                for slug, saved in holidays.items():
                    context = next((entry for entry in contexts if entry["channel"] == channel and entry["rule"] == slug), None)
                    if context is None:
                        continue
                    arguments = context["arguments"]
                    catalog = {asset.asset_id: asset for pool in arguments["candidates"].values() for asset in pool}
                    for entries in saved.get("calendar", {}).values():
                        for item in entries:
                            if not item.get("target_date") or item["target_date"] < anchor.isoformat() or not item.get("daypart"):
                                continue
                            ids = package_ids(item)
                            if not all(asset in catalog for asset in ids):
                                continue
                            series = catalog[ids[0]].series
                            seen = saved.get("progress", {}).get(series, {}).get("seen_asset_ids", [])
                            if any(asset in seen for asset in ids):
                                continue
                            options = arguments["options"](series, item, date.fromisoformat(item["target_date"]))
                            if item.get("protected") or any(part == item["daypart"] and minute == item["slot"]
                                                            for part, minute, _ in options):
                                shared.reserve(channel, item)
            for rule, _, _ in occurrences:
                generators = []
                for context in sorted(
                    (entry for entry in contexts if entry["rule"] == rule.slug),
                    key=lambda entry: digest([key, entry["channel"]]),
                ):
                    arguments = context["arguments"]
                    arguments.update(variety=True, shared=shared, channel=context["channel"], cancelled=cancelled)
                    generators.append(calendar_assignments(**arguments))
                while generators:
                    remaining = []
                    for generator in generators:
                        self._check(cancelled)
                        try:
                            next(generator)
                            remaining.append(generator)
                        except StopIteration:
                            pass
                    generators = remaining
            for channel, holidays in plan["calendars"].items():
                for saved in holidays.values():
                    saved["network_plan_fingerprint"] = fingerprint
                    saved["network_plan_key"] = key
                    # Report unavoidable collisions on both participating
                    # channels, including an established earlier reservation.
                    for entries in saved.get("calendar", {}).values():
                        for item in entries:
                            if item.get("target_date"):
                                item["shared_overlaps"] = shared.conflicts(channel, item,
                                    date.fromisoformat(item["target_date"]), item["slot"], item["footprint_ms"])
            self._check(cancelled)
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                if digest([self._fingerprint(occurrences, self._participants(), force=True), anchor]) != fingerprint:
                    raise ProcessCancelled("Holiday inputs changed during planning; retry through readiness")
                now = utc_now()
                self.connection.execute(
                    """INSERT INTO holiday_network_plans(
                           plan_key,revision,input_fingerprint,plan_json,created_at,updated_at)
                       VALUES (?,?,?,?,?,?) ON CONFLICT(plan_key) DO UPDATE SET
                           revision=excluded.revision,input_fingerprint=excluded.input_fingerprint,
                           plan_json=excluded.plan_json,updated_at=excluded.updated_at""",
                    (key, PACING_REVISION, fingerprint, json.dumps(plan, sort_keys=True), now, now),
                )
                self.connection.commit()
                self.accept_schedule_writes()
            except Exception:
                self.connection.rollback()
                raise
            return plan
