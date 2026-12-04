# CRTV Sim 0.9.60 — Interstitial artwork and act-break fixes

- With **Include station name and logo in AI artwork** unchecked, interstitials
  use the updated prompt and can include generic lettering from your art
  direction, such as “News Station.”
- A qualifying fade to black with silence has the highest automatic act-break
  priority. Other qualifying fades rank above scene cuts. Maintenance refreshes
  eligible analyses in batches. Manual choices retain priority.
- New act-break results apply to newly generated schedules. Existing schedules
  keep their saved shows, airtimes, and cuts. Starting TV cancels pending
  maintenance so an unfinished rebuild cannot take over during playback.

To update an existing portable installation, use **Shut down safely**, back up
its `user-data`, and copy the contents of the new portable folder into the
installation folder. Keep your existing `user-data` and media library.
