"""Deterministic unit tests for MediaResolverInterface, MockMediaResolver, and YouTubeMediaResolver (Phase 8.11).

Validates:
A. Interface contract & subclassing
B. Valid MockMediaResolver result
C. Empty input (None, empty source_url, empty title)
D. Invalid input (non-MediaResult objects, wrong types)
E. Malformed MediaResult
F. Resolver failure simulation & graceful None returns
G. Metadata preservation & enrichment without mutating original MediaResult
H. Direct HTTPS stream validation
I. Rejection of non-HTTPS stream URLs
J. Rejection of YouTube watch URLs returned as stream
K. Strict no-filesystem-download verification
L. Thread safety and concurrency

Zero network calls: uses mock yt_dlp fixtures for deterministic offline verification.
"""

import os
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.media_resolver import (
    MediaResolverInterface,
    MockMediaResolver,
    YouTubeMediaResolver,
    is_valid_stream_url,
)
from tools.media_search import MediaResult


class TestMediaResolver(unittest.TestCase):
    """Deterministic test suite for MediaResolver components."""

    def setUp(self):
        self.mock_resolver = MockMediaResolver()
        self.youtube_resolver = YouTubeMediaResolver(timeout=3.0)

    # -------------------------------------------------------------------------
    # A. Interface Contract
    # -------------------------------------------------------------------------
    def test_interface_contract(self):
        """Verify subclassing and abstract interface compliance."""
        self.assertTrue(issubclass(MockMediaResolver, MediaResolverInterface))
        self.assertTrue(issubclass(YouTubeMediaResolver, MediaResolverInterface))
        self.assertIsInstance(self.mock_resolver, MediaResolverInterface)
        self.assertIsInstance(self.youtube_resolver, MediaResolverInterface)
        self.assertTrue(hasattr(self.mock_resolver, "resolve"))
        self.assertTrue(hasattr(self.mock_resolver, "can_resolve"))
        self.assertTrue(hasattr(self.youtube_resolver, "resolve"))
        self.assertTrue(hasattr(self.youtube_resolver, "can_resolve"))

    # -------------------------------------------------------------------------
    # B. Valid MockMediaResolver Result
    # -------------------------------------------------------------------------
    def test_valid_mock_resolver_result(self):
        """MockMediaResolver resolves candidate to predictable HTTPS audio URL."""
        candidate = MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd",
            source_url="https://www.youtube.com/watch?v=34Na4j8AVgA",
            source_type="youtube",
            duration=230.0,
            metadata={"media_id": "34Na4j8AVgA"},
        )

        resolved = self.mock_resolver.resolve(candidate)
        self.assertIsNotNone(resolved)
        assert resolved is not None  # for type checker

        self.assertEqual(resolved.title, "Starboy")
        self.assertEqual(resolved.artist_or_channel, "The Weeknd")
        self.assertEqual(resolved.source_type, "youtube")
        self.assertEqual(resolved.duration, 230.0)
        self.assertTrue(resolved.source_url.startswith("https://"))
        self.assertEqual(resolved.source_url, "https://mock.aris.local/streams/34Na4j8AVgA_audio.m4a")

        # Verify metadata enrichment
        self.assertEqual(resolved.metadata["webpage_url"], "https://www.youtube.com/watch?v=34Na4j8AVgA")
        self.assertEqual(resolved.metadata["stream_url"], resolved.source_url)
        self.assertTrue(resolved.metadata["is_resolved"])
        self.assertTrue(resolved.metadata["is_stream"])
        self.assertEqual(resolved.metadata["format_id"], "mock_audio_140")

        # Verify original candidate was NOT mutated
        self.assertEqual(candidate.source_url, "https://www.youtube.com/watch?v=34Na4j8AVgA")
        self.assertNotIn("is_resolved", candidate.metadata)

    # -------------------------------------------------------------------------
    # C. Empty Input Handling
    # -------------------------------------------------------------------------
    def test_empty_input_handling(self):
        """None or empty candidates must safely return None without throwing exceptions."""
        self.assertIsNone(self.mock_resolver.resolve(None))  # type: ignore
        self.assertIsNone(self.youtube_resolver.resolve(None))  # type: ignore

        # Empty source_url
        empty_url = MediaResult(title="Test", artist_or_channel="Artist", source_url="", source_type="youtube")
        self.assertIsNone(self.mock_resolver.resolve(empty_url))
        self.assertIsNone(self.youtube_resolver.resolve(empty_url))

        # Whitespace source_url
        ws_url = MediaResult(title="Test", artist_or_channel="Artist", source_url="   ", source_type="youtube")
        self.assertIsNone(self.mock_resolver.resolve(ws_url))
        self.assertIsNone(self.youtube_resolver.resolve(ws_url))

    # -------------------------------------------------------------------------
    # D. Invalid Input Handling
    # -------------------------------------------------------------------------
    def test_invalid_input_handling(self):
        """Non-MediaResult types must return None."""
        for invalid in ["http://example.com", 12345, [], {}, object(), True]:
            self.assertIsNone(self.mock_resolver.resolve(invalid))  # type: ignore
            self.assertIsNone(self.youtube_resolver.resolve(invalid))  # type: ignore

    # -------------------------------------------------------------------------
    # E. Malformed MediaResult Handling
    # -------------------------------------------------------------------------
    def test_malformed_media_result(self):
        """Candidates with missing titles or non-string URLs must return None."""
        bad_title = MediaResult(title="", artist_or_channel="Artist", source_url="https://youtube.com/watch?v=123", source_type="youtube")
        self.assertIsNone(self.mock_resolver.resolve(bad_title))

        bad_source = MediaResult(title="Title", artist_or_channel="Artist", source_url=None, source_type="youtube")  # type: ignore
        self.assertIsNone(self.mock_resolver.resolve(bad_source))

    # -------------------------------------------------------------------------
    # F. Resolver Failure Handling
    # -------------------------------------------------------------------------
    def test_mock_resolver_failure_simulation(self):
        """MockMediaResolver failure controls return None cleanly."""
        failing_resolver = MockMediaResolver(simulate_failure=True)
        candidate = MediaResult(title="Song", artist_or_channel="Band", source_url="https://youtube.com/watch?v=abc", source_type="youtube")
        self.assertIsNone(failing_resolver.resolve(candidate))

        selective_failing = MockMediaResolver(fail_queries=["Failed Track"])
        self.assertIsNone(selective_failing.resolve(MediaResult(title="Failed Track", artist_or_channel="Band", source_url="https://youtube.com/watch?v=abc", source_type="youtube")))
        self.assertIsNotNone(selective_failing.resolve(MediaResult(title="Good Track", artist_or_channel="Band", source_url="https://youtube.com/watch?v=abc", source_type="youtube")))

    def test_youtube_resolver_extraction_exception(self):
        """Network, timeout, or extractor exceptions in yt-dlp return None cleanly."""
        candidate = MediaResult(title="Song", artist_or_channel="Band", source_url="https://www.youtube.com/watch?v=34Na4j8AVgA", source_type="youtube")

        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.side_effect = Exception("HTTP 403: Forbidden - Bot detection")

            resolved = self.youtube_resolver.resolve(candidate)
            self.assertIsNone(resolved, "Resolver must return None on extraction failure")

    # -------------------------------------------------------------------------
    # G. Metadata Preservation & Enrichment
    # -------------------------------------------------------------------------
    def test_youtube_resolver_metadata_preservation(self):
        """YouTubeMediaResolver preserves existing metadata and adds format/expiry details."""
        candidate = MediaResult(
            title="Starboy",
            artist_or_channel="The Weeknd",
            source_url="https://www.youtube.com/watch?v=34Na4j8AVgA",
            source_type="youtube",
            duration=230.0,
            metadata={"initial_tag": "test_tag", "media_id": "34Na4j8AVgA"},
        )

        fake_info = {
            "url": "https://rr5---sn-test.googlevideo.com/videoplayback?expire=1728076800&id=123",
            "format_id": "140",
            "acodec": "mp4a.40.2",
            "vcodec": "none",
            "ext": "m4a",
            "duration": 230.4,
            "thumbnail": "https://i.ytimg.com/vi/34Na4j8AVgA/hq720.jpg",
        }

        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = fake_info

            resolved = self.youtube_resolver.resolve(candidate)
            self.assertIsNotNone(resolved)
            assert resolved is not None

            # Preserved
            self.assertEqual(resolved.title, "Starboy")
            self.assertEqual(resolved.artist_or_channel, "The Weeknd")
            self.assertEqual(resolved.metadata["initial_tag"], "test_tag")
            self.assertEqual(resolved.metadata["media_id"], "34Na4j8AVgA")
            self.assertEqual(resolved.metadata["webpage_url"], "https://www.youtube.com/watch?v=34Na4j8AVgA")

            # Enriched
            self.assertEqual(resolved.source_url, fake_info["url"])
            self.assertEqual(resolved.metadata["format_id"], "140")
            self.assertEqual(resolved.metadata["audio_codec"], "mp4a.40.2")
            self.assertEqual(resolved.metadata["video_codec"], "none")
            self.assertEqual(resolved.metadata["container"], "m4a")
            self.assertEqual(resolved.metadata["expires_at"], 1728076800.0)
            self.assertTrue(resolved.metadata["is_resolved"])
            self.assertTrue(resolved.metadata["is_stream"])

            # Refined duration
            self.assertEqual(resolved.duration, 230.4)

    # -------------------------------------------------------------------------
    # H. Direct HTTPS Stream Validation
    # -------------------------------------------------------------------------
    def test_direct_https_validation_helper(self):
        """is_valid_stream_url strictly allows valid HTTPS stream MRLs."""
        self.assertTrue(is_valid_stream_url("https://rr5---sn.googlevideo.com/videoplayback?expire=123"))
        self.assertTrue(is_valid_stream_url("https://mock.aris.local/audio.m4a"))
        self.assertTrue(is_valid_stream_url("https://stream.somafm.com/groovesalad-128-mp3"))

    # -------------------------------------------------------------------------
    # I. Reject Non-HTTPS Stream URLs
    # -------------------------------------------------------------------------
    def test_reject_non_https_stream(self):
        """Resolver rejects HTTP (unencrypted) or local file paths as direct stream URLs."""
        self.assertFalse(is_valid_stream_url("http://insecure.test/audio.mp3"))
        self.assertFalse(is_valid_stream_url("file:///C:/sounds/test.wav"))
        self.assertFalse(is_valid_stream_url("C:\\sounds\\test.wav"))
        self.assertFalse(is_valid_stream_url(""))

        candidate = MediaResult(title="Test", artist_or_channel="A", source_url="https://youtube.com/watch?v=123", source_type="youtube")
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"url": "http://insecure.test/stream.m4a"}

            resolved = self.youtube_resolver.resolve(candidate)
            self.assertIsNone(resolved, "Resolver must reject non-HTTPS stream URLs")

    # -------------------------------------------------------------------------
    # J. Reject YouTube Watch URL As Stream
    # -------------------------------------------------------------------------
    def test_reject_youtube_watch_url_as_stream(self):
        """is_valid_stream_url rejects browser watch pages returned mistakenly as streams."""
        self.assertFalse(is_valid_stream_url("https://www.youtube.com/watch?v=34Na4j8AVgA"))
        self.assertFalse(is_valid_stream_url("https://youtu.be/34Na4j8AVgA"))
        self.assertFalse(is_valid_stream_url("https://youtube.com/shorts/34Na4j8AVgA"))
        self.assertFalse(is_valid_stream_url("https://www.google.com/search?q=music"))

        candidate = MediaResult(title="Test", artist_or_channel="A", source_url="https://youtube.com/watch?v=123", source_type="youtube")
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {"url": "https://www.youtube.com/watch?v=123"}

            resolved = self.youtube_resolver.resolve(candidate)
            self.assertIsNone(resolved, "Resolver must reject canonical watch page returned as stream")

    # -------------------------------------------------------------------------
    # K. Strict No-Filesystem-Download Verification
    # -------------------------------------------------------------------------
    def test_no_filesystem_download_options(self):
        """yt-dlp options must strictly enforce download=False, skip_download=True, and audio format."""
        opts = self.youtube_resolver._get_ydl_opts()
        self.assertTrue(opts.get("skip_download"))
        self.assertIn("bestaudio", opts.get("format", ""))
        self.assertFalse(opts.get("cachedir"))
        self.assertTrue(opts.get("quiet"))
        self.assertTrue(opts.get("no_warnings"))

        candidate = MediaResult(title="Test", artist_or_channel="A", source_url="https://youtube.com/watch?v=123", source_type="youtube")
        with patch("yt_dlp.YoutubeDL") as mock_ydl_cls:
            mock_ydl = MagicMock()
            mock_ydl_cls.return_value.__enter__.return_value = mock_ydl
            mock_ydl.extract_info.return_value = {
                "url": "https://rr5.googlevideo.com/videoplayback?expire=123",
                "format_id": "140",
            }

            self.youtube_resolver.resolve(candidate)
            mock_ydl.extract_info.assert_called_with("https://youtube.com/watch?v=123", download=False)

    # -------------------------------------------------------------------------
    # L. Thread / Concurrency Safety
    # -------------------------------------------------------------------------
    def test_concurrent_resolutions(self):
        """Concurrent calls to resolve across multiple threads execute without race conditions."""
        candidates = [
            MediaResult(title=f"Track {i}", artist_or_channel="Artist", source_url=f"https://youtube.com/watch?v={i:011d}", source_type="youtube")
            for i in range(20)
        ]

        results = []
        errors = []

        def worker(cand):
            try:
                res = self.mock_resolver.resolve(cand)
                results.append(res)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(c,)) for c in candidates]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        self.assertEqual(len(results), 20)
        self.assertTrue(all(r is not None and r.metadata["is_resolved"] for r in results))


def main():
    suite = unittest.TestLoader().loadTestsFromTestCase(TestMediaResolver)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
