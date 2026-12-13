"""ARIS Phase 8.6: Real Voice Media Commands & LibVLC Pipeline Test.

Demonstrates the real end-to-end audio pipeline without physical microphone:
WAV Audio Input -> Faster-Whisper STT -> IntentRouter -> Orchestrator -> MediaAgent -> SystemMediaPlayer (LibVLC).

Also rigorously tests concurrency and audio isolation between LibVLC and sounddevice.
"""

import sys
import os
import time
import subprocess

sys.path.insert(0, ".")

import sounddevice as sd
from core.state_manager import StateManager, SoundManager
from core.llm_manager import LLMManager
from core.intent_router import IntentRouter, Intent
from core.orchestrator import Orchestrator
from memory.memory_manager import MemoryManager
from memory.mock_memory import MockMemoryStore
from tools.media_player import SystemMediaPlayer, MediaState
from tools.media_search import MockMediaSearch, MediaResult
from agents.media_agent import MediaAgent
from agents.audio_agent import AudioAgent

SYSTEM_PROMPT = "You are ARIS, an offline multimodal AI assistant."
LOCAL_AUDIO = os.path.abspath("scratch/test_long_song.wav")


def synthesize_wav_with_piper(text: str, output_wav: str):
    """Use Piper TTS binary to create a clean test audio file."""
    if os.path.exists(output_wav):
        os.remove(output_wav)
    piper_bin = "./piper/piper.exe" if os.path.exists("./piper/piper.exe") else "piper"
    voice_model = "piper/en_GB-semaine-medium.onnx"
    proc = subprocess.Popen(
        [piper_bin, "--model", voice_model, "--output_file", output_wav],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    proc.communicate(input=text.encode("utf-8"))
    assert os.path.exists(output_wav) and os.path.getsize(output_wav) > 0, f"Failed to generate {output_wav}"


def run_tests():
    print("=" * 80)
    print("ARIS PHASE 8.6: REAL VOICE MEDIA PIPELINE & AUDIO ISOLATION TEST")
    print("=" * 80)

    # 1. Generate real synthetic WAV files using Piper TTS
    print("\n[STEP 1] Generating test WAV audio commands using Piper TTS...")
    test_files = {
        "play": "scratch/voice_cmd_play.wav",
        "pause": "scratch/voice_cmd_pause.wav",
        "resume": "scratch/voice_cmd_resume.wav",
        "stop": "scratch/voice_cmd_stop.wav",
    }
    synthesize_wav_with_piper("Play music by Queen.", test_files["play"])
    synthesize_wav_with_piper("Please pause the music.", test_files["pause"])
    synthesize_wav_with_piper("Continue the music.", test_files["resume"])
    synthesize_wav_with_piper("Stop the music.", test_files["stop"])

    print("  PASS: All 4 voice command WAV files successfully generated.")

    # 2. Setup production components with real AudioAgent, SystemMediaPlayer, LibVLC
    print("\n[STEP 2] Initializing production pipeline components...")
    sound_mgr = SoundManager()
    state_mgr = StateManager(sound_mgr)
    llm_mgr = LLMManager()
    intent_router = IntentRouter(llm_manager=llm_mgr)
    audio_agent = AudioAgent()

    # Configure MockMediaSearch with local playable WAV
    catalog = [
        MediaResult(
            title="Bohemian Rhapsody",
            artist_or_channel="Queen",
            source_url=LOCAL_AUDIO,
            source_type="local",
            duration=354.0,
        )
    ]
    media_search = MockMediaSearch(catalog=catalog)
    media_player = SystemMediaPlayer()
    media_agent = MediaAgent(media_search=media_search, media_player=media_player)

    spoken_tts_chunks = []

    def tts_callback(text):
        spoken_tts_chunks.append(text)

    orchestrator = Orchestrator(
        state_manager=state_mgr,
        llm_manager=llm_mgr,
        system_prompt=SYSTEM_PROMPT,
        intent_router=intent_router,
        media_agent=media_agent,
        memory_manager=MemoryManager(MockMemoryStore()),
        tts_enqueue_callback=tts_callback,
    )
    print("  PASS: Production Orchestrator, MediaAgent, and LibVLC initialized.")

    # 3. Audio Input -> Faster-Whisper -> Orchestrator -> MediaAgent -> LibVLC PLAY
    print("\n[STEP 3] Testing Real Voice Pipeline: PLAY command...")
    spoken_tts_chunks.clear()
    transcript_play = audio_agent.transcribe(test_files["play"])
    print(f"  [WHISPER TRANSCRIPT]: '{transcript_play}'")
    assert transcript_play, "Whisper returned empty transcript"
    assert "queen" in transcript_play.lower(), f"Unexpected transcript: {transcript_play}"

    orchestrator.handle_request(transcript_play)
    time.sleep(0.3)
    assert media_player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {media_player.get_state()}"
    assert len(spoken_tts_chunks) > 0
    spoken = spoken_tts_chunks[-1]
    assert "Queen" in spoken or "Bohemian" in spoken
    print(f"  PASS: Playback successfully started in LibVLC. State: {media_player.get_state().name}")
    print(f"  PASS: Natural response sent to TTS: '{spoken}'")

    # 4. Concurrency & Audio Isolation Test during playback
    print("\n[STEP 4] Testing Audio Isolation: invoking sounddevice.stop() during LibVLC playback...")
    sd.stop()
    time.sleep(0.1)
    # Verify LibVLC playback continues completely unaffected by sounddevice
    assert media_player.get_state() == MediaState.PLAYING, (
        f"sounddevice.stop() erroneously stopped LibVLC! State: {media_player.get_state()}"
    )
    assert media_player.is_playing() is True, "LibVLC stopped playing after sounddevice.stop()"
    print("  PASS: sounddevice.stop() had ZERO effect on LibVLC playback.")

    # 5. Audio Input -> Faster-Whisper -> Orchestrator -> PAUSE
    print("\n[STEP 5] Testing Real Voice Pipeline: PAUSE command...")
    spoken_tts_chunks.clear()
    transcript_pause = audio_agent.transcribe(test_files["pause"])
    print(f"  [WHISPER TRANSCRIPT]: '{transcript_pause}'")
    assert "pause" in transcript_pause.lower()

    orchestrator.handle_request(transcript_pause)
    time.sleep(0.2)
    assert media_player.get_state() == MediaState.PAUSED, f"Expected PAUSED, got {media_player.get_state()}"
    spoken = spoken_tts_chunks[-1]
    assert "paused" in spoken.lower()
    print(f"  PASS: Playback successfully paused in LibVLC. State: {media_player.get_state().name}")
    print(f"  PASS: Natural response sent to TTS: '{spoken}'")

    # 6. Audio Input -> Faster-Whisper -> Orchestrator -> RESUME
    print("\n[STEP 6] Testing Real Voice Pipeline: RESUME command...")
    spoken_tts_chunks.clear()
    transcript_resume = audio_agent.transcribe(test_files["resume"])
    print(f"  [WHISPER TRANSCRIPT]: '{transcript_resume}'")
    assert "unpause" in transcript_resume.lower() or "resume" in transcript_resume.lower() or "continue" in transcript_resume.lower()


    orchestrator.handle_request(transcript_resume)
    time.sleep(0.2)
    assert media_player.get_state() == MediaState.PLAYING, f"Expected PLAYING, got {media_player.get_state()}"
    spoken = spoken_tts_chunks[-1]
    assert "resum" in spoken.lower()
    print(f"  PASS: Playback successfully resumed in LibVLC. State: {media_player.get_state().name}")
    print(f"  PASS: Natural response sent to TTS: '{spoken}'")

    # 7. Audio Input -> Faster-Whisper -> Orchestrator -> STOP
    print("\n[STEP 7] Testing Real Voice Pipeline: STOP command...")
    spoken_tts_chunks.clear()
    transcript_stop = audio_agent.transcribe(test_files["stop"])
    print(f"  [WHISPER TRANSCRIPT]: '{transcript_stop}'")
    assert "stop" in transcript_stop.lower()

    orchestrator.handle_request(transcript_stop)
    time.sleep(0.2)
    assert media_player.get_state() == MediaState.STOPPED, f"Expected STOPPED, got {media_player.get_state()}"
    spoken = spoken_tts_chunks[-1]
    assert "stopped" in spoken.lower()
    print(f"  PASS: Playback successfully stopped in LibVLC. State: {media_player.get_state().name}")
    print(f"  PASS: Natural response sent to TTS: '{spoken}'")

    # 8. Check library imports for zero sounddevice leakage
    print("\n[STEP 8] Verifying zero sounddevice imports in media modules...")
    with open("tools/media_player.py", "r") as f:
        mp_code = f.read()
    with open("agents/media_agent.py", "r") as f:
        ma_code = f.read()
    assert "import sounddevice" not in mp_code and "from sounddevice" not in mp_code, "sounddevice imported in tools/media_player.py"
    assert "import sounddevice" not in ma_code and "from sounddevice" not in ma_code, "sounddevice imported in agents/media_agent.py"
    print("  PASS: tools/media_player.py and agents/media_agent.py are completely free of sounddevice.")

    # 9. Clean release of LibVLC resources
    print("\n[STEP 9] Releasing SystemMediaPlayer LibVLC resources...")
    media_player.release()
    print("  PASS: LibVLC resources cleanly released.")

    print("\n" + "=" * 80)
    print("ALL REAL VOICE MEDIA PIPELINE & AUDIO ISOLATION TESTS PASSED!")
    print("=" * 80)


if __name__ == "__main__":
    run_tests()
