# juice.v account integration

The remote now uses the account API contract published in juice.v's official Spicetify desktop client (stable 2.2.0), retrieved read-only from its official installer/version endpoint. No third-party installer was executed.

Changes:
- Google and Discord browser authorization with a random verifier and SHA-256 challenge. Only the challenge goes into the juice.v URL; the verifier is sent to the bot in a POST body. A fallback link handles popup blocking, and attempts expire after five minutes or can be cancelled.
- The provider exposes its shared desktop handoff at `/connect/spotify?client=spicetify`. The waiting screen explains the provider's Spotify wording. No OAuth secrets or custom provider callbacks are invented.
- Access tokens include the provider's `X-CA` grant header on authenticated upstream calls. The provider verifies account identity before a session is displayed.
- Refresh tokens stay in an HttpOnly, SameSite=Strict cookie, Secure when served through HTTPS. Browser requests renew expired access tokens once, and logout revokes the refresh session. Account endpoints require the existing remote pairing credential and return no-store responses.
- Private likes are paginated and authoritative. Adds/removals update the real juice.v API, and the UI changes only after confirmation. Public usernames and another account's cached likes no longer impersonate a signed-in account.
- Private and collaborated playlist summaries are deduplicated; playback fetches current playlist contents and queues batches of up to 250 tracks through the actual queue endpoint. No silent 25-track limit.
- Background sync runs every 30 seconds while visible and on returning to the tab. Account changes and favorite mutations invalidate stale in-flight library responses.
- Removed the large listening-room intro and automatic idle focus/mini-player behavior. Old saved focus preferences no longer shrink the player.

Validation:
- Offline Python account and security tests cover grants, password preservation, token refresh, verified handoff, HttpOnly cookies, paginated likes, playlist details, upstream favorite writes, malformed responses and existing exploit regressions.
- Real Chromium fixtures cover Google/Discord handoff generation, session restoration, renewal, external like removals, failed writes, 300-track playlist playback, logout isolation and saved idle-focus preferences.
- Existing clock, skip/replay, real audio resync, malicious metadata and responsive layout checks also pass.
- Live navigation confirmed that juice.v's Google handoff reaches Google's sign-in page for JuiceVault, and the Discord handoff reaches juice.v's Discord OAuth authorization URL. No user credentials or OAuth consent were submitted.

Limitations: authenticated production read/write behavior still needs the user's actual sign-in after installing/reloading the cog. This change cannot modify juice.v's server or guarantee the availability of its shared desktop API. Libraries over 10,000 likes return an explicit error instead of silently truncating.
