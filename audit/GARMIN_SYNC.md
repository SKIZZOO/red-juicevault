# Top bar and Garmin account sync

The top bar now uses a compact brand, labeled navigation, server switching, resync and account controls. Tablets use two rows; phones retain their mobile navigation and show compact header buttons. Header controls have accessible names, the account icon remains visible without a remote avatar, and overflow checks cover widths from 320px to 1440px.

Garmin previously used local favorites keyed by Discord ID/display name, while website voice playback requested the shared default library over WebSocket. Connected account favorites now use juice.v's actual private likes API:
- Browser voice commands use authenticated REST for favorite playback and explicit add/remove operations instead of toggling a cached favorite.
- Discord voice and text favorites use a verified Discord-to-account link. Generate a five-minute single-use code in Account > Garmin favorites and run `[p]jv linkaccount CODE` from your own Discord identity. A web request cannot supply another Discord user's identity to claim a link.
- Garmin reads the current upstream list on each play-favorite command and confirms writes only after the API succeeds. Linked failures do not fall back to shared or local favorites. Unlinked local favorites remain separate.
- Background Garmin requests and browser requests coordinate refresh-token rotation; previously issued browser cookies can renew the same session after a Garmin refresh. A fresh login starts a new session family. Logout revokes the active refresh session and drops the in-memory credentials.
- Red Config stores only Discord IDs and verified account identity metadata. Credentials stay in memory and survive cog reloads. After a full process restart, refresh the signed-in remote to restore the account session. Disconnect through the account panel or `jv unlinkaccount`.

Validation: 46 Python tests cover account pairing, code expiry/reuse/reissue, identity isolation, session renewal, disconnect/logout, upstream favorite mutations, actual Garmin play dispatch, website private-favorite playback, and prior security/seek regressions. Chromium checks cover account linking controls, account-scoped voice play/save/remove behavior, real audio skip/seek/resync, and six responsive layouts. Preview screenshots use fixture data; no real account credentials or Discord consent were submitted.
