"""
Application configuration using Pydantic settings.
"""

from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRET_KEY = "dev-secret-key-change-in-production"


def read_secret_file(secret_path: str) -> str | None:
    """
    Read a secret from Docker secrets file or return None if not found.
    """
    path = Path(secret_path)
    if path.exists():
        return path.read_text().strip()
    return None


class Settings(BaseSettings):
    """Application settings."""

    # Spotify API Configuration
    SPOTIFY_CLIENT_ID: str = ""
    SPOTIFY_CLIENT_SECRET: str = ""
    # The host-facing URLs (Spotify redirect, frontend, backend, Last.fm
    # callback) are DERIVED from FRONTEND_PORT / BACKEND_PORT when left
    # empty — see _derive_host_urls — so changing the .env port updates
    # them all. Set any explicitly to override (e.g. a real domain in
    # prod). Use 127.0.0.1, NOT localhost: Spotify rejects localhost
    # redirect URIs as insecure (policy since 2025-04); the result must
    # match the URI registered in the Spotify dashboard.
    SPOTIFY_REDIRECT_URI: str = ""

    # Docker-secrets support: when a *_FILE path is set and readable, its
    # contents override the matching value above (so the secret stays out of
    # the environment / process listing). See docker/docker-compose.yml.
    # The Last.fm pair is optional — left unset (empty placeholder secret)
    # the feature simply stays off.
    SPOTIFY_CLIENT_ID_FILE: str = ""
    SPOTIFY_CLIENT_SECRET_FILE: str = ""
    SECRET_KEY_FILE: str = ""
    LASTFM_API_KEY_FILE: str = ""
    LASTFM_SHARED_SECRET_FILE: str = ""
    # Non-secret config that may also be supplied via a file (file wins),
    # so deployers can source everything uniformly: the access allowlist and
    # the dev-bypass identity/token.
    ALLOWED_SPOTIFY_IDS_FILE: str = ""
    DEV_SPOTIFY_ID_FILE: str = ""
    DEV_SPOTIFY_REFRESH_TOKEN_FILE: str = ""

    # Last.fm API Configuration (optional)
    # When unset, Last.fm features are hidden entirely (per the graceful
    # degradation policy). When set without a per-user session, only public
    # methods (tags / similar / global playcounts) are available.
    LASTFM_API_KEY: str = ""
    LASTFM_SHARED_SECRET: str = ""
    LASTFM_CALLBACK_URI: str = ""

    # Scrobbling thresholds (Last.fm spec):
    # scrobble after the track has played for >= 50% of its length OR >= 4 minutes,
    # whichever comes first, and only for tracks longer than 30 seconds.
    SCROBBLE_MIN_TRACK_SEC: int = 30
    SCROBBLE_MIN_PLAYED_SEC: int = 240

    # Background scrobble retry loop. Runs across every known user DB and
    # drains entries whose backoff has elapsed. Set to 0 to disable.
    SCROBBLE_RETRY_INTERVAL_SEC: int = 300  # 5 minutes
    # Exponential backoff parameters for failed scrobble deliveries.
    # next_attempt_at = now + min(BASE * 2^(attempts-1), MAX).
    SCROBBLE_RETRY_BASE_SEC: int = 60
    SCROBBLE_RETRY_MAX_SEC: int = 3600  # cap at 1 hour

    # Application Configuration
    SECRET_KEY: str = _INSECURE_SECRET_KEY
    # Host-side ports the browser reaches the stack on; the Compose port
    # mappings use them too. The host-facing URLs above default to
    # https://127.0.0.1:<FRONTEND_PORT> (see _derive_host_urls), so the
    # redirect follows the .env port instead of a hard-coded value.
    FRONTEND_PORT: int = 8080
    BACKEND_PORT: int = 8000
    BACKEND_URL: str = ""
    FRONTEND_URL: str = ""
    ENVIRONMENT: str = "development"

    # Local-development auth bypass. Skips the Spotify OAuth round-trip so
    # iterating locally doesn't require logging in each time. ONLY honoured
    # when ENVIRONMENT == "development": the validator below refuses to boot
    # if it is enabled anywhere else, so it can never weaken a real
    # deployment. With DEV_SPOTIFY_REFRESH_TOKEN set, the bypass logs you in
    # as that real Spotify account (real data, no round-trip); without it, it
    # seeds a UI-only placeholder identity (DEV_SPOTIFY_ID).
    DEV_AUTH_BYPASS: bool = False
    DEV_SPOTIFY_ID: str = "dev-user"
    DEV_SPOTIFY_REFRESH_TOKEN: str = ""

    # Built-in access gate. ON by default and fail-closed: out of the box,
    # only Spotify accounts in ALLOWED_SPOTIFY_IDS may establish a session,
    # and an empty allowlist denies everyone — so a fresh install is locked
    # until you add your own Spotify id, never accidentally wide open. Set
    # BUILTIN_AUTH_ENABLED=false only when an external forward-auth proxy
    # gates access instead (see docs/DEPLOYMENT.md). The allowlist is a
    # comma-separated string so it sets cleanly from an env var; read it via
    # the parsed `allowed_spotify_ids` property.
    BUILTIN_AUTH_ENABLED: bool = True
    ALLOWED_SPOTIFY_IDS: str = ""

    # Concurrency caps for outbound API hydration during recipe resolution.
    # Tunable via env so we can dial up if Spotify/Last.fm tolerate more.
    LASTFM_HYDRATE_CONCURRENCY: int = 10
    PLAYLIST_FETCH_CONCURRENCY: int = 8
    # Most playlists one recipe source may read: `all_playlists` stops paging
    # past it and a `playlists:` list longer than it is refused, rather than
    # walking the whole library. 0 means no cap; negative is refused at load.
    RECIPE_MAX_PLAYLISTS: int = 200

    # Per-user rate limits on the endpoints that fan out to Spotify/Last.fm:
    # requests allowed per RATE_LIMIT_WINDOW_SEC, counted in process (one
    # worker per instance). Over the limit gets a 429 with Retry-After. Set
    # a limit to 0 to turn it off; negative is refused at load.
    RATE_LIMIT_WINDOW_SEC: int = 60
    # Recipe resolve, play, play-adhoc and materialize share one budget.
    RATE_LIMIT_RECIPE_RESOLVE: int = 10
    RATE_LIMIT_PLAYLIST_HYDRATE: int = 30
    RATE_LIMIT_PLAYLIST_QUEUE: int = 20
    # Only GET /api/playlists/{id}/tracks?all=true; the UI calls it on every
    # playlist open.
    RATE_LIMIT_PLAYLIST_TRACKS_ALL: int = 30

    # Per-user DB engines are cached forever today; cap so a long-running
    # process with many users doesn't accumulate engines (and FDs) without
    # bound. Least-recently-used engines are disposed when the cap is hit.
    USER_ENGINE_CACHE_MAX: int = 256

    # Persistent storage configuration.
    # In Docker this is a mounted volume set via the DATA_DIR env var
    # (e.g. /data). Locally we default to <repo>/docker/data — resolved from
    # this file's location (backend/app/config.py -> repo root), NOT the
    # current working directory, so it lands in the same gitignored place no
    # matter where uvicorn is launched from.
    DATA_DIR: str = str(Path(__file__).resolve().parents[2] / "docker" / "data")
    # Override the system-DB URL (e.g. to point at Postgres). When unset
    # the system DB is a SQLite file `pigify.db` inside DATA_DIR.
    SYSTEM_DATABASE_URL: str = ""
    # Optional per-user override. When set (e.g. a Postgres URL with a
    # `{spotify_id}` placeholder) replaces the per-user SQLite file.
    USER_DATABASE_URL_TEMPLATE: str = ""
    DB_ECHO: bool = False
    # Log a warning when a query takes longer than this many milliseconds.
    DB_SLOW_QUERY_MS: int = 250

    # CORS Configuration. The nginx frontend origin
    # (https://127.0.0.1:<FRONTEND_PORT>) is added by _derive_host_urls and is
    # same-origin in the container setup; the http://127.0.0.1:5000 origin
    # covers local `vite` dev where the SPA and API are on separate ports.
    CORS_ORIGINS: list[str] = [
        "http://127.0.0.1:5000",
    ]
    # Optional regex for additional allowed origins (matched with re.fullmatch
    # by Starlette). Empty by default; set it for other deployment topologies
    # (e.g. a public domain behind a reverse proxy).
    CORS_ORIGIN_REGEX: str = ""

    model_config = SettingsConfigDict(
        env_file=".env", case_sensitive=True, extra="allow"
    )

    @model_validator(mode="after")
    def _derive_host_urls(self) -> "Settings":
        # Build the host URLs from FRONTEND_PORT / BACKEND_PORT unless set
        # explicitly, so changing the .env port updates the OAuth redirect,
        # the post-login redirect, the Last.fm callback, and CORS origin
        # together instead of hard-coding the port in each.
        frontend = f"https://127.0.0.1:{self.FRONTEND_PORT}"
        if not self.FRONTEND_URL:
            self.FRONTEND_URL = frontend
        if not self.SPOTIFY_REDIRECT_URI:
            self.SPOTIFY_REDIRECT_URI = f"{frontend}/api/auth/spotify/callback"
        if not self.LASTFM_CALLBACK_URI:
            self.LASTFM_CALLBACK_URI = f"{frontend}/api/integrations/lastfm/callback"
        if not self.BACKEND_URL:
            self.BACKEND_URL = f"http://127.0.0.1:{self.BACKEND_PORT}"
        if frontend not in self.CORS_ORIGINS:
            self.CORS_ORIGINS = [frontend, *self.CORS_ORIGINS]
        return self

    @model_validator(mode="after")
    def _load_secret_files(self) -> "Settings":
        # A *_FILE path (Docker secret) overrides the matching plain value
        # when the file exists and is non-empty. Runs before
        # _require_secret_key_outside_dev so a file-provided SECRET_KEY
        # satisfies that check.
        file_backed = (
            ("SPOTIFY_CLIENT_ID_FILE", "SPOTIFY_CLIENT_ID"),
            ("SPOTIFY_CLIENT_SECRET_FILE", "SPOTIFY_CLIENT_SECRET"),
            ("SECRET_KEY_FILE", "SECRET_KEY"),
            ("LASTFM_API_KEY_FILE", "LASTFM_API_KEY"),
            ("LASTFM_SHARED_SECRET_FILE", "LASTFM_SHARED_SECRET"),
            ("ALLOWED_SPOTIFY_IDS_FILE", "ALLOWED_SPOTIFY_IDS"),
            ("DEV_SPOTIFY_ID_FILE", "DEV_SPOTIFY_ID"),
            ("DEV_SPOTIFY_REFRESH_TOKEN_FILE", "DEV_SPOTIFY_REFRESH_TOKEN"),
        )

        for file_attr, target_attr in file_backed:
            file_path = getattr(self, file_attr)
            if not file_path:
                continue

            value = read_secret_file(file_path)
            if value:
                setattr(self, target_attr, value)

        return self

    @model_validator(mode="after")
    def _require_secret_key_outside_dev(self) -> "Settings":
        # Same test as the cookie and dev-endpoint checks: anything that is
        # not development (staging included) is treated as a deployment.
        if (
            self.ENVIRONMENT.lower() != "development"
            and self.SECRET_KEY == _INSECURE_SECRET_KEY
        ):
            raise ValueError(
                "SECRET_KEY must be set to a strong, unique value outside "
                "development (refusing to boot with the built-in default)."
            )
        return self

    @model_validator(mode="after")
    def _require_spotify_credentials_outside_dev(self) -> "Settings":
        # The Spotify client id/secret may come from a file OR .env, so the
        # compose no longer forces them as required Docker secrets. Re-assert
        # the fail-fast here: a deployment must not boot without them, or OAuth
        # would only fail later, at sign-in. (Runs after _load_secret_files,
        # so a file-provided value counts.)
        if self.ENVIRONMENT.lower() != "development" and not (
            self.SPOTIFY_CLIENT_ID and self.SPOTIFY_CLIENT_SECRET
        ):
            raise ValueError(
                "SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET must be set outside "
                "development (via .env or a *_FILE secret); refusing to boot "
                "without them."
            )
        return self

    @model_validator(mode="after")
    def _limits_not_negative(self) -> "Settings":
        # 0 already means "off" for each of these, so a negative value has no
        # meaning of its own; refuse it rather than guess.
        for name in (
            "RECIPE_MAX_PLAYLISTS",
            "RATE_LIMIT_RECIPE_RESOLVE",
            "RATE_LIMIT_PLAYLIST_HYDRATE",
            "RATE_LIMIT_PLAYLIST_QUEUE",
            "RATE_LIMIT_PLAYLIST_TRACKS_ALL",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be 0 (off) or a positive number.")
        return self

    @model_validator(mode="after")
    def _dev_bypass_only_in_development(self) -> "Settings":
        # Fail closed: the auth bypass must never be reachable outside local
        # development. Enabling it in any other environment aborts boot.
        if self.DEV_AUTH_BYPASS and self.ENVIRONMENT.lower() != "development":
            raise ValueError(
                "DEV_AUTH_BYPASS may only be enabled when ENVIRONMENT=development "
                "(refusing to boot: the dev auth bypass must never run outside "
                "local development)."
            )
        return self

    @property
    def allowed_spotify_ids(self) -> list[str]:
        """The configured allowlist, parsed from the comma-separated string."""
        return [s.strip() for s in self.ALLOWED_SPOTIFY_IDS.split(",") if s.strip()]


settings = Settings()
