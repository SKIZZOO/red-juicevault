# JuiceVault initial security and correctness review

Reviewed 2026-10-24, commit c21073c2113d46714fc5e9c4dc52343f2b13c6bf.
Local source audit with isolated offline probes. Application source is unchanged.

## Findings in priority order

1. **High: ordinary Discord members can administer the global remote.**
   `juicevault.py:1676-1678,2455-2486,2504-2646` only imposes a guild requirement on the command chain. There is no cog-wide permission check. `jv remote token` discloses or replaces the global credential, while port, SSL, tunnel and toggle commands change bot-wide service settings. `web_remote.py:1048-1053,1316-1336` lets that credential select any bot guild without Discord membership or role checks. A member of one server can therefore obtain control over other servers. Restrict global configuration to the bot owner; introduce authenticated user identity, guild membership checks and scoped listener/DJ capabilities. Red permissions configured outside this repository may mitigate command access in a particular installation.

2. **High: server-side request forgery through track URLs.**
   `web_remote.py:2161-2165` accepts any HTTP(S) URL, including loopback, private addresses and infrastructure metadata addresses. `juicevault.py:742` fetches it from the bot host with redirects enabled by default. `web_remote.py:2433-2452` can also proxy its response bytes to a remote client when no cached file is available. This exposes internal HTTP services to remote-token holders. The offline probe confirms acceptance of a loopback URL; it deliberately sends no network traffic. Validate destinations and each redirect, account for DNS rebinding, and preferably allow only supported provider/CDN hosts. Apply the same policy to external extraction and prefetch paths.

3. **High, conditional: playlist metadata can execute browser JavaScript.**
   `web_assets.py:7829` embeds an HTML-escaped playlist ID/name inside a JavaScript string in an inline onclick handler. `escapeHtml` at 5206 converts apostrophes to entities, but the browser decodes those before compiling JavaScript. The offline Node probe demonstrates execution after entity decoding. A malicious upstream playlist ID, or a name used when the ID is missing, can execute when Play is clicked. The impact includes access to remote/account credentials in localStorage. Upstream validation and an always-present immutable ID may limit reachability; those upstream guarantees were not verified. Use addEventListener and data stored outside inline JavaScript.

4. **Medium: remote credentials are sent to a third-party QR service.**
   `web_remote.py:2497-2513,2529,2545` embeds the complete token-bearing remote URL in the query to api.qrserver.com, and posts the token and URL in the invoking Discord channel. Rendering the QR image discloses the credential to the QR provider. Anyone able to read the channel also receives it. Generate QR images locally and deliver scoped pairing credentials privately. Rotate the current remote token after closing the access-control issue.

5. **Medium: unbounded download can exhaust disk or memory.**
   `juicevault.py:735,742-749` uses no total download deadline or byte limit. A source that keeps delivering chunks within the socket timeout can write indefinitely to disk. `web_remote.py:2442` reads an upstream response fully into RAM, with no byte limit. This is reachable through accepted track URLs. Add maximum bytes, total duration, concurrency limits and cancellation-safe partial-file cleanup; stream proxied responses with backpressure.

6. **Medium: user favorites lack ownership checks.**
   `web_remote.py:2715,2728,2741-2759,2787-2815` trusts a caller-supplied username for reads and writes. The shared remote token establishes no user identity, allowing one listener to read or modify another user's saved favorites. Favorites are also mirrored to a global default list. Bind private data to a verified user identity and deliberately scope shared favorites.

7. **Medium correctness: explicit guild selection can control the wrong server.**
   `web_remote.py:1079-1090` replaces a requested idle guild with another active guild. HTTP handlers that use request-based resolution can therefore target server A while the client explicitly selected server B. The probe reproduces this exact resolution. Honor an explicit valid target, and return an error for invalid/unauthorized targets instead of switching silently.

8. **Medium hardening: authentication fails open with an empty token.**
   `web_remote.py:1022-1024` authorizes all callers when the configured token is missing despite require_auth=True. Initialization normally generates a token, so this is conditional, not an unconditional default bypass. The token command also accepts whitespace which becomes empty after strip. Reject empty token updates and deny requests when required credentials are unavailable. A connected WebSocket is authenticated only at handshake (`1291-1336`), so token rotation alone does not revoke existing control sessions; close/revalidate them when credentials change.

9. **Medium installation bug: the Red dependency manifest omits yt-dlp.**
   `juicevault/info.json` does not declare yt-dlp, although requirements.txt does. Red cog installation uses the cog manifest; `external_search_patch.py:15-18,211,490` treats a missing extractor as unavailable. A fresh cog install can therefore have broken external search/playback until the dependency happens to exist. Keep both dependency declarations consistent within Red's supported installation workflow.

10. **Low: personal-data declaration contradicts implementation.**
    `juicevault/info.json` claims only voice-channel configuration and enabled state are stored, and denies storing personal user data. `web_remote.py:83-86,431-439,2715-2776` includes telemetry and username-keyed persistent favorites; `voice_recognition.py:567-609` can send voice audio to Groq. Document what is collected, persisted and transmitted, with retention/deletion behavior. This is a source-level disclosure inconsistency, not a legal assessment.

## Verification and limits

- `audit/verify_findings.py`: compiles all 16 Python modules without importing them; extracts actual methods through AST and runs them against minimal in-memory fakes. Confirms empty-token acceptance, wrong-guild selection, cross-user favorite reads, loopback URL acceptance, absent privilege decorators and missing yt-dlp declaration.
- `audit/verify_browser.cjs`: extracts the real HTML escaping function and demonstrates playlist-handler injection using Node's VM after simulating HTML entity decoding. No browser or upstream account was attacked.
- Both scripts passed using existing bundled Python and Node runtimes. No packages were installed.
- No full Red/Discord runtime, voice connection, real HTTP server, upstream provider, or browser integration was exercised. The bundled Python has no aiohttp. These checks do not establish that every bot feature works or that every vulnerability has been found.
- Dependency advisories and historical secret exposure were not audited. No claim is made about deployed credentials or third-party vulnerabilities.

## Recommended repair order

Close global command and cross-guild authorization first, remove credential disclosure and rotate credentials, then fix URL fetching and download bounds. Repair browser injection and user-data ownership before feature expansion. Address guild targeting, installation metadata and runtime lifecycle tests next.

The proposed Opus roadmap also needs revision: Opus is lossy, raw frames require a defined transport/timing protocol and supported decoder strategy, and sub-80ms end-to-end browser latency needs measurement. Those are design caveats, not implemented-code findings.
