"""Non-program gaps must use supporting media before continuity."""
import random
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import test_scheduling as fixture
from retrotv.scheduling import Candidate, ScheduleBuilder


class SupportingGapTests(unittest.TestCase):
    setUp = fixture.SchedulingTests.setUp
    tearDown = fixture.SchedulingTests.tearDown

    @staticmethod
    def candidate(asset_id, media_type, seconds, **kwargs):
        return Candidate(
            asset_id=asset_id, title=f"Media {asset_id}", series=f"Media {asset_id}",
            media_type=media_type, duration_ms=round(seconds * 1000),
            source_relative_path=f"shared/all-day/{media_type}s/{asset_id}.mp4",
            **kwargs,
        )

    def fill(self, seconds, *, commercials=(), filler=(), holiday_max=None,
             graphic=None, last_used=None, last_graphic_at=None, starts=None,
             items=None):
        builder = ScheduleBuilder(self.connection, self.config)
        starts = starts or datetime(2026, 12, 4, 12, tzinfo=builder.timezone)
        boundary = starts + timedelta(seconds=seconds)
        items = [] if items is None else items
        first = len(items)
        context = builder.rules.context("fox", starts)
        with patch("retrotv.scheduling.GraphicsService.select_asset", return_value=graphic):
            cursor, graphic_at = builder._fill_supporting_gap(
                items, "fox", starts, boundary, "afternoon", context,
                list(commercials), list(filler), holiday_max,
                {} if last_used is None else last_used,
                last_graphic_at, random.Random(7),
            )
        self.assertEqual(cursor, boundary)
        expected_start = starts
        for item in items[first:]:
            self.assertEqual(item.starts_at, expected_start)
            self.assertGreater(item.ends_at, item.starts_at)
            self.assertLessEqual(item.ends_at, boundary)
            self.assertFalse(item.is_program)
            self.assertIsNone(item.programming_block_id)
            self.assertIsNone(item.sequence_group)
            expected_start = item.ends_at
        self.assertEqual(expected_start, boundary)
        return items, graphic_at

    def test_half_hour_wait_uses_capped_ads_then_filler_without_color_bars(self):
        ads = [self.candidate(i, "commercial", 30) for i in range(1, 5)]
        filler = self.candidate(10, "filler", 1770)
        items, _ = self.fill(1800, commercials=ads, filler=[filler])
        self.assertEqual([item.entry_type for item in items], ["commercial", "filler"])
        self.assertEqual(items[-1].asset_id, 10)

    def test_oversized_filler_leaves_exact_residue_for_graphic(self):
        items, _ = self.fill(
            60.001, commercials=[self.candidate(1, "commercial", 30)],
            filler=[self.candidate(2, "filler", 30.002)], graphic={"id": 42},
        )
        self.assertEqual([item.entry_type for item in items],
                         ["commercial", "graphic_interstitial"])
        self.assertEqual(items[-1].graphic_asset_id, 42)
        self.assertAlmostEqual((items[-1].ends_at - items[-1].starts_at).total_seconds(), 30.001)

    def test_continuity_is_used_only_for_unfillable_residue(self):
        items, _ = self.fill(
            60, commercials=[self.candidate(1, "commercial", 30)],
            filler=[self.candidate(2, "filler", 31)],
        )
        self.assertEqual([item.entry_type for item in items], ["commercial", "continuity"])
        self.assertEqual((items[-1].ends_at - items[-1].starts_at).total_seconds(), 30)

    def test_short_empty_and_exact_fit_gaps_do_not_overrun(self):
        for seconds, expected in ((0, []), (0.5, ["continuity"]), (30, ["filler"])):
            with self.subTest(seconds=seconds):
                items, _ = self.fill(seconds, filler=[self.candidate(1, "filler", 30)])
                self.assertEqual([item.entry_type for item in items], expected)

    def test_holiday_ad_limit_is_shared_by_pod_and_filler_promos(self):
        holiday = {"collection_type": "holiday", "collection_slug": "christmas"}
        ad = self.candidate(1, "commercial", 30, **holiday)
        promo = self.candidate(2, "promo", 30, **holiday)
        for maximum, expected in ((0, ["continuity"]), (1, ["commercial", "continuity"]),
                                  (2, ["commercial", "promo"])):
            with self.subTest(maximum=maximum):
                items, _ = self.fill(60, commercials=[ad], filler=[promo], holiday_max=maximum)
                self.assertEqual([item.entry_type for item in items], expected)

    def test_recent_media_yields_to_available_alternatives(self):
        starts = datetime.fromisoformat("2026-12-04T12:00:00-08:00")
        last_used = {1: starts, 3: starts}
        items, _ = self.fill(
            60, starts=starts, last_used=last_used,
            commercials=[self.candidate(1, "commercial", 30),
                         self.candidate(2, "commercial", 30)],
            filler=[self.candidate(3, "filler", 30), self.candidate(4, "filler", 30)],
        )
        self.assertEqual([item.asset_id for item in items], [2, 4])
        self.assertIn(2, last_used)
        self.assertIn(4, last_used)

    def test_graphic_cooldown_does_not_force_color_bars(self):
        starts = datetime.fromisoformat("2026-12-04T12:00:00-08:00")
        items, graphic_at = self.fill(
            1800, starts=starts, last_graphic_at=starts - timedelta(seconds=10),
            graphic={"id": 42},
        )
        self.assertEqual([item.entry_type for item in items], ["graphic_interstitial"])
        self.assertEqual(graphic_at, starts)

    def test_consecutive_gaps_keep_capped_pods_and_continuous_timeline(self):
        ad = self.candidate(1, "commercial", 30)
        filler = self.candidate(2, "filler", 30)
        last_used = {}
        first, _ = self.fill(60, commercials=[ad], filler=[filler], last_used=last_used)
        items, _ = self.fill(
            60, starts=first[-1].ends_at, items=first, last_used=last_used,
            commercials=[ad], filler=[filler],
        )
        self.assertEqual([item.entry_type for item in items],
                         ["commercial", "filler", "commercial", "filler"])


if __name__ == "__main__":
    unittest.main()
