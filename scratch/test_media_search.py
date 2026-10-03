"""ARIS Phase 8.2 — Media Search Interface & Mock Search Test Suite.

Validates:
1. MediaSearchInterface is abstract.
2. MediaResult structure works (fields, types, serialization).
3. MockMediaSearch implements MediaSearchInterface.
4. Known query returns deterministic result.
5. Unknown query returns empty result safely.
6. Empty query handled safely.
7. Whitespace query handled safely.
8. Multiple results can be represented.
9. Result fields are correctly typed.
10. No network access occurs in MockMediaSearch.
11. No audio hardware is accessed.
12. No dependency on MediaPlayer.
13. Basic concurrent searches work reliably.
"""

import ast
import os
import socket
import sys
import threading
from typing import List

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tools.media_search import MediaResult, MediaSearchInterface, MockMediaSearch


def run_tests():
    print("=" * 80)
    print("ARIS PHASE 8.2: MEDIA SEARCH & RESOLVER TEST SUITE")
    print("=" * 80)

    # -------------------------------------------------------------------------
    # TEST 1: Interface is Abstract
    # -------------------------------------------------------------------------
    print("\n[TEST 1] Verifying MediaSearchInterface cannot be instantiated directly...")
    try:
        MediaSearchInterface()
        assert False, "MediaSearchInterface should not be directly instantiable!"
    except TypeError as te:
        print(f"  PASS: TypeError raised as expected: {te}")

    class IncompleteSearch(MediaSearchInterface):
        pass

    try:
        IncompleteSearch()
        assert False, "Incomplete subclass should not be instantiable!"
    except TypeError as te:
        print(f"  PASS: Incomplete subclass blocked: {te}")

    # -------------------------------------------------------------------------
    # TEST 2: MediaResult Structure
    # -------------------------------------------------------------------------
    print("\n[TEST 2] Verifying MediaResult structure and defaults...")
    item = MediaResult(
        title="Test Song",
        artist_or_channel="Test Artist",
        source_url="https://example.com/audio.mp3",
        source_type="direct_audio",
        duration=180.5,
        thumbnail_url="https://example.com/thumb.jpg",
        metadata={"genre": "rock"},
    )
    assert item.title == "Test Song"
    assert item.artist_or_channel == "Test Artist"
    assert item.source_url == "https://example.com/audio.mp3"
    assert item.source_type == "direct_audio"
    assert item.duration == 180.5
    assert item.thumbnail_url == "https://example.com/thumb.jpg"
    assert item.metadata == {"genre": "rock"}

    d = item.to_dict()
    assert isinstance(d, dict)
    assert d["title"] == "Test Song"
    assert d["metadata"]["genre"] == "rock"
    print("  PASS: MediaResult attributes, defaults, and dictionary serialization verified.")

    # -------------------------------------------------------------------------
    # TEST 3: MockMediaSearch Implements Interface
    # -------------------------------------------------------------------------
    print("\n[TEST 3] Verifying MockMediaSearch implements MediaSearchInterface...")
    searcher = MockMediaSearch()
    assert isinstance(searcher, MediaSearchInterface)
    assert issubclass(MockMediaSearch, MediaSearchInterface)
    print("  PASS: MockMediaSearch conforms to MediaSearchInterface contract.")

    # -------------------------------------------------------------------------
    # TEST 4: Known Queries Return Deterministic Results
    # -------------------------------------------------------------------------
    print("\n[TEST 4] Verifying known queries return deterministic results...")
    # Test "Starboy"
    starboy_results = searcher.search("Starboy")
    assert len(starboy_results) >= 1, "Expected at least 1 result for 'Starboy'"
    top_starboy = starboy_results[0]
    assert top_starboy.title == "Starboy"
    assert "Weeknd" in top_starboy.artist_or_channel
    assert top_starboy.source_url.startswith("https://")
    assert top_starboy.duration == 230.0

    # Test "Bohemian Rhapsody"
    queen_results = searcher.search("Bohemian Rhapsody")
    assert len(queen_results) >= 1, "Expected at least 1 result for 'Bohemian Rhapsody'"
    top_queen = queen_results[0]
    assert top_queen.title == "Bohemian Rhapsody"
    assert top_queen.artist_or_channel == "Queen"
    assert top_queen.duration == 354.0
    print("  PASS: Known queries ('Starboy', 'Bohemian Rhapsody') returned exact expected metadata.")

    # -------------------------------------------------------------------------
    # TEST 5: Unknown Query Returns Empty List Safely
    # -------------------------------------------------------------------------
    print("\n[TEST 5] Verifying unknown query returns empty list safely...")
    unknown_results = searcher.search("NonexistentSong987654321RandomString")
    assert unknown_results == [], f"Expected empty list, got: {unknown_results}"
    print("  PASS: Unknown query returned empty list without exceptions.")

    # -------------------------------------------------------------------------
    # TEST 6: Empty Query Handled Safely
    # -------------------------------------------------------------------------
    print("\n[TEST 6] Verifying empty query handled safely...")
    assert searcher.search("") == []
    print("  PASS: Empty string query returned empty list.")

    # -------------------------------------------------------------------------
    # TEST 7: Whitespace Query Handled Safely
    # -------------------------------------------------------------------------
    print("\n[TEST 7] Verifying whitespace and invalid query types handled safely...")
    assert searcher.search("   \t\n   ") == []
    assert searcher.search(None) == []  # type: ignore
    assert searcher.search(12345) == []  # type: ignore
    assert searcher.search(["invalid", "type"]) == []  # type: ignore
    # Extremely long query guard
    huge_query = "a" * 1000
    assert searcher.search(huge_query) == []
    print("  PASS: Whitespace, None, non-string types, and extreme-length queries handled cleanly.")

    # -------------------------------------------------------------------------
    # TEST 8: Multiple Results Representation
    # -------------------------------------------------------------------------
    print("\n[TEST 8] Verifying multiple results can be represented...")
    weeknd_results = searcher.search("The Weeknd")
    assert len(weeknd_results) == 2, f"Expected 2 tracks for 'The Weeknd', got {len(weeknd_results)}"
    titles = [r.title for r in weeknd_results]
    assert "Starboy" in titles
    assert "Blinding Lights" in titles

    # Test limit clamping
    clamped_results = searcher.search("The Weeknd", limit=1)
    assert len(clamped_results) == 1
    assert clamped_results[0].title in titles
    print("  PASS: Multi-match query returned multiple distinct MediaResult items with limit respect.")

    # -------------------------------------------------------------------------
    # TEST 9: Result Fields Are Correctly Typed
    # -------------------------------------------------------------------------
    print("\n[TEST 9] Verifying result fields are correctly typed...")
    for res in weeknd_results:
        assert isinstance(res.title, str)
        assert isinstance(res.artist_or_channel, str)
        assert isinstance(res.source_url, str)
        assert isinstance(res.source_type, str)
        assert res.duration is None or isinstance(res.duration, (int, float))
        assert res.thumbnail_url is None or isinstance(res.thumbnail_url, str)
        assert isinstance(res.metadata, dict)
    print("  PASS: All fields adhere strictly to typed specifications.")

    # -------------------------------------------------------------------------
    # TEST 10: Zero Network Access in MockMediaSearch
    # -------------------------------------------------------------------------
    print("\n[TEST 10] Verifying zero network access occurs in MockMediaSearch...")
    network_called = []

    def mock_socket_connect(*args, **kwargs):
        network_called.append(args)
        raise RuntimeError("Network connection attempted during MockMediaSearch!")

    orig_connect = socket.socket.connect
    try:
        socket.socket.connect = mock_socket_connect
        # Run multiple searches
        res_a = searcher.search("Starboy")
        res_b = searcher.search("Queen")
        res_c = searcher.search("random query")
        assert len(res_a) > 0 and len(res_b) > 0
        assert len(network_called) == 0, f"Network calls intercepted: {network_called}"
    finally:
        socket.socket.connect = orig_connect
    print("  PASS: Confirmed zero network access during MockMediaSearch operations.")

    # -------------------------------------------------------------------------
    # TEST 11: Zero Audio Hardware Access
    # -------------------------------------------------------------------------
    print("\n[TEST 11] Verifying zero audio hardware access...")
    import tools.media_search as ms_mod
    with open(ms_mod.__file__, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())

    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for n in node.names:
                imported.add(n.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])

    forbidden_hardware = {"sounddevice", "pyaudio", "vlc", "mpv", "pygame", "cv2"}
    intersect = imported.intersection(forbidden_hardware)
    assert not intersect, f"tools/media_search.py must not import hardware packages: {intersect}!"
    print(f"  Imported modules: {sorted(list(imported))}")
    print("  PASS: tools/media_search.py has zero dependencies on audio hardware.")

    # -------------------------------------------------------------------------
    # TEST 12: Zero Dependency on MediaPlayer
    # -------------------------------------------------------------------------
    print("\n[TEST 12] Verifying zero dependency on MediaPlayer...")
    forbidden_media_player = {"media_player", "MediaPlayerInterface", "MockMediaPlayer", "MediaState"}
    intersect_player = imported.intersection(forbidden_media_player)
    assert not intersect_player, f"tools/media_search.py must not depend on MediaPlayer: {intersect_player}!"
    print("  PASS: tools/media_search.py is completely decoupled from MediaPlayer.")

    # -------------------------------------------------------------------------
    # TEST 13: Basic Concurrent Searches
    # -------------------------------------------------------------------------
    print("\n[TEST 13] Verifying thread safety under concurrent searches...")
    concur_errors = []

    def search_worker(worker_id: int):
        try:
            for _ in range(50):
                res1 = searcher.search("Starboy")
                assert len(res1) == 1 and res1[0].title == "Starboy"
                res2 = searcher.search("The Weeknd")
                assert len(res2) == 2
                res3 = searcher.search("UnknownTrackXYZ")
                assert len(res3) == 0
        except Exception as e:
            concur_errors.append(e)

    threads = [threading.Thread(target=search_worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(concur_errors) == 0, f"Concurrent search errors: {concur_errors}"
    print("  PASS: 10 concurrent threads executed 1500 searches with zero race conditions or errors.")

    print("\n" + "=" * 80)
    print("ALL 13 MEDIA SEARCH & RESOLVER TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_tests()
