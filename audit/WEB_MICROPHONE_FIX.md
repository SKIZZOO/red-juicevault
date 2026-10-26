# Browser microphone and help update

The previous native speech path reported listening before its start event, hid useful errors and restarted after speech-service failures. It also offered no way to use the microphone when the browser's speech service was unsupported or unavailable.

## Browser behavior

- Speak a command uses the real MediaRecorder/getUserMedia APIs. A user starts a recording and explicitly sends it, or it stops at 12 seconds. A visible state and transcript show progress. No wake word is required.
- The bot transcribes first; the browser then submits recognized text through the existing authenticated/account-scoped command endpoint, preserving favorites and skip/YouTube confirmations.
- The temporary microphone stream is released on stop, recording failure, cancellation and dialog close. Closing cancels pending permission results and uploads so late results do not execute commands.
- HTTPS/localhost, missing microphone, denied permissions and provider failures have specific feedback.
- Hands-free remains an optional browser speech-service mode. It becomes listening only on its start event, has a start deadline, bounded restart backoff and stops retrying fatal permission/network/service errors.
- Help is an on-demand non-modal side panel with a topic selector, concise numbered instructions and a direct action. Tab changes never open a tutorial automatically.

## Server behavior

`POST /api/voice/transcribe` requires existing remote authentication. It accepts browser audio formats, caps streaming uploads at 1 MiB with a 15-second upload deadline and one active browser transcription per bot. FFmpeg reads stdin, permits only pipe protocols, limits decoding to 12 seconds of mono 16 kHz PCM and is killed on cancellation/timeout. Audio stays in memory.

Transcription uses the existing local Whisper model, then an existing Groq key if configured, then optional SpeechRecognition/Google. Lazy local inference runs off the event loop. Silence and excessively long transcripts are rejected; provider waits and the complete transcription have deadlines. The response is not cached and does not itself execute a command. No new paid service is required.

## Verification and limits

Python tests exercise authentication, formats, size limits (including chunked uploads), concurrency, empty/silent recordings, process cancellation/protocol restrictions, worker-thread inference and provider fallback.

Chromium tests use its real synthetic microphone and MediaRecorder, inspect uploaded WebM bytes, then fixture the speech-provider result. Desktop/mobile checks cover transcript-to-command dispatch, denied permission, device release, closing/cancelling, a native speech network error without restart loops, failed transcription, help navigation and screenshots. They do not assert real human recognition accuracy, Safari/Edge provider availability or live-host FFmpeg behavior. The running bot must be updated/reloaded and the website refreshed. Browser site microphone permission remains under the user's control.
