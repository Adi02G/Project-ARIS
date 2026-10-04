"""ARIS Phase 8.13 — Media Stream Resolver Resilience Test Suite.

Verifies:
1. Malformed MediaResult handling
2. Missing / empty source URL handling
3. Non-YouTube source handling
4. Invalid YouTube URL handling
5. yt-dlp exception handling (simulated network down / timeout)
6. Missing stream URL in extraction info
7. Non-HTTPS direct stream URL rejection
8. Extraction failure (None / empty dict returned)
9. Unresolved YouTube watch URL returned mistakenly as direct stream
10. Repeated resolution failures without state poisoning
11. Resolver remains fully reusable afterward for valid requests
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from typing import Any, Dict

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_search import MediaResult
from tools.media_resolver import YouTubeMediaResolver, is_valid_stream_url


class TestMediaResolverResilience(unittest.TestCase):
    """Offline resilience tests for YouTubeMediaResolver using mocked yt-dlp."""

    def setUp(self):
        self.resolver = YouTubeMediaResolver(timeout=2.0)
        self.sample_candidate = MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd",
            source_url="https://www.youtube.com/watch?v=34Na4j8AVgA",
            source_type="youtube",
            duration=230.0,
            metadata={"media_id": "34Na4j8AVgA"},
        )

    def test_01_malformed_media_result(self):
        """1. Passing non-MediaResult types returns None safely."""
        self.assertIsNone(self.resolver.resolve(None))  # type: ignore
        self.assertIsNone(self.resolver.resolve("not a media result"))  # type: ignore
        self.assertIsNone(self.resolver.resolve({"title": "Dict item"}))  # type: ignore
        self.assertFalse(self.resolver.can_resolve(None))  # type: ignore

    def test_02_missing_source_url(self):
        """2. MediaResult with None or empty source_url is safely rejected."""
        empty_url_item = MediaResult(
            title="No URL",
            artist_or_channel="Artist",
            source_url="",
            source_type="youtube",
        )
        self.assertFalse(self.resolver.can_resolve(empty_url_item))
        self.assertIsNone(self.resolver.resolve(empty_url_item))

        whitespace_url_item = MediaResult(
            title="Whitespace URL",
            artist_or_channel="Artist",
            source_url="   ",
            source_type="youtube",
        )
        self.assertIsNone(self.resolver.resolve(whitespace_url_item))

    def test_03_non_youtube_source_url(self):
        """3. Non-YouTube URLs without youtube source_type are rejected."""
        non_yt_item = MediaResult(
            title="Local File",
            artist_or_channel="Artist",
            source_url="https://example.com/audio/song.mp3",
            source_type="local",
        )
        self.assertFalse(self.resolver.can_resolve(non_yt_item))
        self.assertIsNone(self.resolver.resolve(non_yt_item))

    def test_04_invalid_youtube_url(self):
        """4. Malformed or invalid YouTube URL string fails cleanly."""
        bad_yt_item = MediaResult(
            title="Bad URL",
            artist_or_channel="Artist",
            source_url="https://youtube.com/invalid_page",
            source_type="custom",
        )
        # can_resolve might match domain pattern, but resolve handles error
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.side_effect = Exception("Invalid video URL")
            res = self.resolver.resolve(bad_yt_item)
            self.assertIsNone(res)

    def test_05_ytdlp_network_exception(self):
        """5. yt-dlp raising connection/network exception returns None."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.side_effect = ConnectionResetError("Connection refused by peer")
            res = self.resolver.resolve(self.sample_candidate)
            self.assertIsNone(res)

    def test_06_missing_stream_url_in_extraction(self):
        """6. yt-dlp returning dict without direct stream URL returns None."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.return_value = {
                "id": "34Na4j8AVgA",
                "title": "Starboy",
                # 'url' key missing entirely
            }
            res = self.resolver.resolve(self.sample_candidate)
            self.assertIsNone(res)

    def test_07_non_https_stream_url_rejected(self):
        """7. Insecure HTTP stream URL extracted by yt-dlp is rejected."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.return_value = {
                "id": "34Na4j8AVgA",
                "title": "Starboy",
                "url": "http://insecure-cdn.googlevideo.com/videoplayback?expire=123",
            }
            res = self.resolver.resolve(self.sample_candidate)
            self.assertIsNone(res)

    def test_08_extraction_returns_none_or_empty(self):
        """8. yt-dlp returning None or empty dict returns None cleanly."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.return_value = None
            self.assertIsNone(self.resolver.resolve(self.sample_candidate))

            mock_inst.extract_info.return_value = {}
            self.assertIsNone(self.resolver.resolve(self.sample_candidate))

    def test_09_watch_url_returned_as_stream_rejected(self):
        """9. Watch URL returned as direct stream URL is rejected."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.return_value = {
                "id": "34Na4j8AVgA",
                "title": "Starboy",
                "url": "https://www.youtube.com/watch?v=34Na4j8AVgA",
            }
            res = self.resolver.resolve(self.sample_candidate)
            self.assertIsNone(res)

    def test_10_repeated_resolution_failures(self):
        """10. Repeated resolution failures do not crash or corrupt internal resolver state."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst
            mock_inst.extract_info.side_effect = TimeoutError("HTTP timed out")

            for _ in range(5):
                res = self.resolver.resolve(self.sample_candidate)
                self.assertIsNone(res)

    def test_11_resolver_remains_reusable_after_failures(self):
        """11. Resolver resolves valid candidate immediately following simulated failure."""
        with patch("tools.media_resolver.yt_dlp.YoutubeDL") as mock_ydl:
            mock_inst = MagicMock()
            mock_ydl.return_value.__enter__.return_value = mock_inst

            # Step 1: Simulated failure
            mock_inst.extract_info.side_effect = Exception("Temporary DNS failure")
            res_fail = self.resolver.resolve(self.sample_candidate)
            self.assertIsNone(res_fail)

            # Step 2: Restored valid response
            mock_inst.extract_info.side_effect = None
            mock_inst.extract_info.return_value = {
                "id": "34Na4j8AVgA",
                "title": "The Weeknd - Starboy",
                "url": "https://rr3---sn-cvhelnlz.googlevideo.com/videoplayback?expire=1791149",
                "format_id": "140",
                "acodec": "mp4a.40.2",
            }
            res_ok = self.resolver.resolve(self.sample_candidate)
            self.assertIsNotNone(res_ok)
            self.assertEqual(res_ok.source_url, "https://rr3---sn-cvhelnlz.googlevideo.com/videoplayback?expire=1791149")
            self.assertEqual(res_ok.title, "Starboy")


if __name__ == "__main__":
    unittest.main()
