"""Deterministic unit tests for YouTubeMediaSearch (Phase 8.10).

Validates:
A. Interface contract & subclassing
B. Input validation (empty, whitespace, non-string, long queries, limits)
C. yt-dlp invocation options & search target formatting
D. Result mapping into MediaResult contract
E. Strict prohibition of direct audio stream resolution
F. Comprehensive error handling (exceptions, timeouts, malformed results)
G. No-result handling
H. Metadata preservation & provider tags

Zero network calls: uses mock yt_dlp fixtures for deterministic verification.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.media_search import MediaResult, MediaSearchInterface, YouTubeMediaSearch



class TestYouTubeMediaSearch(unittest.TestCase):
    """Deterministic test suite for YouTubeMediaSearch."""

    def setUp(self):
        self.search_provider = YouTubeMediaSearch(timeout=3.0)

    # -------------------------------------------------------------------------
    # A. Interface Contract
    # -------------------------------------------------------------------------
    def test_interface_contract(self):
        """Verify YouTubeMediaSearch is a valid subclass of MediaSearchInterface."""
        self.assertTrue(issubclass(YouTubeMediaSearch, MediaSearchInterface))
        self.assertIsInstance(self.search_provider, MediaSearchInterface)
        self.assertTrue(hasattr(self.search_provider, "search"))
        self.assertTrue(callable(self.search_provider.search))

    # -------------------------------------------------------------------------
    # B. Input Validation
    # -------------------------------------------------------------------------
    def test_input_validation_empty_and_whitespace(self):
        """Empty or whitespace-only queries must return empty list without executing extractor."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl:
            self.assertEqual(self.search_provider.search(""), [])
            self.assertEqual(self.search_provider.search("   "), [])
            self.assertEqual(self.search_provider.search("\t\n "), [])
            mock_ydl.assert_not_called()

    def test_input_validation_non_string(self):
        """Non-string queries must return empty list without executing extractor."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl:
            for invalid_val in [None, 123, 45.6, [], {}, True, object()]:
                self.assertEqual(self.search_provider.search(invalid_val), [])  # type: ignore
            mock_ydl.assert_not_called()

    def test_input_validation_very_long_query(self):
        """Queries exceeding 500 characters must be rejected immediately."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl:
            long_query = "a" * 501
            self.assertEqual(self.search_provider.search(long_query), [])
            mock_ydl.assert_not_called()

    def test_limit_clamping(self):
        """Limits below 1 are clamped to 1; limits exceeding 20 are clamped to 20."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"entries": []}

            # Negative limit -> clamps to 1
            self.search_provider.search("Starboy", limit=-5)
            mock_ydl.extract_info.assert_called_with("ytsearch1:Starboy", download=False)

            # Zero limit -> clamps to 1
            self.search_provider.search("Starboy", limit=0)
            mock_ydl.extract_info.assert_called_with("ytsearch1:Starboy", download=False)

            # Limit > 20 -> clamps to 20
            self.search_provider.search("Starboy", limit=999)
            mock_ydl.extract_info.assert_called_with("ytsearch20:Starboy", download=False)

    # -------------------------------------------------------------------------
    # C. yt-dlp Invocation Behavior & Options
    # -------------------------------------------------------------------------
    def test_ytdlp_options_enforce_flat_and_no_download(self):
        """yt-dlp options must strictly enforce extract_flat=True and skip_download=True."""
        opts = self.search_provider._get_ydl_opts()
        self.assertTrue(opts.get("extract_flat"), "extract_flat must be True to prevent format resolution")
        self.assertTrue(opts.get("skip_download"), "skip_download must be True")
        self.assertTrue(opts.get("quiet"))
        self.assertTrue(opts.get("no_warnings"))
        self.assertTrue(opts.get("noplaylist"))
        self.assertEqual(opts.get("socket_timeout"), 3.0)
        self.assertEqual(opts.get("default_search"), "ytsearch")
        self.assertFalse(opts.get("cachedir"), "cachedir must be False to avoid disk cache leaks")

    # -------------------------------------------------------------------------
    # D. Result Mapping
    # -------------------------------------------------------------------------
    def test_result_mapping_standard_entry(self):
        """Verify accurate mapping from yt-dlp entry dict to MediaResult."""
        fake_entry = {
            "id": "34Na4j8AVgA",
            "title": "The Weeknd - Starboy ft. Daft Punk (Official Music Video)",
            "uploader": "The Weeknd",
            "channel": "The Weeknd",
            "channel_id": "UC0WP5P-ufpRfjbNrmOWwLBQ",
            "duration": 230,
            "url": "https://www.youtube.com/watch?v=34Na4j8AVgA",
            "webpage_url": "https://www.youtube.com/watch?v=34Na4j8AVgA",
            "view_count": 2500000000,
            "thumbnails": [
                {"url": "https://i.ytimg.com/vi/34Na4j8AVgA/default.jpg", "width": 120},
                {"url": "https://i.ytimg.com/vi/34Na4j8AVgA/hq720.jpg", "width": 720},
            ],
        }

        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"entries": [fake_entry]}

            results = self.search_provider.search("Starboy", limit=1)

            self.assertEqual(len(results), 1)
            item = results[0]

            self.assertIsInstance(item, MediaResult)
            self.assertEqual(item.title, "The Weeknd - Starboy ft. Daft Punk (Official Music Video)")
            self.assertEqual(item.artist_or_channel, "The Weeknd")
            self.assertEqual(item.source_url, "https://www.youtube.com/watch?v=34Na4j8AVgA")
            self.assertEqual(item.source_type, "youtube")
            self.assertEqual(item.duration, 230.0)
            self.assertEqual(item.thumbnail_url, "https://i.ytimg.com/vi/34Na4j8AVgA/hq720.jpg")
            self.assertEqual(item.metadata["provider"], "youtube")
            self.assertEqual(item.metadata["media_id"], "34Na4j8AVgA")
            self.assertEqual(item.metadata["webpage_url"], "https://www.youtube.com/watch?v=34Na4j8AVgA")
            self.assertEqual(item.metadata["view_count"], 2500000000)
            self.assertEqual(item.metadata["channel_id"], "UC0WP5P-ufpRfjbNrmOWwLBQ")

    # -------------------------------------------------------------------------
    # E. No Direct Stream Resolution
    # -------------------------------------------------------------------------
    def test_no_direct_stream_resolution(self):
        """source_url MUST be the canonical YouTube webpage URL, NOT a googlevideo stream URL."""
        fake_entry = {
            "id": "dQw4w9WgXcQ",
            "title": "Rick Astley - Never Gonna Give You Up",
            "uploader": "Rick Astley",
            "duration": 212,
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        }

        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"entries": [fake_entry]}

            results = self.search_provider.search("Never gonna give you up")
            self.assertEqual(len(results), 1)
            item = results[0]

            # Verify it is a standard YouTube webpage URL
            self.assertTrue(item.source_url.startswith("https://www.youtube.com/watch?v="))
            self.assertNotIn("googlevideo.com", item.source_url)
            self.assertNotIn("videoplayback", item.source_url)
            self.assertNotIn(".mp3", item.source_url)
            self.assertNotIn(".m4a", item.source_url)
            self.assertNotIn(".opus", item.source_url)

    # -------------------------------------------------------------------------
    # F. Error Handling
    # -------------------------------------------------------------------------
    def test_error_handling_network_exception(self):
        """Network exceptions (e.g. offline, DNS failure, timeout) must return [] cleanly."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.side_effect = Exception("Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>")

            results = self.search_provider.search("Starboy")
            self.assertEqual(results, [])

    def test_error_handling_unexpected_extractor_crash(self):
        """Any unexpected extractor crash must return [] cleanly without leaking tracebacks."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.side_effect = RuntimeError("Fatal parsing error in YouTube JSON")

            results = self.search_provider.search("Queen")
            self.assertEqual(results, [])

    # -------------------------------------------------------------------------
    # G. No-Result & Malformed Result Handling
    # -------------------------------------------------------------------------
    def test_no_results_found(self):
        """When YouTube returns an empty entries list, search must return []."""
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"entries": []}

            results = self.search_provider.search("ZzNonExistentQuery99999zZ")
            self.assertEqual(results, [])

    def test_malformed_entry_handling(self):
        """Malformed entries (missing title, non-dict entries, missing ID) are gracefully skipped."""
        entries = [
            None,                       # not a dict
            "string_entry",             # not a dict
            {"id": "1"},                # missing title
            {"title": ""},              # empty title
            {"title": "Valid Track", "id": "valid123", "uploader": "Artist"}, # valid
        ]

        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"entries": entries}

            results = self.search_provider.search("test")
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].title, "Valid Track")
            self.assertEqual(results[0].source_url, "https://www.youtube.com/watch?v=valid123")

    # -------------------------------------------------------------------------
    # H. Metadata Preservation
    # -------------------------------------------------------------------------
    def test_metadata_preservation(self):
        """Metadata dictionary must preserve media_id, provider, and channel details."""
        fake_entry = {
            "id": "abc123xyz",
            "title": "Bohemian Rhapsody",
            "uploader": "Queen Official",
            "channel": "Queen Official",
            "channel_id": "UC_channel_123",
            "duration": 354,
            "view_count": 1800000000,
        }

        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"entries": [fake_entry]}

            results = self.search_provider.search("Bohemian Rhapsody")
            self.assertEqual(len(results), 1)
            res = results[0]

            self.assertEqual(res.metadata["provider"], "youtube")
            self.assertEqual(res.metadata["media_id"], "abc123xyz")
            self.assertEqual(res.metadata["webpage_url"], "https://www.youtube.com/watch?v=abc123xyz")
            self.assertEqual(res.metadata["channel_id"], "UC_channel_123")
            self.assertEqual(res.metadata["view_count"], 1800000000)


def main():
    suite = unittest.TestLoader().loadTestsFromTestCase(TestYouTubeMediaSearch)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
