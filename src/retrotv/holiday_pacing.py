"""Deterministic whole-season holiday planning, independent of the Guide horizon.

Only metadata is used here. The scheduler supplies compatible placement windows;
this module neither probes media nor writes to the database or source files.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import date, timedelta


PACING_REVISION = 1
PHASE_WEIGHTS = (0.2, 0.3, 0.5)


def phase_for(day: date, start: date, end: date) -> int:
    return min(2, max(0, (day - start).days * 3 // ((end - start).days + 1)))


def package_ids(item):
    return [int(value) for value in item.get("asset_ids", [item["asset_id"]])]


def prepare_calendar(saved, candidates, today, start, end, *, episode_key,
                     target_ms, slot_ms, pairing, content_only, options,
                     reservations, identity):
    """Reconcile a channel's calendar, preserving established future targets.

    options(series, package, day) returns (daypart, clock-minute, footprint-ms)
    alternatives. Reservations are shared by overlapping holidays in priority
    order. Percentages refer to program duration, not padded package duration.
    """
    catalog = defaultdict(dict)
    parts = defaultdict(set)
    for part, pool in candidates.items():
        for item in pool:
            catalog[item.series][item.asset_id] = item
            parts[item.asset_id].add(part)
    signature = [PACING_REVISION, start.isoformat(), end.isoformat(),
                 target_ms, slot_ms, pairing, content_only]
    replan = saved.get("pacing_signature") != signature
    saved["pacing_signature"] = signature
    saved["pacing_revision"] = PACING_REVISION
    calendar = saved.setdefault("calendar", {})
    history = saved.setdefault("history", [])
    progress = saved.setdefault("progress", {})
    day_load = defaultdict(int)
    part_load = defaultdict(int)
    occupied_series = set()
    phase_minutes = [0, 0, 0]
    fixed_count = 0
    last_date = {}
    raw_options = options
    option_cache = {}
    def options(series, item, day):
        if content_only:
            # Natural-boundary capacity uses the ends of current reservations.
            return raw_options(series, item, day)
        key = (series, tuple(item["eligible_dayparts"]), item["duration_ms"], day)
        if key not in option_cache:
            if len(option_cache) >= 256:
                option_cache.clear()
            option_cache[key] = raw_options(series, item, day)
        return option_cache[key]
    for item in history:
        if start.isoformat() <= item.get("date", "") <= end.isoformat():
            phase_minutes[phase_for(date.fromisoformat(item["date"]), start, end)] += item.get("duration_ms", 0)
            fixed_count += 1

    def fits(day, part, minute, footprint):
        lo = minute * 60_000
        return all(not (lo < hi and other_lo < lo + footprint)
                   for other_lo, hi in reservations.get((day.isoformat(), part), []))

    def reserve(series, item):
        nonlocal fixed_count
        key = (item["target_date"], item["daypart"])
        lo = item["slot"] * 60_000
        reservations.setdefault(key, []).append((lo, lo + item["footprint_ms"]))
        occupied_series.add((series, item["target_date"]))
        day_load[item["target_date"]] += item["duration_ms"]
        part_load[(series, item["daypart"])] += 1
        phase_minutes[phase_for(date.fromisoformat(item["target_date"]), start, end)] += item["duration_ms"]
        fixed_count += 1

    pending = defaultdict(list)
    kept = defaultdict(list)
    for series in sorted(catalog):
        items = catalog[series]
        row = progress.setdefault(series, {"last_asset_id": None, "seen_asset_ids": []})
        seen = {int(value) for value in row.get("seen_asset_ids", [])}
        saved.setdefault("completed", {})[series] = bool(items and set(items).issubset(seen))
        assigned = set()
        old_entries = calendar.get(series, [])
        cascade = not replan and any(old.get("target_date") and old["target_date"] < today.isoformat()
                                    and not any(asset in seen for asset in package_ids(old))
                                    for old in old_entries)
        for old in old_entries:
            ids = package_ids(old)
            if any(asset not in items or asset in seen or asset in assigned for asset in ids):
                continue
            allowed = set.intersection(*(parts[asset] for asset in ids))
            item = dict(old, asset_ids=ids, duration_ms=sum(items[asset].duration_ms for asset in ids),
                        eligible_dayparts=sorted(allowed))
            target = str(item.get("target_date") or "")
            if replan and target >= today.isoformat() and not item.get("protected"):
                continue
            if not cascade and target and target >= today.isoformat() and start.isoformat() <= target <= end.isoformat():
                day = date.fromisoformat(target)
                choices = options(series, item, day)
                choice = next((choice for choice in choices if choice[0] == item.get("daypart")
                               and choice[1] == item.get("slot", choice[1])
                               and fits(day, *choice)), None)
                if item.get("protected"):
                    choice = (item["daypart"], item["slot"], item["footprint_ms"])
                if choice and (series, target) not in occupied_series:
                    item.update(daypart=choice[0], slot=choice[1], footprint_ms=choice[2])
                    kept[series].append(item)
                    reserve(series, item)
                    assigned.update(ids)
                    continue
            # Missed/blocked targets get the first remaining opening, not a new
            # weighted target that could postpone them again on each refresh.
            item["target_date"] = ""
            item["overdue"] = True
            if target:
                item["not_before"] = max(target, today.isoformat())
            pending[series].append(item)
            assigned.update(ids)

        ordered = sorted((item for asset, item in items.items() if asset not in seen | assigned),
                         key=lambda item: episode_key(item.source_relative_path))
        while ordered:
            first = ordered.pop(0)
            group = [first]
            allowed = set(parts[first.asset_id])
            duration = first.duration_ms
            while pairing and duration < target_ms and ordered:
                following = ordered[0]
                common = allowed & parts[following.asset_id]
                if not common or duration + following.duration_ms > slot_ms:
                    break
                group.append(ordered.pop(0))
                allowed = common
                duration += following.duration_ms
            pending[series].append({
                "asset_id": first.asset_id, "asset_ids": [item.asset_id for item in group],
                "duration_ms": duration, "eligible_dayparts": sorted(allowed),
                "series_folder_name": first.series_folder_name, "target_date": "",
            })
        # Preserve natural sequence when assigning newly discovered packages.
        pending[series].sort(key=lambda item: episode_key(items[item["asset_id"]].source_relative_path))

    all_dates = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    for series, queue in pending.items():
        feasible = []
        blocked = False
        for item in queue:
            if blocked or not any(options(series, item, day) for day in all_dates if day >= today):
                kept[series].append(item)
                blocked = True
            else:
                feasible.append(item)
        pending[series] = feasible
    count = fixed_count + sum(len(queue) for queue in pending.values())
    total = sum(phase_minutes) + sum(item["duration_ms"] for queue in pending.values() for item in queue)
    budgets = [total * weight for weight in PHASE_WEIGHTS]
    batches = [[], [], []]
    queues = {series: list(queue) for series, queue in pending.items()}
    def tie(series):
        return hashlib.sha256(f"{identity}:{series}".encode()).hexdigest(), series
    for phase in range(3):
        while any(queues.values()):
            available = [(series, queue[0]) for series, queue in queues.items() if queue]
            deficit = budgets[phase] - phase_minutes[phase]
            if phase < 2:
                if count == 1 or (count == 2 and phase == 0):
                    break
                required = (count >= 3 and phase == 0 and not batches[0]
                            and phase_minutes[0] == 0)
                if not required and (deficit <= 0 or min(abs(deficit - item["duration_ms"])
                                                        for _, item in available) >= abs(deficit)):
                    break
            series, item = min(available, key=lambda pair: (
                abs(deficit - pair[1]["duration_ms"]), tie(pair[0])))
            queues[series].pop(0)
            batches[phase].append((series, item))
            phase_minutes[phase] += item["duration_ms"]
            if count == 2 and phase == 1:
                break

    # Assign batches in temporal order; packages in each series must also stay
    # before/after any already-established neighboring package.
    remaining_by_series = Counter(series for batch in batches for series, _ in batch)
    for phase, batch in enumerate(batches):
        phase_dates = [day for day in all_dates if phase_for(day, start, end) == phase]
        for index, (series, item) in enumerate(batch):
            remaining_by_series[series] -= 1
            ideal_index = (round((index + 1) * len(phase_dates) / len(batch) - 1)
                           if phase == 2 or count <= 2 else
                           round((index + .5) * len(phase_dates) / len(batch) - .5))
            ideal = phase_dates[max(0, ideal_index)] if phase_dates else end
            lower = max(today, start, last_date.get(series, start - timedelta(days=1)) + timedelta(days=1))
            if item.get("not_before"):
                lower = max(lower, date.fromisoformat(item["not_before"]))
            key = episode_key(catalog[series][item["asset_id"]].source_relative_path)
            upper = end
            for fixed in kept[series]:
                if not fixed.get("target_date"):
                    continue
                fixed_key = episode_key(catalog[series][fixed["asset_id"]].source_relative_path)
                fixed_day = date.fromisoformat(fixed["target_date"])
                if fixed_key < key:
                    lower = max(lower, fixed_day + timedelta(days=1))
                elif fixed_key > key:
                    upper = min(upper, fixed_day - timedelta(days=1))
            choices = []
            for day in all_dates:
                if not lower <= day <= upper or (series, day.isoformat()) in occupied_series:
                    continue
                for part, minute, footprint in options(series, item, day):
                    if fits(day, part, minute, footprint):
                        score = ((day - lower).days if item.get("overdue") else
                                 abs(phase_for(day, start, end) - phase),
                                 0 if item.get("overdue") else abs((day - ideal).days),
                                 day_load[day.isoformat()], part_load[(series, part)],
                                 day, part, minute)
                        choices.append((score, day, part, minute, footprint))
            if choices:
                # A dense series cannot put half its episodes in the last
                # third when that third has fewer eligible dates. Keep room
                # for the remaining distinct episodes before chasing ratios.
                feasible_dates = sorted({choice[1] for choice in choices})
                leave = min(remaining_by_series[series], len(feasible_dates) - 1)
                latest = feasible_dates[len(feasible_dates) - leave - 1]
                choices = [choice for choice in choices if choice[1] <= latest]
                _, day, part, minute, footprint = min(choices)
                item.update(target_date=day.isoformat(), daypart=part, slot=minute,
                            footprint_ms=footprint)
                reserve(series, item)
                last_date[series] = day
                item.pop("overdue", None)
                item.pop("not_before", None)
            else:
                # Do not allow a later episode to overtake an unplaceable one.
                last_date[series] = end
            kept[series].append(item)
    saved["calendar"] = {series: sorted(entries, key=lambda item: (
        item.get("target_date") or "9999", episode_key(catalog[series][item["asset_id"]].source_relative_path)))
        for series, entries in kept.items()}
    actual = [0, 0, 0]
    for item in history:
        if start.isoformat() <= item.get("date", "") <= end.isoformat():
            actual[phase_for(date.fromisoformat(item["date"]), start, end)] += item.get("duration_ms", 0)
    for entries in saved["calendar"].values():
        for item in entries:
            if item.get("target_date"):
                actual[phase_for(date.fromisoformat(item["target_date"]), start, end)] += item["duration_ms"]
    saved["pacing"] = {"policy": "end_ramp", "basis": "program_minutes",
                       "start": start.isoformat(), "end": end.isoformat(),
                       "weights": list(PHASE_WEIGHTS),
                       "planned_minutes_by_third": [round(value / 60_000, 2) for value in actual]}


def due_package(overlay, series, part, day):
    seen = set(overlay["saved"].get("progress", {}).get(series, {}).get("seen_asset_ids", []))
    return next((item for item in overlay["saved"].get("calendar", {}).get(series, [])
                 if item.get("daypart") == part and item.get("target_date")
                 and item["target_date"] <= day.isoformat()
                 and not any(asset in seen for asset in package_ids(item))), None)
