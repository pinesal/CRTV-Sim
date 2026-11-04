# CRTV Sim 0.9.59 — Release alerts, holiday buildup, and playback fixes

This is the complete Windows portable application. Python, FFmpeg, FFprobe,
mpv, and RetroWeather are bundled; no separate media-tool installation is needed.

## Changes since 0.9.57

- **Release alerts:** Turn on **Settings → System → Show release alerts** for
  a dismissible notice when a newer Windows ZIP is available. The Dashboard
  checks GitHub about once a day while in use. Download and install updates
  manually from the linked release page.
- **Holiday buildup:** Ordinary recurring, random, and Content Only channels
  now save a whole-season calendar targeting approximately 20% / 30% / 50% of
  holiday program minutes across the season's first, middle, and final thirds.
  Regular programming fills other dates. Sparse collections lean later, and
  the configured inclusive end date determines the peak. The Guide retains its
  usual rolling horizon. Content Only keeps uninterrupted playback.
- **Seasonal safeguards:** Keep regular and holiday progress separate, retain
  distinct short-episode packages, and preserve fixed-event priority. Blocked
  content moves to another eligible opening inside the season or continues next
  year. Date edits do not restart a completed run within the same occurrence.
  The Library shows seasonal airtime and missing regular fallback programming.
- **Short-program pairing:** After the scheduler permits another pass through
  an exhausted pool, it can again fill a package with several music videos or
  other short episodes from that series. It does not duplicate a file within
  the same package or relax seasonal restrictions.
- **Audio preferences:** Audio Off is no longer a valid saved series preference.
  Older Off preferences are ignored, and temporary track deselection cannot
  overwrite a valid audio-track choice. Subtitle Off and normal mute remain
  available. This does not modify media files or their normalization.
- **Player startup:** Restore foreground activation and keyboard focus when TV
  starts, including IPTV. Later channel changes and program transitions do not
  repeatedly steal focus. The foreground-on-start setting remains respected.

## Updating your existing installation

1. Use **Shut down safely** and wait for confirmation.
2. Back up the stopped installation's `user-data`, and retain the previous
   application files if you want to roll back.
3. Copy the contents of the new portable application folder over your existing
   application folder. Preserve `user-data`, your configured media library,
   personal files, and external-source registrations.
4. Start `CRTV-Sim.exe`. Existing configured installations skip first-run setup.

Normal readiness processing updates eligible unlocked future schedules. The
holiday pacing upgrade preserves today's existing active schedule, locked
schedules, and historical entries; its new calendar is applied to eligible
future dates. Default holiday dates are not changed automatically. For example,
set Christmas to December 1–25 if you want the buildup to target December 25.
