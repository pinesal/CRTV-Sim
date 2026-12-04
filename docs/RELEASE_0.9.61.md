# CRTV Sim 0.9.61 — Independent holiday lineups and easier Internet Media imports

This update gives channels their own holiday lineups, makes undated Internet
Media imports practical, and adds a TV remote to the Dashboard.

- **Independent holiday schedules:** channels vary program order, dates,
  dayparts and start times. Shared movies, episodes and shorts are spread across
  channels to reduce overlapping broadcasts and same-date repeats. The existing
  approximate 20% / 30% / 50% seasonal buildup remains. Narrow scopes or limited
  capacity can still require overlaps; seasonal status explains them.
- **Undated Internet Media:** import movies, episodes or supporting clips without
  inventing air dates. Each source prepares one selected item at a time in its
  assigned channel/daypart folder. Normal scanning and applicable processing
  happen before scheduling; a completed airing advances the download queue.
  Finished media stays in the channel's regular library.
- **Source management:** disabled imports show their state clearly. Remove an
  unwanted source while retaining finished media. Chronological imports and
  At Your Pace retain their existing behavior.
- **Dashboard remote:** channel up/down, Last, Guide, a channel-number keypad,
  volume and mute. Internet Media polling preserves unsaved date/order edits.
- **Fresh rerolls:** repeated recurring-lineup rerolls choose a fresh layout and
  propagate through unlocked future schedules while retaining recorded progress.
- **Artwork and act breaks:** with automatic station branding unchecked,
  interstitial art direction can request generic lettering. Fades with silence
  have the highest automatic priority, followed by other qualifying fades.
  New act-break results do not reroll existing schedules or replace their saved
  cuts. Starting TV cancels pending maintenance activation.

## Updating an existing installation

Use **Shut down safely**, wait for the green confirmation, back up `user-data`,
then copy the new portable folder's contents over the existing application.
Keep your existing `user-data` and media library.

For this holiday-policy upgrade, the affected current season's holiday progress
resets **once**; holiday programs that already aired may air again. Leave TV
stopped while maintenance rebuilds unlocked schedules from today forward. It
retains the elapsed timeline through a complete program package, along with
regular-series and weekly-special progress, locked dates and historical schedules.
Later refreshes preserve valid holiday assignments instead of restarting the
season. See the [Getting Started guide](GETTING_STARTED.md) and
[full changelog](../CHANGELOG.md).

## Downloads

**Only the Windows ZIP is needed to run CRTV Sim.** The example channel and
music pack are optional extras. Third-party sources, build materials and
checksums are optional; existing matching source/media downloads are reused.
