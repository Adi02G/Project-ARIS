"""ARIS Orchestrator — Central Coordination Layer.

Coordinates request routing, local LLM execution, tool dispatching,
and speech/display response pipelines.
"""

import datetime
import json
import os
import re
from typing import Optional
from core.state_manager import BotStates, StateManager
from core.llm_manager import LLMManager
from core.intent_router import Intent, IntentRouter, IntentResult
from agents.internet_agent import InternetAgent
from agents.vision_agent import VisionAgent
from agents.media_agent import MediaAgent
from tools.media_player import MediaState


VALID_TOOLS = {"get_time", "search_web", "capture_image"}

ALIASES = {
    "google": "search_web",
    "browser": "search_web",
    "news": "search_web",
    "search_news": "search_web",
    "brave": "search_web",
    "brave_search": "search_web",
    "look": "capture_image",
    "see": "capture_image",
    "check_time": "get_time",
}


def _clean_for_speech(text: str) -> str:
    """Sanitize text before sending to Piper TTS to ensure natural speech.

    Strips:
    - Raw JSON and curly braces
    - Markdown code fences (```json, ```)
    - URLs (https://..., http://...)
    - Markdown bolding, bullets, asterisks (*, **, #)
    - Brackets and technical syntax
    """
    if not text:
        return ""
    # If text contains raw JSON tool action, suppress it completely
    if re.search(r"\{\s*[\"']action[\"']\s*:", text):
        return ""
    if text.strip().startswith("{") and text.strip().endswith("}"):
        return ""
    # Strip markdown code blocks
    cleaned = re.sub(r"```[\s\S]*?```", "", text)
    cleaned = re.sub(r"```[a-zA-Z]*", "", cleaned)
    cleaned = re.sub(r"```", "", cleaned)
    # Remove URLs so Piper doesn't pronounce 'https colon slash slash...'
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    # Remove markdown asterisks, hashes, backticks, brackets
    cleaned = re.sub(r"[*#`_~\[\]]", " ", cleaned)
    # Remove bullet markers like - or • at beginning of lines
    cleaned = re.sub(r"(?:^|\n)\s*[-•]\s*", " ", cleaned)
    # Clean up multiple spaces
    cleaned = re.sub(r"[ \t]+", " ", cleaned).strip()
    return cleaned


class Orchestrator:
    """Central coordination layer for ARIS."""

    def __init__(
        self,
        state_manager: StateManager,
        llm_manager: LLMManager,
        system_prompt: str,
        internet_agent: InternetAgent = None,
        intent_router: IntentRouter = None,
        vision_agent: VisionAgent = None,
        media_agent: Optional[MediaAgent] = None,
        tts_enqueue_callback=None,
        stream_text_callback=None,
        camera_callback=None,
    ):
        self.state_manager = state_manager
        self.llm_manager = llm_manager
        self.system_prompt = system_prompt
        self.internet_agent = internet_agent or InternetAgent()
        self.intent_router = intent_router or IntentRouter(llm_manager=self.llm_manager)
        self.vision_agent = vision_agent
        self.media_agent = media_agent
        self.tts_enqueue_callback = tts_enqueue_callback
        self.stream_text_callback = stream_text_callback
        self.camera_callback = camera_callback

        self.session_memory = []
        self.permanent_memory = [{"role": "system", "content": self.system_prompt}]

    def extract_action(self, text: str) -> dict | None:
        """Extract JSON action object from model response text."""
        try:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except Exception:
            pass
        return None

    def execute_action(self, action_data: dict) -> str | None:
        """Execute a recognized tool action and return the result string."""
        raw_action = action_data.get("action", "").lower().strip()
        value = action_data.get("value") or action_data.get("query")

        action = ALIASES.get(raw_action, raw_action)
        print(f"[ORCHESTRATOR] Action: {raw_action} -> {action}", flush=True)

        if action not in VALID_TOOLS:
            if value and isinstance(value, str) and len(value.split()) > 1:
                return f"CHAT_FALLBACK::{value}"
            for k in ("message", "answer", "response", "text", "content"):
                v = action_data.get(k)
                if v and isinstance(v, str) and len(v.split()) > 1:
                    return f"CHAT_FALLBACK::{v}"
            return "INVALID_ACTION"

        if action == "get_time":
            now = datetime.datetime.now().strftime("%I:%M %p")
            return f"The current time is {now}."

        elif action == "search_web":
            self.state_manager.set_state(BotStates.SEARCHING, f"Searching for: {value}...")
            search_res = self.internet_agent.search(value)
            status = search_res.get("status")

            if status == "offline":
                self.state_manager.set_state(BotStates.OFFLINE, "Offline")
                return "SEARCH_OFFLINE"
            elif status == "empty":
                return "SEARCH_EMPTY"
            elif status == "error":
                return "SEARCH_ERROR"
            return search_res.get("summary", "")

        elif action == "capture_image":
            if self.vision_agent:
                self._handle_vision_request(text=value or "Describe what you see.", img_path=None)
                return "VISION_AGENT_EXECUTED"
            return "IMAGE_CAPTURE_TRIGGERED"

        return None

    def reset_memory(self):
        """Reset conversation session memory."""
        self.session_memory = []
        self.permanent_memory = [{"role": "system", "content": self.system_prompt}]

    def handle_request(self, text: str, img_path: str = None, is_interrupted_func=None):
        """Coordinate LLM reasoning, state updates, tool dispatch, and speech synthesis."""
        # 1. Classify User Intent
        intent_result = self.intent_router.classify(text, img_path=img_path)
        print(
            f"[ARIS_DIAG 7] Intent classification: {intent_result.intent.value} "
            f"({intent_result.classification_method}, confidence={intent_result.confidence})",
            flush=True,
        )
        print(f"[ARIS_DIAG 8] Text passed to the LLM: '{text}'", flush=True)

        # 2. Fast-Path Handling for Specialized Intents
        if intent_result.intent == Intent.MEMORY_REQUEST:
            lower = text.lower()
            if any(k in lower for k in ("forget", "reset", "wipe", "clear")):
                self.reset_memory()
                self._speak_and_record("Okay, I have wiped our conversation memory.", img_path)
                return

        elif intent_result.intent == Intent.SYSTEM_COMMAND:
            lower = text.lower()
            if "time" in lower:
                now = datetime.datetime.now().strftime("%I:%M %p")
                self._speak_and_record(f"The current time is {now}.", img_path)
                return

        elif intent_result.intent == Intent.VISION_REQUEST:
            self._handle_vision_request(text=text, img_path=img_path)
            return

        elif intent_result.intent == Intent.COMPLEX_MULTI_STEP_TASK and intent_result.is_compound:
            # Handle multi-intent compound query (e.g. math + weather + CM + time)
            self.state_manager.set_state(BotStates.THINKING, "Gathering information...", cam_path=img_path)
            self.state_manager.sound_manager.start_thinking_sound_loop()

            context_items = []
            for act in intent_result.actions_needed:
                action_name = act.get("action")
                val = act.get("value") or act.get("query")
                res = self.execute_action(act)
                if res and not res.startswith("SEARCH_"):
                    context_items.append(f"{val or action_name}: {res}")

            context_str = "\n".join(context_items) if context_items else "No external context available."

            synthesis_prompt = [
                {
                    "role": "system",
                    "content": (
                        "You are ARIS, an intelligent and helpful voice assistant. "
                        "Answer ALL parts of the user's question completely using your own reasoning, calculations, "
                        "and the provided real-time context. Speak directly to the user in a short, natural conversational paragraph. "
                        "Do NOT use bullet points, asterisks, raw URLs, or JSON."
                    ),
                },
                {"role": "user", "content": f"Live Context:\n{context_str}\n\nUser Question: {text}"},
            ]

            target_model = self.llm_manager.text_model
            final_text = self.llm_manager.chat(synthesis_prompt, model=target_model)
            self.state_manager.sound_manager.stop_thinking_sound_loop()
            self._speak_and_record(final_text, img_path)
            return

        elif intent_result.intent in (Intent.WEB_SEARCH, Intent.LIVE_INFORMATION):
            # Fast-path web search without LLM action prompt delay
            query = intent_result.entity or text
            search_result = self.execute_action({"action": "search_web", "value": query})
            if search_result == "SEARCH_OFFLINE":
                self._speak_and_record("I cannot search the web because I am offline.", img_path)
                return
            elif search_result == "SEARCH_EMPTY":
                self._speak_and_record("I searched, but I could not find any information about that.", img_path)
                return
            elif search_result == "SEARCH_ERROR":
                self._speak_and_record("I cannot reach the internet right now.", img_path)
                return
            elif search_result:
                summary_prompt = [
                    {
                        "role": "system",
                        "content": (
                            "You are ARIS, a helpful voice assistant speaking directly to the user. "
                            "Using the provided search results, answer the user's question directly and concisely "
                            "in a natural conversational sentence for speech. "
                            "Do NOT output markdown bullet points, asterisks, URLs, or JSON."
                        ),
                    },
                    {"role": "user", "content": f"RESULT: {search_result}\nUser Question: {text}"},
                ]
                self.state_manager.set_state(BotStates.THINKING, "Reading search results...")
                self.state_manager.sound_manager.start_thinking_sound_loop()

                target_model = self.llm_manager.text_model
                final_text = self.llm_manager.chat(summary_prompt, model=target_model)
                self.state_manager.sound_manager.stop_thinking_sound_loop()
                self._speak_and_record(final_text, img_path)
                return

        elif intent_result.intent == Intent.MEDIA_REQUEST:
            self._handle_media_request(text=text, entity=intent_result.entity, img_path=img_path)
            return

        # 3. Standard Local LLM Reasoning & Streaming Path (General query, Vision with image, or Fallback)

        target_model = self.llm_manager.vision_model if img_path else self.llm_manager.text_model
        self.state_manager.set_state(BotStates.THINKING, "ARIS thinking...", cam_path=img_path)
        self.state_manager.sound_manager.start_thinking_sound_loop()

        messages = []
        if img_path:
            messages = [{"role": "user", "content": text, "images": [img_path]}]
        else:
            if intent_result.intent == Intent.GENERAL_LOCAL_QUERY:
                local_prompt = (
                    "You are ARIS, an offline-first multimodal AI assistant. Personality: Helpful, intelligent, concise, responsive. "
                    "Style: Clear and direct. Short sentences. Friendly and proactive. "
                    "Answer the user's question directly in natural conversational language. Do NOT output JSON or action tools."
                )
                messages = [{"role": "system", "content": local_prompt}] + self.session_memory + [{"role": "user", "content": text}]
            else:
                messages = self.permanent_memory + self.session_memory + [{"role": "user", "content": text}]

        full_response = ""
        sentence_buffer = ""
        is_action_mode = False

        try:
            stream = self.llm_manager.chat_stream(messages, model=target_model)

            for chunk in stream:
                if is_interrupted_func and is_interrupted_func():
                    break
                content = chunk["message"]["content"]
                full_response += content

                # Check if full_response has any action or JSON markers
                if any(m in full_response for m in ['{"action"', "{'action'", '```json', '"action":', "'action':"]):
                    is_action_mode = True
                    self.state_manager.sound_manager.stop_thinking_sound_loop()
                    continue

                if is_action_mode:
                    continue

                self.state_manager.sound_manager.stop_thinking_sound_loop()
                if self.state_manager.current_state != BotStates.SPEAKING:
                    self.state_manager.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
                    if self.stream_text_callback:
                        self.stream_text_callback("ARIS: ", newline=False)

                if self.stream_text_callback:
                    self.stream_text_callback(content, newline=False)

                sentence_buffer += content
                if any(punct in content for punct in ".!?\n"):
                    clean = _clean_for_speech(sentence_buffer)
                    if clean and re.search(r"[a-zA-Z0-9]", clean):
                        if self.tts_enqueue_callback:
                            self.tts_enqueue_callback(clean)
                    sentence_buffer = ""

            # Handle action tools
            if is_action_mode:
                action_data = self.extract_action(full_response)
                if action_data:
                    tool_result = self.execute_action(action_data)

                    if tool_result and tool_result.startswith("CHAT_FALLBACK::"):
                        chat_text = tool_result.split("::", 1)[1]
                        self._speak_and_record(chat_text, img_path)
                        return

                    if tool_result == "VISION_AGENT_EXECUTED":
                        return

                    if tool_result == "IMAGE_CAPTURE_TRIGGERED":
                        if self.camera_callback:
                            new_img = self.camera_callback()
                            if new_img:
                                self.handle_request(text, img_path=new_img, is_interrupted_func=is_interrupted_func)
                                return

                    elif tool_result == "INVALID_ACTION":
                        self._speak_and_record("I am not sure how to do that.", img_path)

                    elif tool_result == "SEARCH_OFFLINE":
                        self._speak_and_record("I cannot search the web because I am offline.", img_path)

                    elif tool_result == "SEARCH_EMPTY":
                        self._speak_and_record("I searched, but I couldn't find any news about that.", img_path)

                    elif tool_result == "SEARCH_ERROR":
                        self._speak_and_record("I cannot reach the internet right now.", img_path)

                    elif tool_result:
                        summary_prompt = [
                            {
                                "role": "system",
                                "content": (
                                    "You are ARIS, a helpful voice assistant speaking directly to the user. "
                                    "Using the provided tool result, answer the user's question directly in a concise, "
                                    "conversational sentence for speech. "
                                    "Do NOT output markdown bullet points, asterisks, URLs, or JSON."
                                ),
                            },
                            {"role": "user", "content": f"RESULT: {tool_result}\nUser Question: {text}"},
                        ]
                        self.state_manager.set_state(BotStates.THINKING, "Reading...")
                        self.state_manager.sound_manager.start_thinking_sound_loop()

                        final_text = self.llm_manager.chat(summary_prompt, model=target_model)
                        self.state_manager.sound_manager.stop_thinking_sound_loop()
                        self._speak_and_record(final_text, img_path)
            else:
                if self.stream_text_callback:
                    self.stream_text_callback("", newline=True)
                print(f"[ARIS_DIAG 9] Full LLM response ({len(full_response)} chars):\n{full_response}\n", flush=True)
                self.session_memory.append({"role": "assistant", "content": full_response})

        except Exception as e:
            print(f"[ORCHESTRATOR ERROR] {e}", flush=True)
            self.state_manager.sound_manager.stop_thinking_sound_loop()
            self.state_manager.set_state(BotStates.ERROR, "Brain Freeze!")
            self._speak_and_record("I encountered an error trying to process that.", img_path)


    def _handle_vision_request(self, text: str, img_path: Optional[str] = None):
        """Process visual query via VisionAgent with natural language speech response."""
        self.state_manager.set_state(BotStates.THINKING, "ARIS looking...", cam_path=img_path)
        self.state_manager.sound_manager.start_thinking_sound_loop()

        if not self.vision_agent:
            # Fallback if no vision agent is injected: check legacy camera_callback or report
            if not img_path and self.camera_callback:
                new_img = self.camera_callback()
                if new_img:
                    self._handle_vision_request(text=text, img_path=new_img)
                    return
            self._speak_and_record("My vision system is not currently configured.", None)
            return

        # Execute vision reasoning
        if img_path:
            result_text = self.vision_agent.analyze_image(image_path=img_path, prompt=text)
            final_img = img_path
        else:
            result_text = self.vision_agent.capture_and_analyze(prompt=text)
            final_img = getattr(self.vision_agent, "last_captured_path", None) or getattr(
                getattr(self.vision_agent, "camera", None), "last_captured_path", None
            )


        self.state_manager.sound_manager.stop_thinking_sound_loop()

        # Format error messages for natural speech without raw JSON or tech jargon
        if result_text.startswith("Vision Error:") or result_text.startswith("OCR Error:"):
            lower_err = result_text.lower()
            if "camera is unavailable" in lower_err or "failed to capture" in lower_err:
                spoken_response = "I tried to access the camera, but could not capture an image."
            elif "vision model is unavailable" in lower_err or "backend is unavailable" in lower_err:
                spoken_response = "I cannot analyze the image because my vision model is unavailable."
            elif "not found" in lower_err:
                spoken_response = "I could not find the image file to analyze."
            else:
                spoken_response = "I encountered an error trying to process what I see."
        else:
            spoken_response = result_text

        self._speak_and_record(spoken_response, img_path=final_img)

    def _handle_media_request(self, text: str, entity: Optional[str] = None, img_path: Optional[str] = None):
        """Process media playback request or control command via MediaAgent."""
        if not self.media_agent:
            self._speak_and_record("My media system is not currently configured.", img_path)
            return

        lower = text.lower().strip().rstrip(".!?,;:")

        # 1. Pause command
        if re.search(r"^(please\s+)?(pause|pause\s+(the\s+)?(music|playback|audio|song|track))\b", lower):
            try:
                if self.media_agent.is_playing():
                    ok = self.media_agent.pause()
                    msg = "Music paused." if ok else "I could not pause the music."
                else:
                    msg = "There is no music playing right now."
            except Exception:
                msg = "I could not pause the music."
            self._speak_and_record(msg, img_path)
            return

        # 2. Resume command
        if re.search(r"^(please\s+)?(resume|unpause|continue|resume\s+(the\s+)?(music|playback|audio|song|track))\b", lower):
            try:
                if self.media_agent.get_state() == MediaState.PAUSED:
                    ok = self.media_agent.resume()
                    msg = "Resuming playback." if ok else "I could not resume playback."
                else:
                    msg = "There is no paused music to resume."
            except Exception:
                msg = "I could not resume playback."
            self._speak_and_record(msg, img_path)
            return

        # 3. Stop command
        if re.search(r"^(please\s+)?(stop|stop\s+(the\s+)?(music|playback|audio|song|track))\b", lower):
            try:
                self.media_agent.stop()
            except Exception:
                pass
            self._speak_and_record("Music stopped.", img_path)
            return


        # 4. Play query
        raw_query = entity if entity else text
        query_to_play = re.sub(r"^(play|stream|listen to)(\s+(the\s+|a\s+)?(song|track|music))?(\s+by)?\s+", "", raw_query, flags=re.IGNORECASE).strip()
        query_to_play = re.sub(r"^(the\s+|a\s+)?(song|track|music)\s+", "", query_to_play, flags=re.IGNORECASE).strip()
        query_to_play = re.sub(r"^by\s+", "", query_to_play, flags=re.IGNORECASE).strip()
        query_to_play = re.sub(r"\s+(on|from)\s+youtube$", "", query_to_play, flags=re.IGNORECASE).strip()
        query_to_play = query_to_play.rstrip(".!?,;:").strip()
        if not query_to_play or query_to_play.lower() in ("a song", "music", "something", "track", "youtube"):
            query_to_play = text

        self.state_manager.set_state(BotStates.THINKING, "Searching media...")
        self.state_manager.sound_manager.start_thinking_sound_loop()

        try:
            resp = self.media_agent.play_query(query_to_play)
            spoken_text = resp.message if hasattr(resp, "message") else str(resp)
        except Exception:
            spoken_text = "Media playback encountered an error."

        self.state_manager.sound_manager.stop_thinking_sound_loop()
        self._speak_and_record(spoken_text, img_path)

    def _speak_and_record(self, text: str, img_path: str = None):
        """Helper to send a message to TTS, screen, and session memory."""
        self.state_manager.sound_manager.stop_thinking_sound_loop()
        clean_text = _clean_for_speech(text)
        if not clean_text:
            print(f"[ORCHESTRATOR] Blocked internal JSON or empty text from Piper TTS: '{text}'", flush=True)
            return

        self.state_manager.set_state(BotStates.SPEAKING, "Speaking...", cam_path=img_path)
        if self.stream_text_callback:
            self.stream_text_callback("ARIS: ", newline=False)
            self.stream_text_callback(clean_text, newline=True)
        if self.tts_enqueue_callback:
            self.tts_enqueue_callback(clean_text)
        self.session_memory.append({"role": "assistant", "content": clean_text})
