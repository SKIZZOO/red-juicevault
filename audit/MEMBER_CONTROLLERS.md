# Member music controllers

The Discord Remote button and `jv remote` entry now issue private controller links to verified non-bot server members. Member links use independent random 256-bit credentials and are restricted to the issuing server. The owner continues to receive the existing global controller. Configuration subcommands retain their owner checks.

Member credentials are hashed in bot memory with server/member IDs, a 12-hour expiry and a hash of the master credential generation. The store survives cog reloads but not full process restarts. Issuing another link for the same member/server invalidates the previous one. The store is bounded at 2048 active links and expired entries are pruned on issuance. Membership checks use the Discord cache with a bounded fetch fallback. Missing or unverifiable membership fails closed.

HTTP authentication accepts either the owner credential or a verified member credential. Guild resolution checks query IDs, headers and explicit body targets against member scope. Guild listings contain only the member's server; shortcut links reuse the member credential and never return the owner secret. Anonymous local favorite reads use the member's Discord identity rather than a global default library. Personal account access remains independently authenticated.

WebSocket messages reauthenticate, guild-switch and action overrides use the same scoped resolver, and member subscriptions reauthenticate before broadcasts. Expired/revoked clients are closed. The legacy WebSocket shared-favorites shortcut is unavailable to member controllers; the account panel uses its account-authenticated REST flow instead. Owner credential rotation revokes member records and existing WebSockets.

Links remain bearer capabilities: anyone with a copied member link can use that member's server-scoped access until it is invalidated. Links are delivered ephemerally from panel interactions or privately by DM from commands. Blocked DMs result in instructions to use the panel, never a public credential. No roles, bot configuration, tunnel credentials or ownership settings are exposed to members.

Regression tests exercise private issuance, membership, expiration, rotation, reload/reissue behavior, cross-server query/header/body targets, guild listing, shortcut secret isolation, actual WebSocket routing and broadcast revocation, and the remaining owner gates. No live Discord interaction or running-host rollout is claimed by local fixture tests.
