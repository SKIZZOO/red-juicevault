# Initial audit fixes

Implemented locally on 2026-10-25. No deployment or live bot configuration was changed.

- Global remote commands and the panel pairing button require the bot owner. Links and token displays go to DMs; no third-party QR API receives the credential. The bearer token remains an owner-level credential with access to all bot guilds; this change does not add public listener/DJ accounts.
- First initialization after this upgrade generates a fresh 32-byte random token and re-enables mandatory authentication. Subsequent reloads preserve it. Empty authentication credentials fail closed. Token updates reject short/blank input, close connected WebSockets, and message handling rechecks authentication.
- Explicit HTTP guild targets are honored or rejected. Invalid WebSocket action targets cannot fall back to another server.
- Direct media URL validation rejects private literals, credentials, non-HTTP protocols and nonstandard ports. The actual aiohttp connector validates resolved IPs, including literals and redirected destinations, so a hostname resolving to private addresses cannot bypass string checks. Environment proxies are disabled for that session.
- Downloads have a 128 MiB limit and direct HTTP audio has a 180-second deadline. Oversized or cancelled direct downloads remove partial files. Non-200 error bodies are read with a small bound. The remote only serves completed local audio files; it returns 503 with Retry-After while waiting rather than proxying arbitrary content or redirecting browsers.
- External yt-dlp inputs are restricted to supported YouTube, SoundCloud and Bandcamp hosts, with generic extraction disabled, socket/retry limits and progress/disk budget checks. yt-dlp uses its own network stack: the aiohttp DNS connector protections are not a universal sandbox for third-party extractors or provider-controlled redirects. Full extractor integration still needs a real bot/provider check.
- Playlist and guild metadata no longer appear in inline JavaScript arguments. Event listeners receive values as data. Browser account credentials have separate storage and a dedicated request header instead of overwriting the remote token or appearing in playlist query strings.
- Named web favorites use a server-verified JuiceVault account identity. Client-supplied usernames cannot select another user's stored favorites. Anonymous favorites intentionally use the shared default collection. Private favorites are no longer mirrored to default or exposed through unverified WebSocket playfav arguments. Existing shared data is preserved; historical exposure cannot be undone.
- Red's cog manifest now includes yt-dlp. The personal-data disclosure describes favorites, telemetry, stored credentials and voice provider requests. Security modules and browser assets reload before their consumers.

## Validation

Run from the repository root with Python and Node already available:

```text
python audit/test_security.py
python audit/check_frontend.py
```

All 16 offline Python regression tests pass. They execute actual AST-extracted methods with mocked Discord, Config and network I/O, covering authorization, one-time rotation, destination checks, guild resolution, favorite ownership, download bounds, cancellation cleanup and extractor restrictions. All 17 Python modules compile. The Node check exercises playlist rendering with hostile metadata and normal inputs, checks credential-header separation, and parses the actual JavaScript emitted by Python's HTML string. `git diff --check` passes.

The original REVIEW.md records the pre-fix findings. Its initial reproduction scripts have been replaced by these regression tests. No packages were installed. Full aiohttp/Red/Discord/voice and upstream authentication integration remain untested because those runtimes and a running bot are unavailable here.

## Operator impact

After installing and reloading the cog, the bot owner must obtain a new private pairing link using `[p]jv remote` or the Remote panel button. Existing account sessions may need a fresh sign-in because older versions mixed account and remote credentials in browser storage. Private/custom LAN media URLs are intentionally rejected, and large audio files above 128 MiB will fail instead of downloading without bounds.

Implementation references: [aiohttp connector and resolver API](https://docs.aiohttp.org/en/stable/client_reference.html), [yt-dlp options and progress hooks](https://github.com/yt-dlp/yt-dlp/blob/master/yt_dlp/YoutubeDL.py).
