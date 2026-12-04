import copy
import json
import shutil
import subprocess
import unittest
from collections import Counter
from datetime import date, datetime, timedelta
from unittest.mock import patch

import test_scheduling as fixture
from retrotv.holiday_pacing import PACING_REVISION, package_ids, phase_for, prepare_calendar
from retrotv.scheduling import Candidate, ScheduleBuilder, _episode_key
from retrotv.database_maintenance import DatabaseHousekeepingService


class CalendarTests(unittest.TestCase):
    def videos(self, count, minutes=23, series="Show", first=1):
        return [Candidate(first+i, f"Episode {i+1}", series, "episode", minutes*60_000,
                          f"channel/morning/episodes/{series}/S01E{i+1:02d}.mp4",
                          series_folder_name=series) for i in range(count)]

    def plan(self, videos, *, start=date(2026, 12, 1), end=date(2026, 12, 25),
             today=None, saved=None, capacity=None, reservations=None, pairing=True):
        saved = saved if saved is not None else {}
        prepare_calendar(saved, {"morning": videos}, today or start, start, end,
                         episode_key=_episode_key, target_ms=20*60_000, slot_ms=30*60_000,
                         pairing=pairing, content_only=False,
                         options=capacity or (lambda series, item, day: [
                             ("morning", minute, max(30*60_000, item["duration_ms"]))
                             for minute in range(360, 720, 30)]),
                         reservations=reservations if reservations is not None else {}, identity="channel:christmas")
        return saved

    def test_equal_packages_protect_early_presence_and_build_20_30_50(self):
        saved = self.plan(self.videos(10))
        entries = saved["calendar"]["Show"]
        phases = Counter(phase_for(date.fromisoformat(item["target_date"]),
                                  date(2026,12,1), date(2026,12,25)) for item in entries)
        self.assertEqual(phases, {0: 2, 1: 3, 2: 5})
        self.assertEqual(entries[-1]["target_date"], "2026-12-25")
        self.assertEqual(saved["pacing"]["planned_minutes_by_third"], [46, 69, 115])

    def test_sparse_collections_lean_later_and_four_have_an_early_presence(self):
        for count in (1, 2, 4):
            entries = self.plan(self.videos(count))["calendar"]["Show"]
            dates = [date.fromisoformat(item["target_date"]) for item in entries]
            self.assertEqual(dates[-1], date(2026,12,25))
            if count == 1:
                self.assertEqual(dates, [date(2026,12,25)])
            elif count == 2:
                self.assertEqual(dates, [date(2026,12,17), date(2026,12,25)])
            else:
                self.assertLessEqual(dates[0], date(2026,12,9))
                self.assertEqual([phase_for(day,date(2026,12,1),date(2026,12,25)) for day in dates], [0,1,2,2])

    def test_program_minutes_not_number_of_titles_set_the_budget(self):
        videos = [self.videos(1, minutes=minutes, series=f"Show {i}", first=i+1)[0]
                  for i, minutes in enumerate((60,60,120,120,240))]
        saved = self.plan(videos)
        self.assertEqual(saved["pacing"]["planned_minutes_by_third"], [120,180,300])

    def test_short_packages_are_planned_once_without_borrowing_future_episodes(self):
        saved = self.plan(self.videos(12, minutes=4))
        entries = saved["calendar"]["Show"]
        self.assertEqual([len(package_ids(item)) for item in entries], [5,5,2])
        self.assertEqual([asset for item in entries for asset in package_ids(item)], list(range(1,13)))
        self.assertEqual(len({item["target_date"] for item in entries}), 3)

    def test_dense_series_uses_earlier_dates_instead_of_deferring_usable_content(self):
        entries = self.plan(self.videos(25))["calendar"]["Show"]
        self.assertEqual([item["target_date"] for item in entries],
                         [(date(2026,12,1)+timedelta(days=i)).isoformat() for i in range(25)])

    def test_rolling_horizon_restart_and_new_series_preserve_future_targets(self):
        videos = self.videos(4)
        saved = self.plan(videos)
        first = copy.deepcopy(saved["calendar"])
        for day in range(1, 5):
            saved = self.plan(videos, today=date(2026,12,day), saved=json.loads(json.dumps(saved)))
            self.assertEqual(saved["calendar"], first)
        self.plan(videos + self.videos(1, series="New show", first=100),
                  today=date(2026,12,4), saved=saved)
        self.assertEqual(saved["calendar"]["Show"], first["Show"])
        self.assertTrue(saved["calendar"]["New show"][0]["target_date"])

    def test_blocked_capacity_defers_and_reconnection_retries_without_reshuffling(self):
        saved = self.plan(self.videos(2), capacity=lambda *args: [])
        self.assertTrue(all(not item["target_date"] for item in saved["calendar"]["Show"]))
        self.plan(self.videos(2), saved=saved, today=date(2026,12,24))
        self.assertEqual([item["target_date"] for item in saved["calendar"]["Show"]], ["2026-12-24","2026-12-25"])

    def test_short_cross_year_and_valentine_windows_do_not_spill_past_end(self):
        for start, end in ((date(2026,2,7),date(2026,2,14)),
                           (date(2026,12,28),date(2027,1,3)), (date(2026,2,14),date(2026,2,14))):
            saved = self.plan(self.videos(4),start=start,end=end)
            dates = [date.fromisoformat(item["target_date"]) for item in saved["calendar"]["Show"] if item["target_date"]]
            self.assertTrue(all(start <= day <= end for day in dates))
            self.assertEqual(len(dates),len(set(dates)))

    def test_unplaceable_long_program_does_not_distort_feasible_airtime_budget(self):
        videos = self.videos(10) + self.videos(1, minutes=1000, series="Too long", first=100)
        saved = self.plan(videos, capacity=lambda series,item,day: [] if series=="Too long" else [("morning",360,30*60_000)])
        self.assertEqual(saved["pacing"]["planned_minutes_by_third"], [46,69,115])
        self.assertEqual(saved["calendar"]["Too long"][0]["target_date"], "")

    def test_overlapping_holidays_share_capacity_and_never_stack_in_one_slot(self):
        occupied = {}
        first = self.plan(self.videos(4), reservations=occupied,
                          capacity=lambda *args: [("morning",360,30*60_000)])
        second = self.plan(self.videos(4, series="Second", first=100), reservations=occupied,
                           capacity=lambda *args: [("morning",360,30*60_000)])
        first_dates = {item["target_date"] for item in first["calendar"]["Show"]}
        second_dates = {item["target_date"] for item in second["calendar"]["Second"]}
        self.assertFalse(first_dates & second_dates)
        self.assertNotIn("", second_dates)


class HolidayModesTests(unittest.TestCase):
    setUp = fixture.SchedulingTests.setUp
    tearDown = fixture.SchedulingTests.tearDown
    add_asset = fixture.SchedulingTests.add_asset

    def setup_holiday(self, *, recurring=False, content_only=False, count=4, duration=1380):
        self.config.data["seasonal"] = {"holidays": {"christmas": {
            "start":"12-01", "end":"12-25", "mode":"replace", "priority":200}}}
        for i in range(1,7):
            self.add_asset(i,media_type="episode",daypart="all-day",duration=1380,series="Regular")
        for i in range(count):
            self.add_asset(100+i,media_type="episode",daypart="morning",duration=duration,series="Holiday",
                           collection_type="holiday",collection_slug="christmas")
        self.connection.execute("UPDATE assets SET daypart_slug='morning' WHERE id>=100")
        self.connection.execute("UPDATE asset_eligibility SET daypart_slug='morning' WHERE asset_id>=100")
        self.connection.commit()
        builder=ScheduleBuilder(self.connection,self.config)
        builder.update_schedule_preferences("fox",recurring_enabled=recurring,unique_weekends=False,
                                            presentation_format="content_only" if content_only else "standard")
        return builder

    def generate(self, day):
        builder=ScheduleBuilder(self.connection,self.config)
        result=builder.generate_day("fox",day)
        self.assertEqual(result.validation_status,"valid",result.validation_detail)
        state=json.loads(self.connection.execute("SELECT state_json FROM recurring_lineup_snapshots WHERE generation_id=?",(result.generation_id,)).fetchone()[0])
        return result, state, builder.entries(result.generation_id)

    def test_all_modes_use_seasonal_thirds_regular_fallback_and_separate_progress(self):
        # Each subtest is an independent temporary catalog, with no real media.
        for recurring, content_only in ((False,False),(True,False),(False,True)):
            with self.subTest(recurring=recurring,content_only=content_only):
                if self.connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]:
                    self.tearDown(); self.setUp()
                self.setup_holiday(recurring=recurring,content_only=content_only)
                _,initial,rows=self.generate(date(2026,12,1))
                self.assertFalse(any(row["asset_id"] is not None and row["asset_id"]>=100 for row in rows))
                calendar=initial["holiday_lineups"]["christmas"]["calendar"]["Holiday"]
                from retrotv.holiday_pacing import phase_for
                self.assertEqual([phase_for(date.fromisoformat(item["target_date"]), date(2026,12,1), date(2026,12,25))
                                  for item in calendar], [0,1,2,2])
                for item in calendar:
                    _,state,rows=self.generate(date.fromisoformat(item["target_date"]))
                    holiday={row["asset_id"] for row in rows if row["asset_id"] is not None and row["asset_id"]>=100}
                    self.assertEqual(holiday,set(package_ids(item)))
                    if content_only:
                        self.assertTrue(all(row["is_program"] for row in rows))
                _,state,rows=self.generate(date(2026,12,26))
                self.assertFalse(any(row["asset_id"] is not None and row["asset_id"]>=100 for row in rows))
                self.assertEqual(state["holiday_lineups"]["christmas"]["progress"]["Holiday"]["seen_asset_ids"],[100,101,102,103])

    def test_short_holiday_packages_do_not_advance_the_next_calendar_assignment(self):
        self.setup_holiday(count=12,duration=240)
        _,state,_=self.generate(date(2026,12,1))
        calendar=state["holiday_lineups"]["christmas"]["calendar"]["Holiday"]
        for item in calendar:
            _,state,rows=self.generate(date.fromisoformat(item["target_date"]))
            ids=[row["asset_id"] for row in rows if row["is_program"] and row["asset_id"]>=100]
            self.assertEqual(ids,package_ids(item))

    @patch('retrotv.holiday_network.datetime', wraps=datetime)
    def test_random_calendar_survives_housekeeping_and_failed_generation(self, clock):
        builder=self.setup_holiday()
        clock.now.return_value=datetime(2026,12,1,tzinfo=builder.timezone)
        _,state,_=self.generate(date(2026,12,1))
        calendar=state["holiday_lineups"]["christmas"]["calendar"]
        first=calendar["Holiday"][0]
        due=date.fromisoformat(first["target_date"])
        DatabaseHousekeepingService(self.connection,self.config)._checkpoint_schedule_history("2026-12-02")
        self.connection.execute("DELETE FROM schedule_generations WHERE schedule_date='2026-12-01'")
        self.connection.commit()
        with patch.object(ScheduleBuilder,"_validate_items",return_value=["Test rejection"]):
            rejected=ScheduleBuilder(self.connection,self.config).generate_day("fox",due)
        self.assertEqual(rejected.validation_status,"invalid")
        _,state,rows=self.generate(due)
        self.assertEqual({row["asset_id"] for row in rows if row["is_program"] and row["asset_id"]>=100},set(package_ids(first)))
        self.assertEqual([item["target_date"] for item in state["holiday_lineups"]["christmas"]["calendar"]["Holiday"]],
                         [item["target_date"] for item in calendar["Holiday"] ])

    def test_locked_future_holiday_remains_reserved_during_policy_upgrade(self):
        self.setup_holiday()
        _,state,_=self.generate(date(2026,12,1))
        targets=[item["target_date"] for item in state["holiday_lineups"]["christmas"]["calendar"]["Holiday"]]
        for day in targets:
            result,_,rows=self.generate(date.fromisoformat(day))
        locked_rows=[tuple(row) for row in rows]
        self.connection.execute("UPDATE schedule_generations SET locked=1 WHERE id=?",(result.generation_id,))
        raw=self.connection.execute("SELECT generation_id,state_json FROM recurring_lineup_snapshots WHERE schedule_date='2026-12-01'").fetchone()
        old=json.loads(raw["state_json"])
        holiday=old["holiday_lineups"]["christmas"]
        holiday.pop("pacing_revision");holiday.pop("pacing_signature")
        self.connection.execute("UPDATE recurring_lineup_snapshots SET state_json=? WHERE generation_id=?",(json.dumps(old),raw["generation_id"]))
        self.connection.commit()
        _,state,_=self.generate(date(2026,12,2))
        entries=state["holiday_lineups"]["christmas"]["calendar"]["Holiday"]
        fixed=[item for item in entries if 103 in package_ids(item)]
        self.assertEqual(len(fixed),1)
        self.assertEqual(fixed[0]["target_date"],targets[-1])
        self.assertTrue(fixed[0]["protected"])
        self.assertEqual([tuple(row) for row in ScheduleBuilder(self.connection,self.config).entries(result.generation_id)],locked_rows)

    def test_policy_upgrade_keeps_today_and_updates_future_without_restarting(self):
        self.setup_holiday()
        result,state,rows=self.generate(date(2026,12,1))
        holiday=state["holiday_lineups"]["christmas"]
        holiday.pop("pacing_revision");holiday.pop("pacing_signature")
        self.connection.execute("UPDATE recurring_lineup_snapshots SET state_json=? WHERE generation_id=?",(json.dumps(state),result.generation_id))
        self.connection.execute("UPDATE schedule_generations SET configuration_fingerprint='pre-ramp' WHERE id=?",(result.generation_id,))
        self.connection.commit()
        from datetime import datetime
        with patch("retrotv.scheduling.datetime",wraps=datetime) as clock:
            clock.now.return_value=datetime(2026,12,1,12)
            self.assertTrue(ScheduleBuilder(self.connection,self.config).generation_is_current("fox",date(2026,12,1)))
        _,state,_=self.generate(date(2026,12,2))
        self.assertEqual(state["holiday_lineups"]["christmas"]["pacing_revision"],PACING_REVISION)
        self.assertEqual([tuple(row) for row in ScheduleBuilder(self.connection,self.config).entries(result.generation_id)],
                         [tuple(row) for row in rows])

    def test_content_only_without_regular_fallback_reports_actionable_error(self):
        self.setup_holiday(content_only=True)
        self.connection.execute("UPDATE assets SET enabled_for_scheduling=0 WHERE id<100")
        self.connection.commit()
        with self.assertRaisesRegex(ValueError,"regular programming between seasonal airings"):
            ScheduleBuilder(self.connection,self.config).generate_day("fox",date(2026,12,1))

    def test_random_lineup_response_exposes_pacing_and_future_dates(self):
        self.setup_holiday()
        self.generate(date(2026,12,1))
        from datetime import datetime
        with patch("retrotv.scheduling.datetime",wraps=datetime) as clock:
            clock.now.return_value=datetime(2026,12,1,12)
            response=ScheduleBuilder(self.connection,self.config).recurring_lineup("fox")
        self.assertFalse(response["enabled"])
        self.assertEqual(response["holidays"][0]["pacing"]["weights"],[.2,.3,.5])
        self.assertEqual(len(response["holidays"][0]["upcoming_airings"]),4)

    def test_extending_the_same_season_does_not_reset_a_completed_run(self):
        self.setup_holiday(count=1)
        rule=self.config.data["seasonal"]["holidays"]["christmas"]
        rule["end"]="12-10"
        self.generate(date(2026,12,1))
        _,state,_=self.generate(date(2026,12,10))
        self.assertTrue(state["holiday_lineups"]["christmas"]["completed"]["Holiday"])
        rule["start"],rule["end"]="12-02","12-25"
        _,state,rows=self.generate(date(2026,12,11))
        self.assertEqual(state["holiday_lineups"]["christmas"]["progress"]["Holiday"]["seen_asset_ids"],[100])
        self.assertFalse(any(row["asset_id"]==100 for row in rows))

    def test_legacy_missing_target_dates_are_recovered_without_isoformat_errors(self):
        videos=CalendarTests().videos(1)
        saved=CalendarTests().plan(videos)
        saved["calendar"]["Show"][0]["target_date"]=None
        CalendarTests().plan(videos,saved=saved,today=date(2026,12,24))
        self.assertTrue(saved["calendar"]["Show"][0]["target_date"])


@unittest.skipUnless(shutil.which("node"), "Node required for Library behavior checks")
class HolidayCalendarUITests(unittest.TestCase):
    def test_random_channel_can_show_calendar_balances_and_missing_fallback(self):
        from retrotv.web import INDEX_HTML
        start=INDEX_HTML.index("    async function loadRecurringLineup()")
        end=INDEX_HTML.index("    async function loadSchedulePreferences()",start)
        script=r'''
        const assert=require('assert');
        const elements={};
        function element(){return {hidden:false,checked:false,value:'fox',children:[],
          append(...values){this.children.push(...values)},replaceChildren(...values){this.children=values}}}
        const $=id=>elements[id]||=element();
        const document={createElement:()=>element()};
        let data={enabled:false,patterns:{},waiting:{},normal_resumes_on:'2026-12-26',holidays:[{
          slug:'christmas',patterns:{},waiting:{},pacing:{start:'2026-12-01',end:'2026-12-25',
          planned_minutes_by_third:[46,69,115],missing_regular_dayparts:['morning']},
          upcoming_airings:[{target_date:'2026-12-25',daypart:'morning',series:'Show'}]}]};
        const api=async()=>data;
        '''+INDEX_HTML[start:end]+r'''
        (async()=>{
          await loadRecurringLineup();
          assert.equal($('recurring-lineup-overview').hidden,false);
          const texts=$('recurring-lineup-patterns').children.map(row=>row.textContent||'').join('\n');
          assert(texts.includes('20% / 30% / 50%'));
          assert(texts.includes('46 / 69 / 115'));
          assert(texts.includes('No regular fallback programming in: morning'));
          assert(texts.includes('2026-12-25 morning — Show'));
          data.holidays=[];
          await loadRecurringLineup();
          assert.equal($('recurring-lineup-overview').hidden,true);
        })().catch(error=>{console.error(error);process.exitCode=1});
        '''
        result=subprocess.run(["node","-"],input=script,text=True,encoding="utf-8",capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)


if __name__ == "__main__":
    unittest.main()
