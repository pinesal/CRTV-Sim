import random
import unittest
from collections import Counter
from datetime import date, datetime, timedelta
from unittest.mock import patch

import test_scheduling as fixture
from retrotv.advertising import AdvertisingUsage, commercial_pack, prune_advertising_usage
from retrotv.db import apply_migrations
from retrotv.process_control import ProcessCancelled
from retrotv.scheduling import Candidate, ScheduleBuilder


def clip(identity, seconds, *, holiday=False, media_type="commercial", weight=1):
    return Candidate(identity, f"Clip {identity}", f"Clip {identity}", media_type,
                     round(seconds * 1000), f"shared/all-day/commercials/{identity}.mp4",
                     collection_type="holiday" if holiday else None,
                     collection_slug="christmas" if holiday else None, weight=weight)


class CommercialPackingTests(unittest.TestCase):
    starts = datetime.fromisoformat("2026-12-08T20:00:00-08:00")

    def pack(self, pool, *, seed=1, seconds=90, maximum=6, holiday_slots=4,
             last_used=None, usage=None, minimum=2):
        return commercial_pack(pool, random.Random(seed), self.starts,
                               last_used or {}, round(seconds * 1000), maximum,
                               holiday_slots, 43200, usage=usage, preferred_minimum=minimum)

    def test_all_fitting_lengths_get_anchor_opportunities(self):
        pool = [clip(group * 10 + n, length) for group, length in enumerate((15, 30, 60, 90))
                for n in range(4)]
        anchors = Counter()
        sizes = set()
        for seed in range(400):
            pack = self.pack(pool, seed=seed)
            self.assertLessEqual(sum(c.duration_ms for c in pack), 90000)
            self.assertLessEqual(len(pack), 6)
            self.assertEqual(len({c.asset_id for c in pack}), len(pack))
            anchors[pack[0].duration_ms] += 1
            sizes.add(len(pack))
        self.assertEqual(set(anchors), {15000, 30000, 60000, 90000})
        self.assertTrue(all(count >= 60 for count in anchors.values()), anchors)
        self.assertIn(1, sizes)
        self.assertGreater(len(sizes), 2)

    def test_long_anchor_is_not_displaced_by_shorter_perfect_fit(self):
        pool = [clip(1, 89.5), *[clip(i, 15) for i in range(2, 10)]]
        packs = [self.pack(pool, seed=seed) for seed in range(100)]
        self.assertTrue(any([c.asset_id for c in p] == [1] for p in packs))

    def test_millisecond_budget_and_count_zero(self):
        pool = [clip(1, 30.001), clip(2, 30)]
        self.assertEqual([c.asset_id for c in self.pack(pool, seconds=30)], [2])
        self.assertEqual(self.pack(pool, maximum=0), [])
        self.assertEqual(self.pack(pool, seconds=0), [])

    def test_cooldowns_relax_only_when_no_fitting_alternative_remains(self):
        a, b = clip(1, 30), clip(2, 30)
        self.assertEqual([c.asset_id for c in self.pack([a, b], seconds=30,
                         last_used={1: self.starts})], [2])
        self.assertEqual([c.asset_id for c in self.pack([a], last_used={1: self.starts})], [1])
        promo = clip(3, 30, media_type="promo")
        self.assertEqual(self.pack([promo], last_used={3: self.starts}), [promo])
        self.assertIsNone(ScheduleBuilder._pick_interstitial(
            [promo], random.Random(1), self.starts, {3: self.starts}, 43200))

    def test_holiday_weights_and_caps_survive_variety(self):
        pool = [clip(1, 30), clip(2, 30, holiday=True, weight=6)]
        holiday = sum(self.pack(pool, seed=seed, maximum=1)[0].asset_id == 2
                      for seed in range(400))
        self.assertGreater(holiday, 300)
        for limit in (0, 1, 2):
            pack = self.pack([clip(i, 15, holiday=True) for i in range(1, 8)], holiday_slots=limit)
            self.assertLessEqual(len(pack), limit)

    def test_repeatable_without_changing_history_or_candidates(self):
        pool = [clip(i, 10 + i) for i in range(1, 30)]
        recent = {1: self.starts}
        a = self.pack(pool, seed=42, last_used=recent)
        b = self.pack(list(reversed(pool)), seed=42, last_used=recent)
        self.assertEqual(a, b)
        self.assertEqual(recent, {1: self.starts})
        self.assertEqual(len(pool), 29)

    def test_shadow_candidates_share_the_underlying_asset_identity(self):
        a = clip(1, 30)
        result = self.pack([a, a, clip(2, 30)], seconds=90)
        self.assertEqual(len(result), 2)
        self.assertEqual({c.asset_id for c in result}, {1, 2})


class AdvertisingHistoryTests(unittest.TestCase):
    setUp = fixture.SchedulingTests.setUp
    tearDown = fixture.SchedulingTests.tearDown
    add_asset = fixture.SchedulingTests.add_asset

    def catalog(self, count=20):
        self.add_asset(1, media_type="episode", daypart="all-day", duration=1380, series="Show")
        for identity in range(10, 10 + count):
            self.add_asset(identity, media_type="commercial", daypart="all-day",
                           duration=30 if identity % 2 else 60)
        self.builder = ScheduleBuilder(self.connection, self.config)
        self.channel = self.builder.ensure_channel("fox")

    def publish(self, day, token=None):
        return self.builder.generate_day("fox", day, reroll_token=token)

    def test_activation_restart_reroll_and_future_dates_do_not_double_count(self):
        self.catalog()
        day = date(2026, 7, 27)
        first = self.publish(day)
        self.publish(day + timedelta(days=2))
        before = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.assertEqual(sum(before.counts.values()), len([
            r for r in self.builder.entries(first.generation_id) if r['entry_type'] == 'commercial']))
        self.assertEqual(sum(AdvertisingUsage(self.connection, self.channel, day).counts.values()), 0)
        second = self.publish(day, "different")
        after = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.assertEqual(sum(after.counts.values()), len([
            r for r in self.builder.entries(second.generation_id) if r['entry_type'] == 'commercial']))
        self.assertEqual(self.connection.execute(
            "SELECT generation_id FROM advertising_usage_days WHERE channel_id=? AND schedule_date=?",
            (self.channel, day.isoformat())).fetchone()[0], second.generation_id)
        self.assertTrue(ScheduleBuilder(self.connection, self.config).generation_is_current("fox", day))

    def test_previous_day_and_daypart_weights_and_channel_isolation(self):
        self.catalog(2)
        day = date(2026, 7, 27)
        self.publish(day)
        usage = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        item = clip(10, 60)
        used_part = next(part for part, identity in usage.counts if identity == 10)
        usage.daypart = used_part
        count = usage.counts[(used_part, 10)]
        self.assertAlmostEqual(usage.weight(item), 0.25 / (1 + count))
        usage.daypart = "custom-unused-daypart"
        self.assertEqual(usage.weight(item), 1)
        other = self.builder.ensure_channel("pbs")
        self.assertEqual(sum(AdvertisingUsage(self.connection, other, day + timedelta(days=1)).counts.values()), 0)

    def test_backfill_and_housekeeping_preserve_recent_history(self):
        self.catalog(3)
        day = date(2026, 7, 27)
        first = self.publish(day)
        expected = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.connection.execute("DELETE FROM advertising_usage_days")
        self.connection.commit()
        backfill = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.assertEqual(backfill.counts, expected.counts)
        self.assertTrue(backfill.backfills)
        prune_advertising_usage(self.connection, day + timedelta(days=1))
        self.connection.execute("DELETE FROM schedule_generations WHERE id=?", (first.generation_id,))
        self.connection.commit()
        retained = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.assertEqual(retained.counts, expected.counts)
        prune_advertising_usage(self.connection, day + timedelta(days=8))
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM advertising_usage_days").fetchone()[0], 0)

    def test_cancelled_activation_does_not_change_published_usage(self):
        self.catalog(3)
        day = date(2026, 7, 27)
        self.publish(day)
        before = [tuple(r) for r in self.connection.execute("SELECT * FROM advertising_daily_usage")]
        cancel = False
        original = self.builder._persist_announcement_opportunities
        def stop_after_build(*args):
            nonlocal cancel
            original(*args)
            cancel = True
        with patch.object(self.builder, "_persist_announcement_opportunities", side_effect=stop_after_build):
            with self.assertRaises(ProcessCancelled):
                self.builder.generate_day("fox", day, cancelled=lambda: cancel)
        self.assertEqual([tuple(r) for r in self.connection.execute("SELECT * FROM advertising_daily_usage")], before)

    def test_rejected_schedule_does_not_replace_ledger(self):
        self.catalog(3)
        day = date(2026, 7, 27)
        first = self.publish(day)
        before = [tuple(r) for r in self.connection.execute("SELECT * FROM advertising_daily_usage")]
        with patch.object(self.builder, "_validate_items", return_value=["Rejected fixture"]):
            rejected = self.publish(day, "rejected")
        self.assertEqual(rejected.validation_status, "invalid")
        self.assertEqual(self.builder.active_generation("fox", day)['id'], first.generation_id)
        self.assertEqual([tuple(r) for r in self.connection.execute("SELECT * FROM advertising_daily_usage")], before)

    def test_upgrade_preserves_existing_entries_and_backfills_without_rewriting_them(self):
        self.catalog(3)
        day = date(2026, 7, 27)
        generation = self.publish(day)
        entries = [dict(r) for r in self.builder.entries(generation.generation_id)]
        self.connection.execute("DROP TABLE advertising_daily_usage")
        self.connection.execute("DROP TABLE advertising_usage_days")
        self.connection.execute("ALTER TABLE schedule_generations DROP COLUMN advertising_input_fingerprint")
        self.connection.execute("DELETE FROM schema_migrations WHERE migration_name='044_advertising_variety.sql'")
        self.connection.commit()
        self.assertEqual(apply_migrations(self.connection, self.project / "migrations"),
                         ["044_advertising_variety.sql"])
        self.assertEqual([dict(r) for r in self.builder.entries(generation.generation_id)], entries)
        usage = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.assertTrue(usage.counts)
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM advertising_daily_usage").fetchone()[0], 0)

    def test_promos_used_as_filler_are_in_published_usage(self):
        self.catalog(1)
        self.config.data['scheduling'].update(commercials_per_break_max=0, midroll_enabled=False)
        self.add_asset(11, media_type='promo', daypart='all-day', duration=30)
        self.builder = ScheduleBuilder(self.connection, self.config)
        day = date(2026, 7, 27)
        generation = self.publish(day)
        inserted = sum(r['entry_type']=='promo' for r in self.builder.entries(generation.generation_id))
        self.assertGreater(inserted, 0)
        usage = AdvertisingUsage(self.connection, self.channel, day + timedelta(days=1))
        self.assertEqual(sum(n for (_, identity), n in usage.counts.items() if identity == 11), inserted)

    def test_optional_bumpers_cannot_exclude_a_pod_length_commercial(self):
        self.catalog(1)
        self.builder.commercial_min = 2
        self.builder.commercial_max = 6
        long = clip(10, 90)
        short = [clip(i, 15) for i in range(11, 17)]
        bumper = clip(100, 10, media_type="bumper")
        starts = datetime(2026, 7, 27, 20, tzinfo=self.builder.timezone)
        pods = [self.builder._propose_midroll([bumper], [long, *short], 90000, None,
                 random.Random(seed), starts, {}, set()) for seed in range(100)]
        self.assertTrue(any([c.asset_id for c in p] == [10] for p in pods))
        self.assertTrue(all(sum(c.duration_ms for c in p) <= 90000 for p in pods))

    def test_changed_predecessor_invalidates_following_unlocked_date_only(self):
        self.catalog()
        day = date(2026, 7, 27)
        self.publish(day)
        following = self.publish(day + timedelta(days=1))
        self.assertTrue(self.builder.generation_is_current("fox", day + timedelta(days=1)))
        self.publish(day, "replacement")
        self.assertFalse(self.builder.generation_is_current("fox", day + timedelta(days=1)))
        self.connection.execute("UPDATE schedule_generations SET locked=1 WHERE id=?",
                                (following.generation_id,))
        self.connection.commit()
        self.assertTrue(self.builder.generation_is_current("fox", day + timedelta(days=1)))

    def test_last_use_uses_actual_time_across_repeated_dst_hour(self):
        self.catalog(1)
        generation = self.connection.execute("""INSERT INTO schedule_generations(
            channel_id,schedule_date,seed,configuration_fingerprint,status,validation_status,generated_at)
            VALUES (?,'2026-11-01','test','test','active','valid',?)""", (self.channel, self.now)).lastrowid
        for n, (start, end) in enumerate([
            ('2026-11-01T01:30:00-07:00', '2026-11-01T01:31:00-07:00'),
            ('2026-11-01T01:20:00-08:00', '2026-11-01T01:21:00-08:00'),
        ]):
            self.connection.execute("""INSERT INTO schedule_entries(
                generation_id,channel_id,asset_id,starts_at,ends_at,media_start_ms,media_end_ms,
                entry_type,title,daypart_slug,sequence_position,is_program)
                VALUES (?,?,10,?,?,0,60000,'commercial','Ad','night',?,0)""",
                (generation, self.channel, start, end, n))
        rows = AdvertisingUsage.generation_rows(self.connection, generation)
        self.assertEqual(datetime.fromisoformat(rows[0]['last_ends_at']),
                         datetime.fromisoformat('2026-11-01T09:21:00+00:00'))


if __name__ == "__main__":
    unittest.main()
