# Web remote refresh and synchronization review

Completed 2026-10-25 against the main branch, including the earlier security fixes described in FIXES.md.

## Interface

Added a listening-room introduction, live session status, stronger type hierarchy, calmer card surfaces, larger mobile cover art, keyboard focus indicators, zoom support and reduced-motion rules. Fixed a header collision on laptop-size screens. Retained the existing vanilla HTML/CSS/JavaScript architecture, tabs, queue controls, visualizer and purple branding. Removed an unsupported fixed-bitrate claim from the listening panel.

## Synchronization

The browser now estimates the bot's clock from timestamped WebSocket ping/pong and HTTP status round trips. Playback and progress use performance.now() rather than comparing two machines' wall clocks. Low-latency samples are preferred; pauses freeze the position, speed effects scale elapsed time, stale same-guild state is ignored, and restored tabs refresh state. A clock discontinuity can replace a stale calibration sample.

The controller holds nominal speed within 120 ms, applies a small rate adjustment for moderate drift, and seeks for drift above 1.2 seconds with a cooldown. EQ no longer resets these adjustments on every tick. Output latency is estimated where the browser exposes it. Mid-track joins seek against the current estimate when metadata arrives. Audio identities include the guild, obsolete load callbacks are ignored, and the server binds completed files to track IDs instead of serving the previous track during transitions.

This targets the bot's playback timeline. Discord delivery, Bluetooth devices, browser scheduling and asymmetric network delays still affect what a person hears. End-to-end alignment against real Discord audio has not been measured and no fixed latency guarantee is made. [Browser output-latency reference](https://developer.mozilla.org/en-US/docs/Web/API/AudioContext/outputLatency).

## Additional exploit checks and remaining dependency risk

The earlier authorization, SSRF, favorites and script-injection regression tests still pass. WebSocket frames are now limited to 64 KiB with compression disabled. Response headers block framing, prevent object embeds and suppress referrers. Pairing tokens are removed from the displayed URL after being read.

The dependency review found published aiohttp parser and WebSocket denial-of-service advisories. The upstream [response-parser advisory](https://github.com/aio-libs/aiohttp/security/advisories/GHSA-cq5v-8q36-5273) names 3.14.3 as patched; the [incomplete-frame advisory](https://github.com/aio-libs/aiohttp/security/advisories/GHSA-xcgm-r5h9-7989) names 3.14.1. Red's retrieved [dependency file](https://github.com/Cog-Creators/Red-DiscordBot/blob/V3/develop/requirements/base.txt) pins aiohttp 3.9.5. This repository therefore does not force a conflicting core-package upgrade. The deployed bot's exact versions were unavailable; its owner should use a supported Red/runtime update addressing these advisories before treating an internet-facing remote as fully hardened. Application authentication and small message limits do not patch the underlying HTTP parser. The yt-dlp network-stack limitation in FIXES.md also remains.

## Verification

- `python audit/test_security.py`: 17 passing tests, including rejection of stale audio files during transitions and all 17 Python module syntax checks.
- `python audit/check_frontend.py`: playlist injection and credential separation checks plus syntax validation of Python-emitted JavaScript.
- `node audit/test_sync.cjs`: clock skew independence, network-delay estimation, jitter rejection, paused playback, effect speed, position bounds, EQ drift preservation, small/medium/large drift correction and hidden-tab behavior.
- Headless Chromium fixture at 1440, 900 and 390 pixels: no uncaught page errors, no horizontal document overflow, and functional search navigation. Desktop and phone screenshots were visually inspected. Mocked API/WebSocket data and synthetic cover art were used; no credentials or live bot were involved.
- `git diff --check` passed. No Python packages or host OS packages were installed. An isolated browser runtime was downloaded outside the repository for rendering checks.

The preview harness is `audit/preview_remote.cjs`; supply HTML emitted from HTML_INDEX, an installed Playwright module and browser runtime. Generated previews are git-ignored. This review is scoped to the changed paths and published aiohttp advisories, not a complete dependency/history penetration test.
