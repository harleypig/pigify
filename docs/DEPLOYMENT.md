# Deployment

pigify is deliberately **deployment- and auth-agnostic** — download it and
fit it into whatever setup you run. There are two moving parts to decide:
how TLS is terminated, and how access to the app is controlled.

## Getting pigify (no checkout needed)

You do **not** need this repository cloned to run pigify. The two images are
published to GHCR on every release:

- `ghcr.io/harleypig/pigify-backend`
- `ghcr.io/harleypig/pigify-frontend`

Copy [`examples/docker-compose.yml`][user-compose] into a directory of its
own — that file pulls the images, so it is self-contained. Beside it create
your `.env`, a `secrets/` directory (`spotify_client_secret.txt`,
`secret_key.txt`), and, for standalone TLS, a `certs/` directory with your
cert + key. Then `docker compose up -d`. Pin `PIGIFY_VERSION` in `.env` to a
released tag rather than running `:latest`.

(The build-based `docker/docker-compose.yml` in this repo is for
**developing** pigify — it compiles the images from `../backend` and
`../frontend` and is not what you deploy with.)

[user-compose]: ../examples/docker-compose.yml

## TLS / how it's served

pigify ships as two containers (see `docs/ARCHITECTURE.md`): a FastAPI
backend (plain HTTP, internal) and an nginx frontend that serves the SPA
and proxies `/api` to the backend. Spotify OAuth requires HTTPS, so TLS has
to terminate *somewhere*. Two options:

1. **Standalone (the frontend terminates TLS).** The frontend image serves
   HTTPS on 8080 using mounted certs (this is the default in
   `examples/docker-compose.yml`). For local development the same is true of
   `docker/docker-compose.yml`, with mkcert certs from
   `scripts/setup-ssl.sh`; in production you mount real certs.

2. **Behind a reverse proxy (the proxy terminates TLS).** If you already
   run a TLS-terminating proxy (Traefik, Caddy, nginx, an ingress
   controller, …), let it own public TLS and have the frontend container
   serve plain HTTP. Copy [`examples/reverse-proxy.nginx.conf`][rp-nginx]
   beside your compose file and mount it over the image's default (and drop
   the `certs` mount):

   ```yaml
   # compose override for the frontend service
   services:
     frontend:
       volumes:
         - ./reverse-proxy.nginx.conf:/etc/nginx/conf.d/default.conf:ro
       # no cert mount needed; the proxy terminates TLS in front of :8080
   ```

   Point your proxy at the frontend container's port 8080 and route the
   public hostname to it.

[rp-nginx]: ../examples/reverse-proxy.nginx.conf

In both cases the backend stays internal; the frontend reaches it as
`http://backend:8000` on the compose network.

## Access control (authentication)

**pigify is not meant to be public, and defaults to locked.** The built-in
access gate is **ON by default and fail-closed**, so a fresh install denies
everyone until you say otherwise — it is never accidentally wide open. Two
models, the first being the default:

- **Built-in access gate (default).** pigify gates access itself, no
  external auth layer needed. It ships enabled (`BUILTIN_AUTH_ENABLED=true`);
  add the permitted Spotify account IDs to `ALLOWED_SPOTIFY_IDS`
  (comma-separated). After Spotify login only those accounts get a session;
  everyone else is redirected back to the login screen. **Fail-closed:** an
  empty allowlist denies everyone — so out of the box **nobody can log in
  until you add your own id**. A denied login is logged with its Spotify ID,
  so the easy path is: try to log in once, copy your ID from the backend
  logs into `ALLOWED_SPOTIFY_IDS`, restart. (A Spotify app in Development
  Mode is *also* capped at the 25 users you add in the Spotify dashboard — a
  coarser allowlist on top of this one.)

- **An external forward-auth / SSO proxy.** If you already run **Authelia,
  Authentik, oauth2-proxy, Cloudflare Access, Pomerium, …**, let it require
  login before requests reach the app and set `BUILTIN_AUTH_ENABLED=false`
  to delegate gating to it. With Traefik, for example, attach your
  forward-auth middleware to the pigify router; the equivalents exist for
  other proxies.

> Note: the app's **Spotify OAuth is not your access-control layer.** It
> authorizes the *Spotify API* for the signed-in user — it does not decide
> who may reach the app. Gate the app with one of the models above.

The Spotify OAuth callback (`/api/auth/spotify/callback`) is hit by the
already-authenticated browser (it carries your auth proxy's session
cookie), so it passes the auth layer without any path whitelist.

## Demo invites (time-boxed guest access)

To show pigify to someone without giving them standing access, mint a
**demo invite**: a single-use code with two independent windows — the
invitee has a **redeem window** to open the link (`--lifetime`, default a
week), and once redeemed their session lasts a fixed **duration**
(`--duration`, default an hour). An invite is either **real** (backed by a
Spotify refresh token you supply — the guest sees that account's real
library) or **placeholder** (a UI-only identity; Spotify panels are empty).
For real invites use a **throwaway demo Spotify account**, never your own —
its refresh token is stored with the invite.

That token stays on the server. A real demo session's cookie carries only
the invite id, and pigify mints the guest's access tokens from the stored
token. Revoking an invite clears its token at once. An invite's token is
also cleared once the invite is finished: unused past its redeem window,
or redeemed and past its duration. A background sweep does this every 15
minutes and at startup. A guest keeps the access token they already hold
until it expires, at most an hour after it was minted.

### Minting (owner, via CLI)

```bash
cd backend
# placeholder demo (default: a week to redeem, 1h of access once redeemed):
poetry run python -m app.auth.invites_cli create --kind placeholder --label "Guest"
# real demo backed by a demo account's refresh token, custom windows:
poetry run python -m app.auth.invites_cli create --kind real \
  --refresh-token "<token>" --lifetime 86400 --duration 1800
poetry run python -m app.auth.invites_cli list
poetry run python -m app.auth.invites_cli revoke <code>
```

`create` prints the code and a ready-to-send link,
`<FRONTEND_URL>/api/demo/redeem?code=<code>`. The guest opens it, gets a
time-boxed session, and lands in the app; the code is burned on first use.
(Get a real demo account's refresh token the same way as the dev bypass —
see `WORKFLOW.md`'s dev refresh-token helper.)

### Reaching a demo behind a forward-auth proxy

If pigify sits behind Authelia / Authentik / oauth2-proxy, a guest can't get
past that proxy — so a demo needs a route to pigify the proxy does **not**
gate. Bypassing only `/api/demo/redeem` is not enough: after redeeming, the
browser hits `/` and `/api/...`, which the proxy still blocks.

The workable pattern is a **separate demo entrypoint with no forward-auth**,
pointing at the same pigify. pigify's own gate keeps it safe — a visitor
with no invite can do nothing (the access gate denies Spotify logins for
non-allowlisted ids), and the invite is the only way to get a session. With
Traefik, add a router for a demo host without the forward-auth middleware
(illustrative):

```yaml
labels:
  - "traefik.http.routers.pigify-demo.rule=Host(`demo.pigify.example`)"
  - "traefik.http.routers.pigify-demo.entrypoints=websecure"
  - "traefik.http.routers.pigify-demo.tls=true"
  # deliberately NO forward-auth middleware on this router
```

Then send guests `https://demo.pigify.example/api/demo/redeem?code=<code>`.
Manual setup is fine for occasional demos; automating the router is a later
nicety.

## Configuration

Set the runtime config via env / Docker secrets (see `.env.example` and
`docker/docker-compose.yml`):

- `SPOTIFY_REDIRECT_URI` / `FRONTEND_URL` must match your public origin.
- `SPOTIFY_CLIENT_SECRET` + `SECRET_KEY` via files (Docker secrets).
- Any `ENVIRONMENT` other than `development` refuses to boot with the
  built-in dev `SECRET_KEY` or without `SPOTIFY_CLIENT_ID` and
  `SPOTIFY_CLIENT_SECRET`. Deploy with `ENVIRONMENT=production`.

## Threat model & residual risks

pigify is built for a self-hosted install with one owner. Read this before
you expose an instance beyond a network you trust.

- **Trust boundary.** pigify assumes a trusted network, or an external
  forward-auth / reverse proxy in front of it (see *Access control* above).
  The built-in gate decides who gets a session. It is not hardening for an
  internet-facing service.
- **`SECRET_KEY` and the data volume are the high-value secrets.**
  `SECRET_KEY` signs the session cookie, so anyone who holds it can forge a
  session. The `pigify-data` volume holds the SQLite databases, which store
  long-lived credentials unencrypted: demo-invite Spotify refresh tokens in
  the system database, and linked-service credentials such as the Last.fm
  session key in each user's database. A leak of either one means lasting
  access to the Spotify or Last.fm accounts involved. Guard both, and any
  backup of the volume, like passwords.
- **The session cookie carries the Spotify refresh token.** The cookie lasts
  7 days and is `HttpOnly` and `SameSite=Lax`. It is also `Secure` whenever
  `ENVIRONMENT` is anything but `development`. It is **signed, not
  encrypted**: its contents, refresh token included, are base64-encoded JSON
  that whoever holds the cookie can read. A stolen cookie therefore yields
  a refresh token that outlives the session. This holds for an owner's own
  Spotify login, not for a demo-invite session, whose cookie holds no
  refresh token.
- **Demo invites store a refresh token.** A real invite's refresh token is
  kept in the system database, unencrypted, while the invite can still be
  used. It never reaches the guest: their session carries only the invite
  id. It is cleared when the invite is revoked, when an unused invite's
  redeem window ends, and when a redeemed invite's session ends. Until
  then it is exposed to anyone who reads the data volume, which is why a
  real invite must still use a throwaway account.
- **Rate limiting guards upstream quota, not the instance.** The endpoints
  that fan out to Spotify and Last.fm are limited per signed-in user, in
  process memory (see *Upstream load limits* in `docs/ARCHITECTURE.md`).
  Nothing else is limited: requests with no session, every other route,
  and any total across more than one worker or instance, each of which
  keeps its own count. The shipped nginx configs set no limits either. If
  you expose the instance, rate-limit at your reverse proxy.
- **Development-only paths are gated on `ENVIRONMENT`.** The backend refuses
  to boot with `DEV_AUTH_BYPASS=true` unless `ENVIRONMENT=development`, and
  `GET /api/auth/dev/refresh-token` returns 404 in any other environment.
  The backend's own default is `ENVIRONMENT=development`, so set
  `ENVIRONMENT=production`, as `examples/docker-compose.yml` does. Any value
  other than `development` also refuses to boot with the built-in dev
  `SECRET_KEY` or without the Spotify client id and secret.

## Images

CI publishes `ghcr.io/<owner>/pigify-backend` and `-frontend` on `v*` tags.
Authenticate to pull private packages
(`docker login ghcr.io`), then reference those images in your own compose /
orchestration files instead of building locally.

## Re-branding (white-label)

To re-skin pigify — colours, fonts, logo, wordmark, and the pre-login look —
see [`THEMING.md` › Bring your own brand](THEMING.md). It's **build-time**:
edit the brand config + theme and rebuild the frontend image (a no-rebuild
runtime path is a planned future enhancement). The published images carry the
default pigify brand.
