"""Spotify connector uses narrow OAuth scopes and exact saved-track results."""

import json
from urllib.request import Request
import unittest

from integrations.spotify import SpotifyConnector, SpotifyError


class MemoryVault:
    def __init__(self, token: str | None = "refresh-token") -> None:
        self.token = token

    def store(self, refresh_token: str) -> None:
        self.token = refresh_token

    def load(self) -> str | None:
        return self.token


class SpotifyConnectorTests(unittest.TestCase):
    def test_searches_liked_songs_and_plays_only_exact_search_result(self) -> None:
        requests: list[Request] = []

        def transport(request: Request, _timeout: int) -> dict[str, object]:
            requests.append(request)
            if request.full_url.endswith("/api/token"):
                return {"access_token": "access-token", "expires_in": 3600}
            if request.full_url.endswith("/me/tracks?limit=50&offset=0"):
                return {
                    "items": [
                        {
                            "track": {
                                "name": "The Search",
                                "uri": "spotify:track:0123456789012345678901",
                                "artists": [{"name": "NF"}],
                            }
                        }
                    ],
                    "total": 1,
                }
            if request.full_url.endswith("/me/player/play"):
                return {}
            self.fail(f"Unexpected Spotify request: {request.full_url}")

        connector = SpotifyConnector(
            client_id="public-client-id",
            token_vault=MemoryVault(),
            transport=transport,
        )
        found = connector.search_saved_tracks({"query": "The Search"})
        self.assertIn("The Search — NF", found)
        self.assertIn("spotify:track:0123456789012345678901", found)
        result = connector.play_saved_track(
            {
                "track_uri": "spotify:track:0123456789012345678901",
                "track_title": "The Search",
                "artist": "NF",
            }
        )
        self.assertIn("Started Spotify playback", result)
        play_request = requests[-1]
        self.assertEqual(play_request.method, "PUT")
        self.assertEqual(json.loads(play_request.data), {"uris": ["spotify:track:0123456789012345678901"]})

    def test_cannot_play_a_track_not_returned_by_saved_song_search(self) -> None:
        connector = SpotifyConnector(client_id="client", token_vault=MemoryVault())
        with self.assertRaisesRegex(SpotifyError, "Search the user's saved tracks first"):
            connector.play_saved_track(
                {
                    "track_uri": "spotify:track:forged",
                    "track_title": "Unknown",
                    "artist": "Unknown",
                }
            )

    def test_missing_client_id_explains_connect_setup(self) -> None:
        connector = SpotifyConnector(client_id=None, token_vault=MemoryVault())
        with self.assertRaisesRegex(SpotifyError, "SPOTIFY_CLIENT_ID"):
            connector.connect({})

    def test_requests_only_library_and_playback_scopes(self) -> None:
        self.assertEqual(
            set(SpotifyConnector.SCOPES.split()),
            {"user-library-read", "user-modify-playback-state"},
        )


if __name__ == "__main__":
    unittest.main()
