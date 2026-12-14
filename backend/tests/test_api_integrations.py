"""Characterization tests for the integrations API (Last.fm focus).

``get_connection`` and the ``lastfm`` module functions are patched on
the integrations module so no real HTTP runs. The enrichment-cache
delete endpoint is exercised against an isolated per-user DB (sync
schema creation + session priming, mirroring the persistence tests):
covers the partial-filter 400, the single-row ``given == 3`` delete,
and the clear-all path.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from app.api import integrations as integ_mod
from app.config import settings
from app.db import engines as db_engines
from app.db import paths as db_paths
from app.db.base import UserBase
from app.db.models import user as _user_models  # noqa: F401  (register tables)
from app.db.models.user import ScrobbleQueueEntry, ServiceConnection
from app.services import scrobbler
from app.services.connections import ConnectionStatus
from app.services.lastfm import LastFMError
from tests._helpers import disposal_lifespan, entered_client

SPOTIFY_ID = "testuser"


def _conn(tier: str, account: str | None = None) -> ConnectionStatus:
    return ConnectionStatus(
        service="lastfm",
        tier=tier,
        display_name="Last.fm",
        connected_account=account,
    )


def _build_test_app() -> FastAPI:
    app = FastAPI(lifespan=disposal_lifespan)
    app.add_middleware(SessionMiddleware, secret_key="test-secret")
    app.include_router(integ_mod.router, prefix="/api/integrations")

    @app.post("/__test__/session")
    async def _set_session(request: Request, payload: dict[str, Any]):
        for k, v in payload.items():
            request.session[k] = v
        return {"ok": True}

    return app


# Stands in for upstream text that must reach the log but never the client.
_LEAK = "internal-detail-api_key=abc123"


class IntegrationsApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self._old_data_dir = settings.DATA_DIR
        self._tmp_dir = tempfile.mkdtemp(prefix="pigify-integ-api-")
        settings.DATA_DIR = self._tmp_dir
        db_engines._user_engines.clear()
        db_engines._system_engine = None

        sync_url = db_paths.user_db_url(SPOTIFY_ID).replace("+aiosqlite", "")
        sync_engine = create_engine(sync_url)
        try:
            UserBase.metadata.create_all(sync_engine)
        finally:
            sync_engine.dispose()

        self.app = _build_test_app()

    def tearDown(self) -> None:
        db_engines._user_engines.clear()
        db_engines._system_engine = None
        settings.DATA_DIR = self._old_data_dir
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    def _client(self, *, authenticated: bool = True) -> TestClient:
        db_engines._user_engines.clear()
        client = entered_client(self, self.app)
        if authenticated:
            r = client.post("/__test__/session", json={"spotify_user_id": SPOTIFY_ID})
            self.assertEqual(r.status_code, 200, r.text)
        return client

    # ----- track-info -----------------------------------------------------

    def test_track_info_happy_path(self) -> None:
        data = {
            "track": {
                "name": "One More Time",
                "artist": {"name": "Daft Punk"},
                "url": "http://lfm/x",
                "playcount": "100",
                "listeners": "50",
                "toptags": {"tag": [{"name": "house", "url": "u"}]},
            }
        }

        with (
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("public"))
            ),
            patch.object(
                integ_mod.lastfm, "get_track_info", AsyncMock(return_value=data)
            ),
        ):
            client = self._client()
            resp = client.get(
                "/api/integrations/lastfm/track-info"
                "?artist=Daft+Punk&track=One+More+Time"
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["name"], "One More Time")
        self.assertEqual(body["playcount"], 100)
        self.assertEqual(body["tags"][0]["name"], "house")

    def test_track_info_tier_none_is_404(self) -> None:
        with patch.object(
            integ_mod, "get_connection", AsyncMock(return_value=_conn("none"))
        ):
            client = self._client()
            resp = client.get("/api/integrations/lastfm/track-info?artist=a&track=b")

        self.assertEqual(resp.status_code, 404)

    def test_track_info_lastfm_error_is_502(self) -> None:
        with (
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("public"))
            ),
            patch.object(
                integ_mod.lastfm,
                "get_track_info",
                AsyncMock(side_effect=LastFMError(_LEAK)),
            ),
            self.assertLogs("app.api.integrations", level="ERROR") as logs,
        ):
            client = self._client()
            resp = client.get("/api/integrations/lastfm/track-info?artist=a&track=b")

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["detail"], "Last.fm request failed")
        self.assertNotIn(_LEAK, resp.text)
        self.assertIn(_LEAK, logs.records[0].exc_text or "")

    # ----- similar --------------------------------------------------------

    def test_similar_happy_path(self) -> None:
        sim = [
            {
                "name": "Aerodynamic",
                "artist": {"name": "Daft Punk"},
                "url": "http://lfm/y",
                "match": "0.9",
            }
        ]

        with (
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("public"))
            ),
            patch.object(
                integ_mod.lastfm, "get_similar_tracks", AsyncMock(return_value=sim)
            ),
        ):
            client = self._client()
            resp = client.get("/api/integrations/lastfm/similar?artist=a&track=b")

        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body[0]["name"], "Aerodynamic")
        self.assertEqual(body[0]["match"], 0.9)

    def test_similar_lastfm_error_is_502(self) -> None:
        with (
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("public"))
            ),
            patch.object(
                integ_mod.lastfm,
                "get_similar_tracks",
                AsyncMock(side_effect=LastFMError(_LEAK)),
            ),
            self.assertLogs("app.api.integrations", level="ERROR") as logs,
        ):
            client = self._client()
            resp = client.get("/api/integrations/lastfm/similar?artist=a&track=b")

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["detail"], "Last.fm request failed")
        self.assertNotIn(_LEAK, resp.text)
        self.assertIn(_LEAK, logs.records[0].exc_text or "")

    # ----- callback -------------------------------------------------------

    def test_lastfm_callback_auth_error_is_generic_502(self) -> None:
        with (
            patch.object(
                integ_mod.lastfm,
                "get_session",
                AsyncMock(side_effect=LastFMError(_LEAK)),
            ),
            self.assertLogs("app.api.integrations", level="ERROR") as logs,
        ):
            client = self._client()
            resp = client.get(
                "/api/integrations/lastfm/callback?token=t", follow_redirects=False
            )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["detail"], "Last.fm auth failed")
        self.assertNotIn(_LEAK, resp.text)
        self.assertIn(_LEAK, logs.records[0].exc_text or "")

    # ----- combined track-detail -----------------------------------------

    def test_combined_detail_omits_disabled_connections(self) -> None:
        """A provider at tier ``none`` (Last.fm off) must not appear in the
        payload's ``connections`` map, nor leak a top-level object — so the
        raw view shows nothing for a disabled provider."""
        track = {
            "id": "tid",
            "name": "Song",
            "artists": [{"name": "Artist"}],
            "album": {"name": "Album", "release_date": "2020"},
            "duration_ms": 1000,
            "explicit": False,
            "external_ids": {},
            "external_urls": {"spotify": "http://x"},
        }
        conns = {
            "spotify": ConnectionStatus(
                service="spotify",
                tier="authenticated",
                display_name="Spotify",
                connected_account="me",
            ),
            "lastfm": _conn("none"),
        }

        with (
            patch.object(
                integ_mod, "get_all_connections", AsyncMock(return_value=conns)
            ),
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("none"))
            ),
            patch.object(
                integ_mod.SpotifyService,
                "get_track",
                AsyncMock(return_value=track),
            ),
            patch.object(
                integ_mod.musicbrainz,
                "resolve_spotify_track",
                AsyncMock(return_value=None),
            ),
            patch.object(
                integ_mod.wikipedia,
                "resolve_song_article",
                AsyncMock(return_value=None),
            ),
        ):
            client = self._client()
            client.post("/__test__/session", json={"access_token": "tok"})
            resp = client.get("/api/integrations/track-detail/tid")

        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertIn("spotify", body["connections"])
        self.assertNotIn("lastfm", body["connections"])
        self.assertNotIn("lastfm", body)

    def test_combined_detail_lastfm_error_hides_exception_text(self) -> None:
        """#135 - a failed Last.fm lookup inside the 200 track-detail body
        carries fixed text; the upstream error reaches only the log."""
        track = {
            "id": "tid",
            "name": "Song",
            "artists": [{"name": "Artist"}],
            "album": {"name": "Album"},
            "external_ids": {},
            "external_urls": {},
        }

        with (
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("public"))
            ),
            patch.object(
                integ_mod.SpotifyService, "get_track", AsyncMock(return_value=track)
            ),
            patch.object(
                integ_mod.lastfm,
                "get_track_info",
                AsyncMock(side_effect=LastFMError(_LEAK)),
            ),
            patch.object(
                integ_mod.lastfm, "get_similar_tracks", AsyncMock(return_value=[])
            ),
            self.assertLogs("app.api.integrations", level="ERROR") as logs,
        ):
            client = self._client()
            client.post("/__test__/session", json={"access_token": "tok"})
            resp = client.get("/api/integrations/track-detail/tid?sections=lastfm")

        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["lastfm"]["error"], "Last.fm request failed")
        self.assertNotIn(_LEAK, resp.text)
        self.assertIn(_LEAK, "\n".join(logs.output))

    def test_combined_detail_sections_param_scopes_response(self) -> None:
        """`sections=base` returns only the header + connections and touches no
        provider; requesting one provider returns just that section — so the UI
        can load each independently."""
        track = {
            "id": "tid",
            "name": "Song",
            "artists": [{"name": "Artist"}],
            "album": {"name": "Album", "release_date": "2020"},
            "duration_ms": 1000,
            "explicit": False,
            "external_ids": {},
            "external_urls": {"spotify": "http://x"},
        }
        conns = {
            "spotify": ConnectionStatus(
                service="spotify",
                tier="authenticated",
                display_name="Spotify",
                connected_account="me",
            ),
            "lastfm": _conn("none"),
        }
        mb_summary = {"mbid": "mbid-1", "isrcs": [], "releases": [], "tags": []}

        with (
            patch.object(
                integ_mod, "get_all_connections", AsyncMock(return_value=conns)
            ),
            patch.object(
                integ_mod, "get_connection", AsyncMock(return_value=_conn("none"))
            ),
            patch.object(
                integ_mod.SpotifyService,
                "get_track",
                AsyncMock(return_value=track),
            ),
            patch.object(
                integ_mod.musicbrainz,
                "resolve_spotify_track",
                AsyncMock(return_value=mb_summary),
            ) as mb_mock,
            patch.object(
                integ_mod.wikipedia,
                "resolve_song_article",
                AsyncMock(return_value=None),
            ) as wiki_mock,
        ):
            client = self._client()
            client.post("/__test__/session", json={"access_token": "tok"})
            base = client.get("/api/integrations/track-detail/tid?sections=base").json()
            # The base request must not fetch any provider.
            mb_mock.assert_not_called()
            wiki_mock.assert_not_called()
            mb = client.get(
                "/api/integrations/track-detail/tid?sections=musicbrainz"
            ).json()

        # base: header + connections only, no provider sections.
        self.assertIn("spotify", base)
        self.assertIn("connections", base)
        self.assertNotIn("musicbrainz", base)
        self.assertNotIn("wikipedia", base)
        # musicbrainz request: just that section, no base.
        self.assertIn("musicbrainz", mb)
        self.assertNotIn("spotify", mb)
        self.assertEqual(mb["musicbrainz"]["mbid"], "mbid-1")

    # ----- enrichment-cache delete validation -----------------------------

    def test_cache_delete_requires_auth(self) -> None:
        client = self._client(authenticated=False)
        resp = client.delete("/api/integrations/enrichment-cache")
        self.assertEqual(resp.status_code, 401)

    def test_cache_delete_partial_filter_is_400(self) -> None:
        # Only one of (provider, kind, key) given → 0 < given < 3 → 400.
        client = self._client()
        resp = client.delete("/api/integrations/enrichment-cache?provider=lastfm")
        self.assertEqual(resp.status_code, 400)

    def test_cache_delete_single_row_given_three(self) -> None:
        client = self._client()
        resp = client.delete(
            "/api/integrations/enrichment-cache"
            "?provider=lastfm&kind=track-info&key=daft|one"
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["scope"], "row")
        # Nothing cached, so zero rows removed — but the path is exercised.
        self.assertEqual(body["deleted"], 0)

    def test_cache_delete_clear_all(self) -> None:
        client = self._client()
        resp = client.delete("/api/integrations/enrichment-cache")
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["scope"], "all")

    # ----- enrichment-cache TTL settings ----------------------------------

    def test_cache_settings_default_then_persist(self) -> None:
        client = self._client()
        # Unset → the repository default, with the UI bounds.
        resp = client.get("/api/integrations/enrichment-cache/settings")
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["ttl_days"], 7)
        self.assertEqual(body["min_days"], 0)
        self.assertEqual(body["max_days"], 30)

        # Persist a new value and read it back on a fresh client/session.
        put = client.put(
            "/api/integrations/enrichment-cache/settings", json={"ttl_days": 0}
        )
        self.assertEqual(put.status_code, 200, put.text)
        self.assertEqual(put.json()["ttl_days"], 0)

        client2 = self._client()
        again = client2.get("/api/integrations/enrichment-cache/settings")
        self.assertEqual(again.json()["ttl_days"], 0)

    def test_cache_settings_rejects_out_of_range(self) -> None:
        client = self._client()
        resp = client.put(
            "/api/integrations/enrichment-cache/settings", json={"ttl_days": 99}
        )
        self.assertEqual(resp.status_code, 422)

    def test_cache_settings_requires_auth(self) -> None:
        client = self._client(authenticated=False)
        resp = client.get("/api/integrations/enrichment-cache/settings")
        self.assertEqual(resp.status_code, 401)

    # ----- Last.fm scrobble queue -----------------------------------------

    def _seed_lastfm_queue(self, *, queued: bool = True) -> None:
        sync_url = db_paths.user_db_url(SPOTIFY_ID).replace("+aiosqlite", "")
        sync_engine = create_engine(sync_url)
        try:
            with Session(sync_engine) as session:
                session.add(
                    ServiceConnection(
                        service="lastfm",
                        account_name="someuser",
                        credentials={"session_key": "sk"},
                    )
                )
                if queued:
                    session.add(
                        ScrobbleQueueEntry(
                            artist="Daft Punk", track="Da Funk", timestamp=1
                        )
                    )
                session.commit()
        finally:
            sync_engine.dispose()

    def _read_lastfm_routes(self) -> dict[str, Any]:
        """Every route that returns a stored Last.fm `last_error`, read with
        Last.fm configured so the connection is not dropped at tier "none"."""
        track = {"id": "tid", "name": "Da Funk", "artists": [{"name": "Daft Punk"}]}
        with (
            patch.object(settings, "LASTFM_API_KEY", "key"),
            patch.object(settings, "LASTFM_SHARED_SECRET", "secret"),
            patch.object(
                integ_mod.SpotifyService, "get_track", AsyncMock(return_value=track)
            ),
        ):
            client = self._client()
            client.post("/__test__/session", json={"access_token": "tok"})
            return {
                "queue": client.get("/api/integrations/lastfm/queue"),
                "status": client.get("/api/integrations/lastfm/status"),
                "connections": client.get("/api/integrations/connections"),
                "track-detail": client.get(
                    "/api/integrations/track-detail/tid?sections=base"
                ),
            }

    def _assert_scrobble_failure_hidden(
        self, upstream: str, shown: str
    ) -> dict[str, Any]:
        """#160 - a failed scrobble's exception text is stored as `last_error`
        and read back by the queue, flush, status, connections and
        track-detail endpoints."""
        self._seed_lastfm_queue()

        with (
            patch.object(
                integ_mod.scrobbler.lastfm,
                "scrobble",
                AsyncMock(side_effect=LastFMError(upstream)),
            ),
            self.assertLogs("app.services.scrobbler", level="WARNING") as logs,
        ):
            flush = self._client().post("/api/integrations/lastfm/queue/flush")
            reads = self._read_lastfm_routes()

            self.assertEqual(flush.status_code, 200, flush.text)
            for name, resp in {"flush": flush, **reads}.items():
                self.assertEqual(resp.status_code, 200, (name, resp.text))
                self.assertNotIn(_LEAK, resp.text, name)
            self.assertEqual(flush.json()["error"], shown)
            self.assertEqual(reads["queue"].json()["entries"][0]["last_error"], shown)

        self.assertIn(_LEAK, "\n".join(logs.output))
        return reads

    def test_scrobble_failure_text_stays_in_the_log(self) -> None:
        self._assert_scrobble_failure_hidden(_LEAK, "Last.fm scrobble failed.")

    def test_auth_fatal_scrobble_failure_text_stays_in_the_log(self) -> None:
        shown = "Session key no longer valid."
        reads = self._assert_scrobble_failure_hidden(f"Last.fm error 9: {_LEAK}", shown)

        # The connection's own `last_error` is set on this path, so these
        # reads are not passing for want of a value.
        self.assertEqual(reads["status"].json()["connection"]["last_error"], shown)
        self.assertEqual(reads["connections"].json()["lastfm"]["last_error"], shown)
        self.assertEqual(
            reads["track-detail"].json()["connections"]["lastfm"]["last_error"],
            shown,
        )

    def test_first_attempt_failure_text_stays_in_the_log(self) -> None:
        """#160 - the player poll's own scrobble attempt, not the queue retry,
        writes the connection's `last_error` when it fails."""
        self._seed_lastfm_queue(queued=False)
        request = MagicMock()
        request.session = {"spotify_user_id": SPOTIFY_ID}
        item = {
            "id": "spot123",
            "name": "Da Funk",
            "artists": [{"name": "Daft Punk"}],
            "duration_ms": 600_000,
        }

        async def _poll() -> None:
            try:
                await scrobbler.process_state(
                    request, {"is_playing": True, "item": item}
                )
            finally:
                await db_engines.dispose_all()

        with (
            patch.object(scrobbler, "_should_scrobble", return_value=True),
            patch.object(scrobbler.lastfm, "update_now_playing", AsyncMock()),
            patch.object(
                scrobbler.lastfm, "scrobble", AsyncMock(side_effect=LastFMError(_LEAK))
            ),
            self.assertLogs("app.services.scrobbler", level="WARNING") as logs,
        ):
            asyncio.run(_poll())
            reads = self._read_lastfm_routes()

            for name, resp in reads.items():
                self.assertNotIn(_LEAK, resp.text, name)
            self.assertEqual(
                reads["status"].json()["connection"]["last_error"],
                "Last.fm scrobble failed.",
            )

        self.assertIn(_LEAK, "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
