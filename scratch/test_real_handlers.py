"""Unit tests for Phase 10.6 task/real_handlers.py adapter layer.

Verifies:
1. Web search receives correct query and returns expected dictionary format.
2. Media receives actual title from preceding search result; 'search result' is never passed literally.
3. Vision receives expected prompt and returns description.
4. Vision-to-search extracts concise, meaningful subjects deterministically.
5. Empty or generic vision subjects fail safely without searching.
6. Missing agents produce explicit, actionable exceptions.
7. Handler return values match PlanExecutor requirements.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from task.real_handlers import (
    RealHandlerAdapter,
    create_real_handlers,
    extract_subject_from_vision_description,
)
from task.task_models import TaskState


class FakeInternetAgent:
    """Fake InternetAgent recording search queries and returning structured search dict."""

    def __init__(self, connected: bool = True):
        self.connected = connected
        self.recorded_queries = []

    def is_connected(self) -> bool:
        return self.connected

    def search(self, query: str) -> dict:
        self.recorded_queries.append(query)
        return {
            "status": "success",
            "source": "fake_internet",
            "query": query,
            "title": f"Results for {query}",
            "snippet": f"Summary snippet for {query}",
            "results": [{"title": f"{query} Title", "body": f"Details about {query}"}],
            "summary": f"Factual search summary for {query}",
        }


class FakeMediaAgent:
    """Fake MediaAgent recording playback queries and returning structured response."""

    def __init__(self, succeed: bool = True):
        self.succeed = succeed
        self.recorded_queries = []

    def play_query(self, query: str):
        self.recorded_queries.append(query)
        mock_resp = MagicMock()
        mock_resp.success = self.succeed
        mock_resp.message = f"Now playing {query}." if self.succeed else f"Failed to play {query}."
        mock_resp.track = MagicMock(title=query) if self.succeed else None
        return mock_resp


class FakeVisionAgent:
    """Fake VisionAgent recording capture prompts and returning canned scene descriptions."""

    def __init__(self, canned_response: str = "I see a ceramic coffee mug on a desk."):
        self.canned_response = canned_response
        self.recorded_prompts = []

    def capture_and_analyze(self, prompt: str) -> str:
        self.recorded_prompts.append(prompt)
        return self.canned_response


class TestVisionSubjectExtraction(unittest.TestCase):
    """Test deterministic vision description subject extraction."""

    def test_strip_common_prefixes(self):
        cases = [
            ("I see a ceramic coffee mug on a desk.", "ceramic coffee mug"),
            ("I can see a red apple on the table.", "red apple"),
            ("There is a laptop on the desk.", "laptop"),
            ("This appears to be a vintage camera next to a notebook.", "vintage camera"),
            ("This image shows a golden retriever sitting on grass.", "golden retriever"),
            ("A blue notebook lying on the table.", "blue notebook"),
            ("In this picture, I see a stainless steel water bottle.", "stainless steel water bottle"),
            ("Looking at the image, there is an espresso machine.", "espresso machine"),
        ]
        for raw_text, expected_subject in cases:
            with self.subTest(raw=raw_text):
                res = extract_subject_from_vision_description(raw_text)
                self.assertEqual(res, expected_subject)

    def test_rejection_of_generic_stopwords(self):
        generic_cases = [
            "There is something on the table.",
            "I see an object in front of me.",
            "This image shows the object.",
            "I can see nothing.",
            "There is an item.",
            "A view of the scene.",
            "identified object",
        ]
        for text in generic_cases:
            with self.subTest(raw=text):
                res = extract_subject_from_vision_description(text)
                self.assertIsNone(res, f"Expected None for generic description '{text}', got '{res}'")

    def test_rejection_of_empty_and_error_strings(self):
        self.assertIsNone(extract_subject_from_vision_description(""))
        self.assertIsNone(extract_subject_from_vision_description("   "))
        self.assertIsNone(extract_subject_from_vision_description(None))
        self.assertIsNone(extract_subject_from_vision_description("Vision Error: Camera unavailable"))
        self.assertIsNone(extract_subject_from_vision_description("hi"))  # < 3 chars

    def test_failing_vintage_watch_regression(self):
        """Regression test for confirmed defect: 'In the image' introductory prefix."""
        desc = "In the image, I see a vintage mechanical watch sitting on an oak desk."
        res = extract_subject_from_vision_description(desc)
        self.assertEqual(res, "vintage mechanical watch")

    def test_prefix_variations_and_capitalization(self):
        """Test variations in introductory wording, punctuation, and casing."""
        cases = [
            ("IN THE IMAGE, I SEE A VINTAGE MECHANICAL WATCH SITTING ON AN OAK DESK.", "vintage mechanical watch"),
            ("In a photo, there is an antique brass compass.", "antique brass compass"),
            ("In this picture: a red Ferrari on the road.", "red Ferrari"),
            ("In the photo, I can see a blue coffee mug.", "blue coffee mug"),
            ("From this photo, I observe a mechanical keyboard.", "mechanical keyboard"),
            ("Within this image, there appears to be a vintage microscope.", "vintage microscope"),
        ]
        for raw_text, expected_subject in cases:
            with self.subTest(raw=raw_text):
                res = extract_subject_from_vision_description(raw_text)
                self.assertIsNotNone(res)
                self.assertEqual(res.lower(), expected_subject.lower())

    def test_normal_description_without_introductory_phrase(self):
        """Test standard descriptions that do not start with introductory lead-in phrases."""
        cases = [
            ("Vintage mechanical watch on an oak desk.", "Vintage mechanical watch"),
            ("Ceramic coffee mug next to a laptop.", "Ceramic coffee mug"),
        ]
        for raw_text, expected_subject in cases:
            with self.subTest(raw=raw_text):
                self.assertEqual(extract_subject_from_vision_description(raw_text), expected_subject)

    def test_empty_malformed_generic_descriptions(self):
        """Test rejection of empty, malformed, or generic-only descriptions."""
        cases = [
            "",
            "   ",
            None,
            "In the image, there is something.",
            "In the photo.",
            "In this image: an object.",
            "In a picture, a view of the scene.",
            "Vision Error: Camera unavailable",
        ]
        for text in cases:
            with self.subTest(raw=text):
                self.assertIsNone(extract_subject_from_vision_description(text))

    def test_useful_words_after_introductory_phrase(self):
        """Test descriptions containing meaningful content after introductory phrases."""
        cases = [
            ("In the image, there is an espresso machine next to a grinder.", "espresso machine"),
            ("Looking at the camera view: a golden retriever playing with a ball.", "golden retriever playing with a ball"),
        ]
        for raw_text, expected_subject in cases:
            with self.subTest(raw=raw_text):
                self.assertEqual(extract_subject_from_vision_description(raw_text), expected_subject)


class TestWebSearchAdapter(unittest.TestCase):
    """Test web_search handler adapter behavior."""

    def setUp(self):
        self.net = FakeInternetAgent()
        self.adapter = RealHandlerAdapter(internet_agent=self.net)

    def test_direct_query_dispatched(self):
        params = {"query": "python tutorial"}
        res = self.adapter.handle_web_search(params, {})
        self.assertEqual(self.net.recorded_queries, ["python tutorial"])
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["query"], "python tutorial")

    def test_vision_dependency_resolved(self):
        params = {"query": "identified object"}
        context = {
            1: {
                "step_type": "vision",
                "state": TaskState.COMPLETED,
                "result": "I see a blue ceramic coffee mug on a desk.",
            }
        }
        res = self.adapter.handle_web_search(params, context)
        self.assertEqual(self.net.recorded_queries, ["blue ceramic coffee mug"])
        self.assertEqual(res["status"], "success")

    def test_vision_dependency_unresolvable_fails_safely(self):
        params = {"query": "identified object"}
        # Generic stopword output that cannot produce a meaningful search term
        context = {
            1: {
                "step_type": "vision",
                "state": TaskState.COMPLETED,
                "result": "I see something in this image.",
            }
        }
        with self.assertRaises(ValueError) as ctx:
            self.adapter.handle_web_search(params, context)
        self.assertIn("Could not extract a meaningful search topic", str(ctx.exception))
        # Zero web searches were made
        self.assertEqual(len(self.net.recorded_queries), 0)

    def test_empty_query_rejected(self):
        with self.assertRaises(ValueError):
            self.adapter.handle_web_search({"query": "   "}, {})
        self.assertEqual(len(self.net.recorded_queries), 0)

    def test_embedded_referential_placeholder_resolution(self):
        """Test query containing embedded placeholder, e.g. 'search for identified object'."""
        params = {"query": "search for identified object"}
        context = {
            1: {
                "step_type": "vision",
                "state": TaskState.COMPLETED,
                "result": "In the image, I see a vintage mechanical watch sitting on an oak desk.",
            }
        }
        res = self.adapter.handle_web_search(params, context)
        self.assertEqual(self.net.recorded_queries, ["search for vintage mechanical watch"])
        self.assertEqual(res["status"], "success")

    def test_unresolved_placeholder_never_sent_to_search(self):
        """Ensure unresolved embedded placeholder raises ValueError and is never dispatched."""
        params = {"query": "search for identified object"}
        with self.assertRaises(ValueError) as ctx:
            self.adapter.handle_web_search(params, {})
        self.assertIn("Could not extract a meaningful search topic", str(ctx.exception))
        self.assertEqual(len(self.net.recorded_queries), 0)

    def test_legitimate_similar_word_not_rejected(self):
        """Ensure queries containing words like 'unidentified' are not falsely blocked."""
        params = {"query": "unidentified flying object sightings"}
        res = self.adapter.handle_web_search(params, {})
        self.assertEqual(self.net.recorded_queries, ["unidentified flying object sightings"])
        self.assertEqual(res["status"], "success")

    def test_missing_internet_agent_raises_runtime_error(self):
        adapter = RealHandlerAdapter(internet_agent=None)
        with self.assertRaises(RuntimeError) as ctx:
            adapter.handle_web_search({"query": "test query"}, {})
        self.assertIn("InternetAgent is unavailable", str(ctx.exception))


class TestMediaAdapter(unittest.TestCase):
    """Test play_media handler adapter behavior."""

    def setUp(self):
        self.media = FakeMediaAgent()
        self.adapter = RealHandlerAdapter(media_agent=self.media)

    def test_direct_query_dispatched(self):
        params = {"query": "Starboy"}
        res = self.adapter.handle_play_media(params, {})
        self.assertEqual(self.media.recorded_queries, ["Starboy"])
        self.assertTrue(res["success"])
        self.assertEqual(res["query"], "Starboy")

    def test_search_dependency_resolved_from_results_title(self):
        params = {"query": "search result", "selection": "first"}
        context = {
            1: {
                "step_type": "web_search",
                "state": TaskState.COMPLETED,
                "result": {
                    "query": "jazz music",
                    "title": "Jazz - Wikipedia",
                    "results": [{"title": "Miles Davis - Kind of Blue", "body": "Famous album"}],
                },
            }
        }
        res = self.adapter.handle_play_media(params, context)
        # Should prefer specific result title
        self.assertEqual(self.media.recorded_queries, ["Miles Davis - Kind of Blue"])
        self.assertNotIn("search result", self.media.recorded_queries)
        self.assertTrue(res["success"])

    def test_search_dependency_fallback_to_top_level_title(self):
        params = {"query": "search result"}
        context = {
            1: {
                "step_type": "web_search",
                "state": TaskState.COMPLETED,
                "result": {
                    "query": "lofi hip hop",
                    "title": "Lofi Girl Radio",
                    "results": [],
                },
            }
        }
        res = self.adapter.handle_play_media(params, context)
        self.assertEqual(self.media.recorded_queries, ["Lofi Girl Radio"])
        self.assertNotIn("search result", self.media.recorded_queries)

    def test_search_dependency_fallback_to_query(self):
        params = {"query": "it"}
        context = {
            1: {
                "step_type": "web_search",
                "state": TaskState.COMPLETED,
                "result": {
                    "query": "Bohemian Rhapsody",
                    "title": None,
                    "results": [],
                },
            }
        }
        res = self.adapter.handle_play_media(params, context)
        self.assertEqual(self.media.recorded_queries, ["Bohemian Rhapsody"])

    def test_placeholder_never_passed_literally(self):
        params = {"query": "search result"}
        # Empty context where resolution fails
        with self.assertRaises(ValueError) as ctx:
            self.adapter.handle_play_media(params, {})
        self.assertIn("Could not resolve media track query", str(ctx.exception))
        # Literal "search result" was NEVER passed to media agent
        self.assertEqual(len(self.media.recorded_queries), 0)

    def test_embedded_media_placeholder_resolution(self):
        """Test query containing embedded placeholder, e.g. 'play search result'."""
        params = {"query": "play search result"}
        context = {
            1: {
                "step_type": "web_search",
                "state": TaskState.COMPLETED,
                "result": {
                    "query": "queen songs",
                    "title": "Queen",
                    "results": [{"title": "Bohemian Rhapsody", "body": "Rock classic"}],
                },
            }
        }
        res = self.adapter.handle_play_media(params, context)
        self.assertEqual(self.media.recorded_queries, ["play Bohemian Rhapsody"])
        self.assertTrue(res["success"])

    def test_unresolved_embedded_media_placeholder_rejected(self):
        """Ensure unresolved embedded placeholder raises ValueError and is never dispatched."""
        params = {"query": "play search result"}
        with self.assertRaises(ValueError) as ctx:
            self.adapter.handle_play_media(params, {})
        self.assertIn("Could not resolve media track query", str(ctx.exception))
        self.assertEqual(len(self.media.recorded_queries), 0)

    def test_missing_media_agent_raises_runtime_error(self):
        adapter = RealHandlerAdapter(media_agent=None)
        with self.assertRaises(RuntimeError) as ctx:
            adapter.handle_play_media({"query": "jazz"}, {})
        self.assertIn("MediaAgent is unavailable", str(ctx.exception))


class TestVisionAdapter(unittest.TestCase):
    """Test vision handler adapter behavior."""

    def setUp(self):
        self.vision = FakeVisionAgent(canned_response="I see a black computer keyboard.")
        self.adapter = RealHandlerAdapter(vision_agent=self.vision)

    def test_vision_capture_dispatched(self):
        params = {"prompt": "look at this object"}
        res = self.adapter.handle_vision(params, {})
        self.assertEqual(self.vision.recorded_prompts, ["look at this object"])
        self.assertEqual(res, "I see a black computer keyboard.")

    def test_vision_default_prompt(self):
        res = self.adapter.handle_vision({}, {})
        self.assertEqual(self.vision.recorded_prompts, ["describe what you see"])
        self.assertEqual(res, "I see a black computer keyboard.")

    def test_vision_error_raises_runtime_error_for_fail_fast(self):
        vision_err = FakeVisionAgent(canned_response="Vision Error: Camera is unavailable.")
        adapter = RealHandlerAdapter(vision_agent=vision_err)
        with self.assertRaises(RuntimeError) as ctx:
            adapter.handle_vision({"prompt": "look"}, {})
        self.assertIn("Vision capture failed", str(ctx.exception))

    def test_missing_vision_agent_raises_runtime_error(self):
        adapter = RealHandlerAdapter(vision_agent=None)
        with self.assertRaises(RuntimeError) as ctx:
            adapter.handle_vision({"prompt": "look"}, {})
        self.assertIn("VisionAgent is unavailable", str(ctx.exception))


class TestCreateRealHandlersFactory(unittest.TestCase):
    """Test create_real_handlers factory function."""

    def test_factory_returns_expected_step_types(self):
        net = FakeInternetAgent()
        media = FakeMediaAgent()
        vision = FakeVisionAgent()

        handlers = create_real_handlers(
            internet_agent=net,
            media_agent=media,
            vision_agent=vision,
        )
        self.assertIn("web_search", handlers)
        self.assertIn("play_media", handlers)
        self.assertIn("vision", handlers)
        for name, fn in handlers.items():
            self.assertTrue(callable(fn), f"Handler '{name}' is not callable")


if __name__ == "__main__":
    unittest.main()
