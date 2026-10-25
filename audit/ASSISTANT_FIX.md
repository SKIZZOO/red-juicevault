# Garmin command reliability

## Fixed paths

- Shared deterministic intent parsing resolves complete requests before execution. Durations, word numbers, track counts, song-title requests, negation, repeat, EQ and favorite actions have separate intents. Unknown requests return supported examples.
- Authenticated POST `/api/voice/command` returns confirmed outcomes, including offline, busy and failed seek responses. The browser uses this endpoint for voice and typed commands, with visible errors, a timeout and duplicate submission suppression.
- Private website commands use only the account header. Discord commands use the speaker's Discord ID and existing verified account bridge. Explicit favorite save/remove operations are idempotent under the existing shared write lock; the Discord text toggle and heart button keep their behavior.
- Discord utterances are ordered per speaker, with at most one queued follow-up. Tasks are tracked and cancelled on sink cleanup. Wake deadlines start after recognition, failed active recognition prompts a retry, and a newly addressed command overrides a pending song-title prompt.
- Whisper model loading and its lazy segment generator run in a worker thread. Recognition providers have bounded waits; a failed cloud transcription can fall back to Google. Commands are not needlessly transcribed twice.
- A speech-lock timeout keeps the existing lock instead of creating a competing overlay. Text feedback remains available when spoken feedback is unavailable.
- Closed a missing statistics dialog element that hid the voice HUD. Added a keyboard-accessible typed assistant with live feedback and microphone fallback.

## Verification

Offline Python tests exercise the actual parser, dispatcher, authenticated route, account isolation, explicit favorite writes, failed actions, addressed exceptions and event-loop responsiveness during lazy transcription. Existing playback/security/account tests remain in place.

Chromium fixture tests exercise the real emitted HTML at desktop and mobile sizes: typed input, duration commands, busy protection, network failures, Escape, account headers and responsive rendering. The same script takes the README screenshots using local demo responses and placeholder artwork, without real credentials or external music requests.

No live Discord voice session, remote host update, microphone recognition accuracy, or speech-provider availability is claimed by these checks. Update/reload the installed cog and refresh the remote to use this release. Recognition still depends on optional voice dependencies and the selected provider. Worker-thread timeouts stop awaiting inference; Python cannot forcibly terminate already-running native inference.
