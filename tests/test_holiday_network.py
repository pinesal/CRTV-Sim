"""Whole-season coordination uses temporary catalogs, never real media."""
import copy
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from unittest.mock import patch

import test_scheduling as fixture
from retrotv.holiday_network import HolidayNetworkPlanner, SharedAirings
from retrotv.db import connect_database
from retrotv.holiday_pacing import PACING_REVISION, calendar_assignments, package_ids
from retrotv.process_control import ProcessCancelled
from retrotv.scheduling import ScheduleBuilder


class NetworkHolidayTests(unittest.TestCase):
    setUp = fixture.SchedulingTests.setUp
    tearDown = fixture.SchedulingTests.tearDown
    add_asset = fixture.SchedulingTests.add_asset

    def library(self, channels=("fox", "pbs", "hbo", "nick"), count=8):
        self.config.data["seasonal"] = {"holidays": {"christmas": {
            "start": "12-01", "end": "12-25", "mode": "replace", "priority": 200,
            "shared_movie_channels": ["*"],
        }}}
        for index, channel in enumerate(channels, 1):
            self.add_asset(index, media_type="episode", duration=1380, series="Regular",
                           channel=channel, daypart="all-day")
            builder = ScheduleBuilder(self.connection, self.config)
            builder.ensure_channel(channel)
            builder.update_schedule_preferences(channel, recurring_enabled=index % 2 == 0,
                                                unique_weekends=False)
        for index in range(count):
            self.add_asset(100 + index, media_type="movie", duration=(90 + index % 3 * 5) * 60,
                           series=f"Movie {index}", channel=None, daypart="all-day",
                           collection_type="holiday", collection_slug="christmas")
        return channels

    def plan(self):
        return HolidayNetworkPlanner(ScheduleBuilder(self.connection, self.config)).prepare(date(2026, 12, 1))

    @staticmethod
    def airings(plan):
        return [(channel, series, item) for channel, holidays in plan["calendars"].items()
                for saved in holidays.values() for series, entries in saved["calendar"].items()
                for item in entries if item.get("target_date")]

    def test_identical_shared_movie_pools_have_distinct_nonoverlapping_lineups(self):
        channels = self.library()
        plan = self.plan()
        rows = self.airings(plan)
        self.assertEqual(len(rows), len(channels) * 8)
        signatures = []
        for channel in channels:
            signatures.append(sorted((item["asset_id"], item["target_date"], item["slot"])
                                     for owner, _, item in rows if owner == channel))
        self.assertEqual(len({json.dumps(value) for value in signatures}), len(channels))
        registry = SharedAirings(range(100, 108), ScheduleBuilder(self.connection, self.config).timezone)
        for channel, _, item in rows:
            day = date.fromisoformat(item["target_date"])
            self.assertEqual(registry.score(channel, item, day, item["slot"], item["footprint_ms"])[0], 0)
            self.assertFalse(item.get("shared_overlaps"))
            registry.reserve(channel, item)
        for saved in (plan["calendars"][channel]["christmas"] for channel in channels):
            self.assertTrue(all(value > 0 for value in saved["pacing"]["planned_minutes_by_third"]))

    def test_daily_generation_order_restart_and_reroll_do_not_choose_calendars(self):
        channels = self.library(count=3)
        original = self.plan()
        for channel in reversed(channels):
            builder = ScheduleBuilder(self.connection, self.config)
            result = builder.generate_day(channel, date(2026, 12, 1))
            self.assertEqual(result.validation_status, "valid", result.validation_detail)
        self.assertEqual(self.plan(), original)
        ScheduleBuilder(self.connection, self.config).reroll_day("fox", date(2026, 12, 2), reroll_token="another")
        self.assertEqual(self.plan(), original)
        # Rebuild from exactly the same catalog with no remembered plan.
        self.connection.execute("DELETE FROM recurring_lineup_snapshots")
        self.connection.execute("DELETE FROM schedule_generations")
        self.connection.execute("DELETE FROM holiday_network_plans")
        self.connection.commit()
        self.assertEqual(self.plan()["calendars"], original["calendars"])

    def test_addition_keeps_existing_assignments_and_updates_other_channels(self):
        self.library(count=3)
        original = self.plan()
        builder = ScheduleBuilder(self.connection, self.config)
        builder.generate_day("fox", date(2026, 12, 1))
        self.add_asset(200, media_type="movie", duration=5400, series="New movie", channel=None,
                       daypart="all-day", collection_type="holiday", collection_slug="christmas")
        replacement = self.plan()
        self.assertNotEqual(original["fingerprint"], replacement["fingerprint"])
        for channel in original["channels"]:
            for series, entries in original["calendars"][channel]["christmas"]["calendar"].items():
                self.assertEqual(entries, replacement["calendars"][channel]["christmas"]["calendar"][series])
        self.assertFalse(ScheduleBuilder(self.connection, self.config).generation_is_current("fox", date(2026, 12, 1)))

    def test_failed_or_cancelled_replacement_preserves_published_plan(self):
        self.library(count=2)
        self.plan()
        previous = tuple(self.connection.execute("SELECT * FROM holiday_network_plans").fetchone())
        self.add_asset(200, media_type="movie", duration=5400, series="New movie", channel=None,
                       daypart="all-day", collection_type="holiday", collection_slug="christmas")
        original = calendar_assignments
        def cancelled_during_planning(*args, **kwargs):
            yield from original(*args, **kwargs)
            raise ProcessCancelled("Fixture cancellation")
        with patch("retrotv.holiday_network.calendar_assignments", cancelled_during_planning):
            with self.assertRaises(ProcessCancelled):
                self.plan()
        self.assertEqual(tuple(self.connection.execute("SELECT * FROM holiday_network_plans").fetchone()), previous)

    def test_concurrent_requests_publish_one_compatible_plan(self):
        self.library(count=3)
        def generate(channel):
            with connect_database(self.config.database_path) as connection:
                builder = ScheduleBuilder(connection, self.config)
                result = builder.generate_day(channel, date(2026,12,1))
                return result.validation_status, HolidayNetworkPlanner(builder).prepare(date(2026,12,1))["fingerprint"]
        with ThreadPoolExecutor(max_workers=3) as executor:
            results = list(executor.map(generate, ("hbo", "pbs", "fox")))
        self.assertEqual({status for status, _ in results}, {"valid"})
        self.assertEqual(len({fingerprint for _, fingerprint in results}), 1)
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM holiday_network_plans").fetchone()[0], 1)

    def test_shared_episode_shadows_and_shorts_keep_physical_identity_and_order(self):
        self.library(count=4)
        self.connection.execute("UPDATE assets SET media_type='episode',series_title='Shared show' WHERE id BETWEEN 100 AND 103")
        # A shadow to a shared episode in a second scope has another logical
        # name but must not add a second seasonal airing of that file.
        self.connection.execute('''INSERT INTO shadow_files(shadow_relative_path,target_asset_id,target_relative_path,
            media_type,channel_slug,daypart_slug,collection_type,collection_slug,holiday_slug,series_title,
            file_size,modified_ns,status,first_seen_at,last_seen_at)
            VALUES ('fox/specials/holidays/christmas/evening/episodes/Renamed/100.mp4.shadow',100,
                'shared/specials/holidays/christmas/episodes/100.mp4','episode','fox','evening',
                'holiday','christmas','christmas','Renamed',1,1,'ready',?,?)''', (self.now,self.now))
        self.connection.execute("INSERT INTO shadow_eligibility(shadow_id,channel_slug,daypart_slug,eligibility_source) VALUES (1,'fox','evening','test')")
        self.add_asset(200, media_type="short", duration=240, series="Shorts", channel=None,
                       daypart="all-day", collection_type="holiday", collection_slug="christmas")
        self.add_asset(201, media_type="short", duration=240, series="Shorts", channel=None,
                       daypart="all-day", collection_type="holiday", collection_slug="christmas")
        self.connection.commit()
        plan = self.plan()
        for holidays in plan["calendars"].values():
            entries = [item for entries in holidays["christmas"]["calendar"].values() for item in entries]
            ordered = sorted(entries, key=lambda item: (item.get("target_date", "9999"), item.get("slot", 0)))
            episodes = [asset for item in ordered for asset in package_ids(item) if 100 <= asset <= 103]
            self.assertEqual(episodes, [100,101,102,103])
            self.assertEqual(sum(asset == 100 for item in entries for asset in package_ids(item)), 1)
            self.assertTrue(any(package_ids(item) == [200,201] for item in entries))

    def test_shared_identity_uses_asset_and_full_package_across_midnight(self):
        registry = SharedAirings([100], ScheduleBuilder(self.connection, self.config).timezone)
        item = {"asset_id": 100, "target_date": "2026-12-01", "slot": 23 * 60,
                "footprint_ms": 2 * 60 * 60_000}
        registry.reserve("fox", item)
        self.assertEqual(registry.score("pbs", item, date(2026, 12, 2), 30, 30 * 60_000)[0], 1)
        self.assertEqual(registry.score("pbs", {"asset_id": 101}, date(2026, 12, 2), 30, 30 * 60_000)[0], 0)
        self.assertEqual(registry.score("pbs", item, date(2026, 12, 2), 60, 30 * 60_000)[0], 0)

    def test_unavoidable_overlap_is_reported_without_dropping_channels(self):
        channels = self.library(count=1)
        self.config.data["seasonal"]["holidays"]["christmas"].update(start="12-01", end="12-01")
        self.config.data["scheduling"]["dayparts"] = [
            {"slug": "morning", "start": "06:00", "end": "08:00", "boundary_policy": "must_fit"},
            {"slug": "other", "start": "08:00", "end": "06:00", "boundary_policy": "must_fit"}]
        self.connection.execute("UPDATE asset_media_info SET duration_seconds=110*60 WHERE asset_id=100")
        self.connection.execute("UPDATE assets SET daypart_slug='morning' WHERE id=100")
        self.connection.execute("UPDATE asset_eligibility SET daypart_slug='morning' WHERE asset_id=100")
        self.connection.commit()
        rows = self.airings(self.plan())
        self.assertEqual(len(rows), len(channels))
        self.assertTrue(any(item.get("shared_overlaps") for _, _, item in rows))
        self.assertTrue(all(item["slot"] == 360 for _, _, item in rows))

    def test_today_rollout_keeps_complete_prefix_and_resets_only_holiday_progress(self):
        self.library(channels=("fox",), count=1)
        builder = ScheduleBuilder(self.connection, self.config)
        builder.update_schedule_preferences("fox", recurring_enabled=True, unique_weekends=False)
        previous = builder.generate_day("fox", date(2026, 11, 30))
        original = builder.generate_day("fox", date(2026, 12, 1))
        rows = builder.entries(original.generation_id)
        for result in (previous, original):
            state = json.loads(self.connection.execute(
                "SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?", (result.generation_id,)).fetchone()[0])
            state["weekly_lineups"] = {"unchanged": {"progress": {"weekly": 42}}}
            state.setdefault("holiday_lineups", {})["christmas"] = {
                "progress": {"Movie 0": {"last_asset_id": 100, "seen_asset_ids": [100]}},
                "completed": {"Movie 0": True}, "slots": {}, "queues": {}, "calendar": {},
            }
            self.connection.execute("UPDATE recurring_lineup_snapshots SET state_json=? WHERE generation_id=?",
                                    (json.dumps(state), result.generation_id))
        self.connection.execute("DELETE FROM holiday_network_plans")
        self.connection.commit()
        now = datetime(2026, 12, 1, 12, 11, tzinfo=builder.timezone)
        with patch("retrotv.holiday_network.datetime", wraps=datetime) as network_clock, \
             patch("retrotv.scheduling.datetime", wraps=datetime) as schedule_clock:
            network_clock.now.return_value = schedule_clock.now.return_value = now
            self.assertFalse(ScheduleBuilder(self.connection, self.config).generation_is_current("fox", now.date()))
            plan = self.plan()
            boundary = plan["cutoffs"]["fox"]["ends_at"]
            with self.assertRaises(ProcessCancelled):
                ScheduleBuilder(self.connection,self.config).generate_day("fox",now.date(),cancelled=lambda:True)
            self.assertEqual(builder.active_generation("fox",now.date())["id"],original.generation_id)
            # A deferred rollout must not reuse an elapsed cutoff when TV
            # stops again later. The annual reset identity stays unchanged.
            network_clock.now.return_value = schedule_clock.now.return_value = now + timedelta(hours=1)
            resumed = self.plan()
            self.assertGreater(resumed["cutoffs"]["fox"]["ends_at"],boundary)
            self.assertEqual(resumed["calendars"]["fox"]["christmas"]["network_reset_token"],
                             plan["calendars"]["fox"]["christmas"]["network_reset_token"])
            boundary = resumed["cutoffs"]["fox"]["ends_at"]
            expected = [builder._timeline_row(row) for row in rows if row["ends_at"] <= boundary]
            replacement = ScheduleBuilder(self.connection, self.config).generate_day("fox", now.date(), cancelled=lambda: False)
            self.assertEqual(replacement.validation_status, "valid", replacement.validation_detail)
            actual = [builder._timeline_row(row) for row in builder.entries(replacement.generation_id) if row["ends_at"] <= boundary]
            self.assertEqual(actual, expected)
        state = json.loads(self.connection.execute(
            "SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?", (replacement.generation_id,)).fetchone()[0])
        self.assertEqual(state["holiday_lineups"]["christmas"]["progress"]["Movie 0"]["seen_asset_ids"], [])
        self.assertEqual(state["weekly_lineups"], {"unchanged": {"progress": {"weekly": 42}}})
        self.assertEqual(state["progress"]["Regular"]["seen_asset_ids"], [1])
        self.assertEqual(state["holiday_lineups"]["christmas"]["network_revision"], PACING_REVISION)

    def test_new_known_weekly_broadcast_reserves_full_package_before_flexible_airing(self):
        self.library(channels=("fox","pbs"),count=1)
        self.config.data["seasonal"]["windows"] = [{"slug":"fixed", "channel":"fox",
            "weekdays":["monday","tuesday","wednesday","thursday","friday","saturday","sunday"],
            "start":"00:00","end":"23:59","collection":"fixed","enabled":True}]
        original = self.plan()
        item = original["calendars"]["pbs"]["christmas"]["calendar"]["Movie 0"][0]
        builder = ScheduleBuilder(self.connection,self.config)
        day = date.fromisoformat(item["target_date"])
        start = datetime.combine(day,datetime.min.time(),builder.timezone)+timedelta(minutes=item["slot"])
        channel_id = builder.ensure_channel("fox")
        generation = self.connection.execute('''INSERT INTO schedule_generations(channel_id,schedule_date,seed,
            configuration_fingerprint,status,validation_status,generated_at)
            VALUES (?,?,'fixture','fixture','active','valid',?)''',(channel_id,day.isoformat(),self.now)).lastrowid
        for position, (asset, lo, hi, kind, program) in enumerate((
                (100,start,start+timedelta(minutes=90),'movie',1),
                (None,start+timedelta(minutes=90),start+timedelta(minutes=120),'continuity',0))):
            self.connection.execute('''INSERT INTO schedule_entries(generation_id,channel_id,asset_id,starts_at,ends_at,
                media_start_ms,media_end_ms,entry_type,title,daypart_slug,sequence_position,is_program,
                programming_owner,programming_block_id,explanation_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'fixed',1,'{}')''',
                (generation,channel_id,asset,lo.isoformat(),hi.isoformat(),0 if program else None,5400000 if program else None,
                 kind,'Fixed movie','night',position,program))
        self.connection.commit()
        replacement = self.plan()
        self.assertNotEqual(original["fingerprint"],replacement["fingerprint"])
        updated = replacement["calendars"]["pbs"]["christmas"]["calendar"]["Movie 0"][0]
        registry = SharedAirings([100],builder.timezone)
        registry.add("fox",[100],start.timestamp(),(start+timedelta(minutes=120)).timestamp(),day,fixed=True)
        self.assertEqual(registry.score("pbs",updated,date.fromisoformat(updated["target_date"]),
                                        updated["slot"],updated["footprint_ms"])[0],0)

    def test_legacy_locked_snapshot_and_housekeeping_do_not_reset_progress_again(self):
        self.library(channels=("fox",),count=3)
        self.connection.execute("UPDATE assets SET media_type='episode',series_title='Holiday series' WHERE id>=100")
        self.connection.commit()
        plan = self.plan()
        first = date.fromisoformat(plan["calendars"]["fox"]["christmas"]["calendar"]["Holiday series"][0]["target_date"])
        builder = ScheduleBuilder(self.connection,self.config)
        aired = builder.generate_day("fox",first)
        locked_day = first+timedelta(days=1)
        locked = builder.generate_day("fox",locked_day)
        raw = self.connection.execute("SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?",
                                      (locked.generation_id,)).fetchone()[0]
        legacy = json.loads(raw)
        legacy["holiday_lineups"] = {}
        self.connection.execute("UPDATE recurring_lineup_snapshots SET state_json=? WHERE generation_id=?",
                                (json.dumps(legacy),locked.generation_id))
        self.connection.execute("UPDATE schedule_generations SET locked=1 WHERE id=?",(locked.generation_id,))
        self.connection.execute("DELETE FROM holiday_network_progress WHERE schedule_date=?",(locked_day.isoformat(),))
        self.connection.execute("DELETE FROM schedule_generations WHERE schedule_date<?",(locked_day.isoformat(),))
        self.connection.commit()
        original_rows = [tuple(row) for row in builder.entries(locked.generation_id)]
        resumed = ScheduleBuilder(self.connection,self.config).generate_day("fox",locked_day+timedelta(days=1))
        self.assertEqual(resumed.validation_status,"valid",resumed.validation_detail)
        state = json.loads(self.connection.execute("SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?",
                                                   (resumed.generation_id,)).fetchone()[0])
        self.assertEqual(state["holiday_lineups"]["christmas"]["progress"]["Holiday series"]["seen_asset_ids"],[100])
        self.assertFalse(any(row["asset_id"]==100 for row in builder.entries(resumed.generation_id)))
        self.assertEqual([tuple(row) for row in builder.entries(locked.generation_id)],original_rows)

    def test_title_correction_keeps_assignment_and_physical_progress(self):
        self.library(channels=("fox",),count=3)
        original = min(self.airings(self.plan()),key=lambda row: row[2]["target_date"])[2]
        first = date.fromisoformat(original["target_date"])
        builder = ScheduleBuilder(self.connection,self.config)
        builder.generate_day("fox",first)
        self.connection.execute("UPDATE assets SET series_title='Corrected title' WHERE id=?",(original["asset_id"],))
        self.connection.commit()
        updated = self.plan()["calendars"]["fox"]["christmas"]["calendar"]["Corrected title"][0]
        self.assertEqual((updated["target_date"],updated["slot"]),(original["target_date"],original["slot"]))
        result = ScheduleBuilder(self.connection,self.config).generate_day("fox",first+timedelta(days=1))
        state = json.loads(self.connection.execute("SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?",
                                                   (result.generation_id,)).fetchone()[0])
        self.assertEqual(state["holiday_lineups"]["christmas"]["progress"]["Corrected title"]["seen_asset_ids"],
                         [original["asset_id"]])

    def test_dashboard_generation_requires_stopped_tv_before_creating_plan(self):
        import threading
        from types import SimpleNamespace
        from http.server import ThreadingHTTPServer
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        from retrotv.web import make_handler
        self.library(channels=("fox",),count=1)
        runtime = SimpleNamespace(_tv_is_idle=lambda:False,stop_event=threading.Event(),lock=threading.RLock())
        server = ThreadingHTTPServer(("127.0.0.1",0),make_handler(self.config,runtime))
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            request = Request(f"http://127.0.0.1:{server.server_port}/api/schedule/generate",
                data=json.dumps({"channel":"fox","date":"2026-12-01"}).encode(),
                headers={"Content-Type":"application/json"})
            with self.assertRaises(HTTPError) as error:
                urlopen(request,timeout=10)
            self.assertEqual(error.exception.code,400)
            self.assertIn("Stop TV",json.load(error.exception)["error"])
            self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM holiday_network_plans").fetchone()[0],0)
            self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM schedule_generations").fetchone()[0],0)
        finally:
            server.shutdown();server.server_close();worker.join(5)
            server.RequestHandlerClass.close_workshop()


if __name__ == "__main__":
    unittest.main()
