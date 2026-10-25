# Skip and resync transition fixes

The reported failure showed a track at 0:00 while the browser claimed to be in sync. Review found that skip snapshots discarded the duration, the state builder read voice/track state before an asynchronous configuration read, and manual Resync refreshed metadata without rebuilding the audio request. A delayed Discord audio completion callback could also address the next iteration's completion event and error dictionary because those loop variables were captured by reference.

Changes:

- Bind completion callbacks to their own event, error dictionary and track.
- Read configuration before taking a consistent playback snapshot. Preserve duration during transitions and explicitly mark buffering/readiness instead of presenting it as playing.
- Give every playback a unique identity, including retries, seeks and repeated songs. Bind completed files and stream requests to that session. Stop serving audio while the new playback is not ready.
- Cancel old browser media requests/callbacks on skip, wait for ready state, and distinguish a new playback of the same song from the prior session.
- Make manual Resync recalibrate the clock and recreate the media request. Report failed requests honestly. The buffering watchdog reconnects audio in place rather than reloading the whole page.
- Stop displaying In sync for stalled, seeking, ended or insufficiently buffered media.

Validation:

- All 20 Python regression tests pass. The delayed-callback, asynchronous-snapshot and same-song stale-session tests each fail against commit 7b5400f, then pass against this implementation.
- `node audit/test_sync.cjs` and `node audit/test_skip_sync.cjs` pass, covering transitions, obsolete callbacks, same-song replay, stopped-progress detection and actual media reload on resync.
- `python audit/check_frontend.py` passes the emitted-JavaScript and existing browser-injection checks.
- `audit/test_skip_browser.cjs` uses the full emitted page, real Chromium HTMLAudioElement playback, silent WAV data and simulated Discord state. Audio resumes after skip and rapid skips with an unchanged song ID, and manual Resync issues a new audio request while the progress display advances. No uncaught page errors were observed.
- `git diff --check` passes. A live Red/Discord host was unavailable; actual Discord delivery and device latency still require host verification.

After installing the update, reload the cog and fully reload the web remote so both halves use the new session protocol. Existing bearer credentials remain valid; this patch does not rotate them.
