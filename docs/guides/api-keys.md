# API keys

Keys let scripts call the API as a user: `Authorization: Bearer evk_...`. A key is shown
once when it is created; only its prefix (`evk_` and 8 characters) and the SHA-256 of the
whole key are stored in `evlet_api_keys`.

- **Never more than the user.** A key acts as its user with that user's current role, row
  scopes and field rules, narrowed by its scope:
  `{"access": "read" | "write", "models": null | ["Customer", ...]}`. A read key refuses
  every request that isn't GET, including reports and draft evaluation, which are POST. Through
  the Tool Engine it may still call read tools, `run_report` included ([The Tool Engine](../reference/tools.md)). A key
  with models sees only those models and their child rows. A key with `models: null` covers
  whatever its user's role can read today, so it grows and shrinks with the role. When the
  user loses access or is deactivated, so does the key. Creating a key for a model the user
  can't read, or a write key for a user who can only read, is refused.
- **Jobs.** A job queued by a key request runs with the key's scope. If the key is revoked
  before the job runs, the job fails with "The API key that queued this job was revoked."
- **Where keys work.** Every `/api` route that a session can use. Only a well-formed key
  (`evk_` + 8 characters + `_` + 43 characters) skips the request protection header; other
  Authorization values don't. `GET /api/auth/session` answers with the key's user. Keys never
  open Controls (404) and can't use the other `/api/auth/*` routes or `/api/_settings/*` (403).
- **Desk only.** Keys belong to the desk realm. A portal or public host refuses every key
  (403 "API keys work on desk hosts only."), a key can't be created for a user whose role is a
  portal role (422), a key stops working (401) when its user moves to a portal role, and
  `/api/_settings/me/keys` is 404 for portal sessions. Portal users have no API keys; portal
  API access goes through the portal's own sessions and API scopes.
- **Controls and custom roles.** A key is checked against its user's role through the same
  policy as a session, so Controls permission and field overrides and custom roles (with their
  base) apply to it at once, without changing the key. A key scope only narrows: creating a key
  for models the role no longer reads is refused.
- **Limits.** 300 requests a minute per key, per process; then 429. Invalid keys are counted
  per network and prefix (20 a minute) and per network (100 a minute) after the key is
  looked up, so a valid key is never slowed by someone else's failures. The network is the
  one the trusted proxy settings report, when they are configured. At most 20 active keys
  per user. `last_used` is updated at most once a minute.
- **Expiry.** Keys made in Controls and Settings don't expire. A key may carry an expiry time
  (`expires_at`): the server agent's tokens do (`evlet agent token create --expires 90d`), and the
  key is refused from then on. Revoke a key that is no longer used; Controls marks keys unused for
  30 days.
- **Controls** lists every key and creates keys that act as any active user; only admins
  create or revoke keys that act as admins. **Personal keys** use
  `GET/POST /api/_settings/me/keys` and `DELETE /api/_settings/me/keys/<id>`, for the person
  signed in. Revoking is immediate: the key gets 401 from then on. Creating and revoking
  write audit rows, without the key.

The personal page is `/settings/keys` in the Settings shell (the `MyKeysPage` component,
`frontend/src/evlet/settings/keys.ts`), for desk users.

The Controls inventory uses `GET /api/_controls/keys?limit=100&before=<id>&q=<search>&user=<username>`.
`q` searches names, prefixes and usernames; `user` is an optional exact username. Each response
contains `items`, the matching `total`, `limit` and `next_before` (null on the last page).
Pages run from newest to oldest by key ID, so newer keys do not shift the continuation.
The screen offers older/newer pages, search and an owner filter. Personal lists retain the
20-key account limit. Creating a key uses a separately searched, paged active-user picker.

Controls Users uses `GET /api/_controls/users?offset=0&limit=100&q=<username>&active=true&role=viewer`.
All filters are optional and apply before pagination. `total` counts matching accounts;
`counts.all`, `counts.active` and `counts.inactive` apply the search and role filters before
the active filter, for the tabs. Both inventory endpoints accept limits from 1 to 200 and
searches up to 200 characters. The Users screen searches on the server and shows one bounded
page, so later accounts remain reachable without loading the entire instance.

