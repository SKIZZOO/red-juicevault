# Seek position handoff fix

Forward, rewind and absolute seeking all reached the shared player and calculated the correct target. Both player restart paths queued a copy of the current song without `_resume_position`. The next playback worker therefore selected an offset of zero, losing the target before building the FFmpeg source.

Both restart paths now carry the target in `_resume_position`, preserving paused state and the cached audio file. Pending seeks and manual tracks also start without an unnecessary catalog refill. The startup-error check now uses the actual `_jv_seek_copy` marker.

Regression checks:
- Reproduced nonzero seeks restarting at zero before applying the fix.
- Execute the real worker with controlled Discord and FFmpeg boundaries; verify relative forward/rewind, absolute positions, start/end bounds, paused seeks, pending-seek recovery, FFmpeg `-ss`, new playback sessions, unchanged track/history, and no catalog request for a seek.
- Check the actual Discord callbacks and HTTP seek handler.
- Real Chromium audio fixture clicks the website forward/rewind buttons and checks playback time after each new session, plus absolute seeking and existing skip/resync behavior.
- All 34 Python tests pass; the browser audio checks pass. Production voice playback requires updating and reloading the bot on its host.
