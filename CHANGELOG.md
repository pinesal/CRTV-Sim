# Changelog

## Unreleased

## 0.9.62 — 2026-12-17

- Improve commercial variety across days, giving eligible commercials of all
  lengths a fair chance to fill available pods.
- Fill waiting time before reserved holiday programs with eligible commercials
  and filler before falling back to graphics or continuity.

## 0.9.61 — 2026-12-04

- Give scheduled channels distinct, coordinated holiday calendars for the full
  season. Vary program order, dates, dayparts and compatible start times while
  retaining the approximate 20% / 30% / 50% buildup of program minutes.
- Prefer different times and dates for shared holiday movies, episodes and
  shorts, including shadows targeting the same video. Reserve full packages
  including commercial allowance and report overlaps when capacity forces them.
- Reset the affected current season's holiday progress once on upgrade. Rebuild
  unlocked schedules while TV is stopped, retaining today's elapsed complete
  packages, regular/weekly progress, locked dates and history. Persist seasonal
  projections through older locked snapshots and housekeeping; retain valid
  assignments through refreshes and title corrections.
- Add Undated Internet Media imports on scheduled channels for movies, episodes
  and supporting clips. Prepare one selected item per source, download into its
  assigned channel/daypart, wait for library processing, then advance after a
  completed scheduled airing. Keep finished downloads in the regular library.
- Show disabled Internet Media sources clearly and support removing sources
  while preserving finished media. Keep chronological and At Your Pace behavior.
- Make repeated recurring-lineup rerolls choose a fresh layout and propagate it
  through unlocked future schedules without discarding recorded progress.
- Include the artwork, fade-priority and schedule-stability fixes tested in
  private 0.9.60 builds: allow requested generic lettering with automatic branding
  off, prefer fades with silence, and keep act-break updates from rerolling
  existing shows or cuts. Starting TV cancels pending maintenance activation.

- Add a TV remote to the Dashboard with channel up and down, Last, Guide, a
  channel keypad, and mpv volume and mute controls.
- Preserve unsaved dates, tie order, and selections when Internet Media refreshes.

## 0.9.60 — 2026-11-08

- Use the open-ended art prompt for interstitials generated with station branding
  unchecked. The art direction can request generic lettering such as “News Station.”
- Rank qualifying fades to black above scene cuts. Give fades with silence the
  highest automatic priority.

- Keep automatic and manual act-break updates from invalidating existing schedules
  or changing the seed used to select shows. Newly generated schedules use the
  latest cuts. Adopt existing lineups during upgrade without rerolling them.
- Cancel background maintenance when TV starts and prevent an unfinished schedule
  refresh from publishing after playback resumes.

## 0.9.59 — 2026-11-04

- Add optional Dashboard alerts for new Windows portable releases on GitHub.

## 0.9.58 — 2026-11-03

- Build holiday programming toward the configured season end on recurring,
  random, and Content Only channels. Plan the entire inclusive season using
  approximately 20% / 30% / 50% of program minutes across its three thirds,
  preserving an early presence when content permits and leaning later for
  sparse collections. Keep regular fallback, distinct short-program packages,
  separate progress, fixed-event priority, and annual continuation/reset.
- Persist seasonal buildup calendars for all ordinary scheduled modes, expose
  planned airtime and missing regular fallback in the Library, and reconcile
  future plans without disturbing locked schedules or today's active schedule.

- Fix short-program packages shrinking to one video after the eligible pool
  has played that day. When the scheduler permits a repeated first program,
  allow companion episodes from the same series too, without duplicating a
  file inside a package or relaxing seasonal pacing restrictions.

- Never save Audio Off as a series preference. Ignore legacy Audio Off choices
  and retain valid audio-track selections through temporary deselection;
  continue remembering Subtitle Off normally.

- Restore bringing the Windows TV player to the foreground with keyboard focus
  on startup, including IPTV. Keep later channel/program changes from stealing
  focus, and preserve the existing foreground-on-start setting.

## 0.9.57 — 2026-10-25

- Fix weekly specials restarting a series on recurring channels. Keep episode
  progress separate for each special, including shadow placements that share
  source videos, and seed existing specials from prior active schedules.
- Add independent Recurring lineup / Random shows choices in Settings → Weekly
  programming blocks. Both advance episodes sequentially; initialize existing
  choices from the channel, retain progress across mode changes and housekeeping,
  and preserve locked schedules during ordinary readiness updates.

## 0.9.56 — 2026-10-23

- Add individual video preview links and confirmed Delete copy actions to
  Duplicate Media Review. Show the selected physical file, surviving copies,
  and affected shadows. Protect external media, reject changed confirmations,
  preserve other copies and history, and refresh future schedules through maintenance.

- Treat weekly-special and holiday placeholders as last-resort artwork behind
  applicable real channel graphics. Upgrade old placeholder interstitial renders
  when real art becomes available, and add a focused channel-graphics refresh
  button for files copied directly into the library.

- Add an option to generate channel artwork without automatically supplying the
  station name or requesting a logo. Keep the selected channel and graphic scope;
  custom art direction is sent as written. Named artwork remains the default.

- Show AI graphic progress and provider errors inside Channel Graphics, beside
  the generation controls. Prevent duplicate generation clicks while a request
  is pending; keep cancellation and graphics-list refresh failures clear.

- Queue confirmed channel deletions durably, wait for active work, and retry
  database contention automatically. Show progress and allow cancellation before
  deletion starts. Preserve finished media and other channels' shared feeds;
  reject stale confirmations and wait until the affected channel is not playing.
- Review missing channel folders with Recreate folders and Review deletion
  choices. Keep catalog records while awaiting a decision, stop scans/graphics
  maintenance from silently recreating missing channel roots, and distinguish
  unavailable library drives from individual missing folders.

- Load IPTV channel/daypart choices independently of schedule-conflict checks.
  Avoid scanning historical schedules for conflict status, bound diagnostic
  queries, and show a retryable timeout instead of leaving setup at Loading.
  Refresh status can cancel a stalled options request without discarding edits.

- Avoid holding the database writer while graphics scans walk folders or probe
  video/music. Publish the completed catalog atomically, roll back failed
  publication, and skip channels deleted during discovery. Keep deletion
  previews read-only, explain temporary database contention, and reject channel
  deletion once safe shutdown has begun.

- Restore reliable IPTV channel/daypart assignment controls on Internet Media.
  Load options on page entry, label existing-channel placements, and provide an
  explicit daypart selector for new channels. Reject missing destinations in
  the form and preserve unsaved placements when refreshing available options.

- Show pending review counts in collapsed Library panel headings, including
  duplicate sets, shadows, holiday suggestions, and Library review. Keep counts
  independent of filters and pagination, refresh after actions, and distinguish
  automatic act-break analysis from optional fallback review. Surface external
  source errors, invalid Weather artwork, placeholder graphics, and recording
  issues without waiting for the full Programming Inventory.

- Correct act-break cadence using normal program packages: 1/3/5/7 opportunities
  for 30/60/90/120 minutes. Extend boundary targets to longer programs.
- Detect noisy VHS fades with brightness-context validation; search the safe
  program range for strong cues and jointly choose compatible cuts.
- Preserve manual timestamps, legacy manual overflow, and previous valid cuts
  during failed refreshes. Persist layouts and reject stale workshop saves.

- Detect bounded 2–15-second held-card cues even with music. Prefer them after
  strong natural breaks; use scene transitions without silence before midpoint.
- Require 1.5 seconds for quiet-only fallback breaks. Add still-card and
  scene-transition review filters/evidence while preserving manual overrides
  and usable previous cuts during bounded maintenance reanalysis.

- Add per-feed IPTV presentation: preserve the source, center-crop to fill 4:3,
  or stretch to 4:3. Preview the choice and update live playback without a reconnect;
  account for anamorphic pixels and format changes during the feed.
- Cover IPTV loading and recovery with the channel's scoped interstitial graphic;
  prepare reusable frames in the background and fix gaps in fallback color bars.
- Restore channel number/name OSD after tuning and at startup; suppress mpv's
  controls-visibility messages when changing between local and IPTV playback.
- Move IPTV setup to Internet Media and test unsaved selections before adding
  feeds. Require a matching successful playback test before creating a channel
  or its folders.

- Add HTTP/HTTPS IPTV feeds and M3U selection for scheduled channels, dayparts,
  and weekly specials, with independent setup previews and Dashboard diagnostics.
- Import mixed playlists without rejecting valid feeds because another entry
  uses an unsupported protocol; report the skipped-entry count.
- Preserve fixed-special priority and local recurring progress. Shared program
  pools are excluded during live windows; explicit channel programming conflicts
  show continuity instead of silently choosing a source.
- Add live connection/stall recovery, clock-boundary transitions, and a final
  30-second Up Next handoff to Guide-listed local programming.

## 0.9.55 — 2026-10-18

Changes since the previous GitHub release, 0.9.53:

### Act-Break Workshop

- Choose manual commercial breaks in an expandable workshop inside the Act
  Breaks panel, with preview playback, timelines, timestamp entry, five-second
  jumps, and precise Previous Frame / Next Frame controls.
- Scrubbing fetches source frames directly instead of waiting for video encoding.
  Source metadata, nearby frame timings, and loaded playback windows are reused.
- Generate approximately 20-second playback clips only when Play is requested.
  Keep accurate frame boundaries for variable-frame-rate media.
- Retain the existing break cadence, manual override rules and external-media
  read-only protections. Keep corrected fallback entries visible until refresh.

### Library and Dashboard

- Reuse cached Programming Inventory results when returning to the page, show
  refresh status, and retain the last working results while updates load.
- Make the inventory's review count clickable. List the affected files, review
  categories and reasons, with links to the corresponding review tools.
- Add individual shadow-file deletion with confirmation of the exact sidecar.
  Leave original media and other shadow placements untouched.

### Packaging

- Include this changelog in the portable application and publish matching
  third-party source archives and checksums beside the Windows download.
- Check actual source-frame retrieval in the frozen application in addition to
  setup, scheduling, Guide and episode playback, Weather, restart and safe stop.

## 0.9.54 — 2026-10-17 (internal test build)

- Introduced the embedded Act-Break Workshop, inventory caching, clickable
  review list and individual shadow deletion. Not released on GitHub.
- Its slow preview generation is superseded by the direct-frame path in 0.9.55.

## 0.9.53 — 2026-10-15

- Packaged the Windows beta with existing-folder external media sources,
  complete media templates, Weather rendering fixes, remembered per-series
  audio/subtitle selections, reliable generic Up Next narration, quiet-pause
  act-break fallbacks, inventory schedule counts, and cross-midnight Guide data.
- Published verified bundled-tool notices, corresponding sources and checksums.

See [the 0.9.53 release notes](docs/RELEASE_0.9.53.md) for that release's details.
