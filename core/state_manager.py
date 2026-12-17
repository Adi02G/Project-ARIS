"""ARIS State & Audio Feedback Manager.

Coordinates assistant visual face states (idle, listening, thinking, speaking,
capturing, warmup, searching, offline, error) and sound effects.
"""

import os
import random
import threading
import time
import wave
import numpy as np
import scipy.signal
import sounddevice as sd


class BotStates:
    """Supported ARIS runtime operational states."""
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ERROR = "error"
    CAPTURING = "capturing"
    WARMUP = "warmup"
    SEARCHING = "searching"
    OFFLINE = "offline"


# Module-level audio output lock for shared serialization between SoundManager and TTS playback
AUDIO_OUTPUT_LOCK = threading.Lock()


class SoundManager:
    """Manages sound effects and thinking loops with hardware rate awareness."""

    def __init__(self, base_dir="sounds", audio_lock=None):
        self.base_dir = base_dir
        self.greeting_dir = os.path.join(base_dir, "greeting_sounds")
        self.ack_dir = os.path.join(base_dir, "ack_sounds")
        self.thinking_dir = os.path.join(base_dir, "thinking_sounds")
        self.error_dir = os.path.join(base_dir, "error_sounds")

        self.audio_lock = audio_lock if audio_lock is not None else AUDIO_OUTPUT_LOCK
        self.thinking_sound_active = threading.Event()
        self._thinking_thread = None

    def get_random_sound(self, directory):
        """Retrieve a random WAV sound file path from a directory."""
        if os.path.exists(directory):
            files = [f for f in os.listdir(directory) if f.lower().endswith(".wav")]
            return os.path.join(directory, random.choice(files)) if files else None
        return None

    def play_sound(self, file_path):
        """Play a WAV audio file safely matching device sample rate."""
        if not file_path or not os.path.exists(file_path):
            return

        with self.audio_lock:
            try:
                with wave.open(file_path, "rb") as wf:
                    file_sr = wf.getframerate()
                    data = wf.readframes(wf.getnframes())
                    audio = np.frombuffer(data, dtype=np.int16)

                try:
                    device_info = sd.query_devices(kind="output")
                    native_rate = int(device_info.get("default_samplerate", 48000))
                except Exception:
                    native_rate = 48000

                playback_rate = file_sr
                try:
                    sd.check_output_settings(device=None, samplerate=file_sr)
                except Exception:
                    playback_rate = native_rate
                    num_samples = int(len(audio) * (native_rate / file_sr))
                    audio = scipy.signal.resample(audio, num_samples).astype(np.int16)

                sd.play(audio, playback_rate)
                sd.wait()
            except Exception as e:
                # Sound feedback should never crash the core assistant
                pass

    def play_greeting(self):
        """Play a random greeting/ready sound."""
        sound = self.get_random_sound(self.greeting_dir)
        if sound:
            self.play_sound(sound)

    def play_ack(self):
        """Play an acknowledgement sound."""
        sound = self.get_random_sound(self.ack_dir)
        if sound:
            self.play_sound(sound)

    def play_error(self):
        """Play an error sound."""
        sound = self.get_random_sound(self.error_dir)
        if sound:
            self.play_sound(sound)

    def start_thinking_sound_loop(self):
        """Start repeating thinking sound loop in background."""
        if not self.thinking_sound_active.is_set():
            self.thinking_sound_active.set()
            self._thinking_thread = threading.Thread(
                target=self._run_thinking_loop, daemon=True
            )
            self._thinking_thread.start()

    def stop_thinking_sound_loop(self, timeout=0.5):
        """Stop thinking sound loop and wait briefly for thread to exit."""
        self.thinking_sound_active.clear()
        if self._thinking_thread and self._thinking_thread.is_alive():
            if threading.current_thread() != self._thinking_thread:
                self._thinking_thread.join(timeout=timeout)

    def _run_thinking_loop(self):
        time.sleep(0.5)
        while self.thinking_sound_active.is_set():
            sound = self.get_random_sound(self.thinking_dir)
            if sound:
                self.play_sound(sound)
            for _ in range(50):
                if not self.thinking_sound_active.is_set():
                    return
                time.sleep(0.1)


class SilentSoundManager(SoundManager):
    """Headless / silent sound manager for server, background, and test environments.

    Suppresses all laptop speaker playback and thinking sound threads,
    preventing PortAudio / sounddevice hardware access while preserving
    the full SoundManager interface.
    """

    def __init__(self, base_dir="sounds", audio_lock=None):
        super().__init__(base_dir=base_dir, audio_lock=audio_lock)

    def play_sound(self, file_path):
        """No-op: suppress audio playback completely."""
        pass

    def play_greeting(self):
        """No-op: suppress audio playback completely."""
        pass

    def play_ack(self):
        """No-op: suppress audio playback completely."""
        pass

    def play_error(self):
        """No-op: suppress audio playback completely."""
        pass

    def start_thinking_sound_loop(self):
        """No-op: do not spawn background audio playback loop."""
        pass

    def stop_thinking_sound_loop(self, timeout=0.5):
        """No-op."""
        pass


class StateManager:
    """Coordinates ARIS operational states, UI notifications, and sounds."""

    def __init__(self, sound_manager=None):
        self.current_state = BotStates.WARMUP
        self.status_message = "ARIS initializing..."
        self.sound_manager = sound_manager or SoundManager()
        self._listeners = []
        self._lock = threading.Lock()

    def register_listener(self, callback):
        """Register a callback to be called on state changes.
        
        callback signature: (state: str, message: str, cam_path: str|None)
        """
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unregister_listener(self, callback):
        """Unregister a state change callback."""
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def set_state(self, state, message=None, cam_path=None):
        """Transition ARIS to a new state and notify registered listeners."""
        with self._lock:
            self.current_state = state
            if message is not None:
                self.status_message = message
            status_msg = self.status_message
            listeners = list(self._listeners)

        # Notify UI / external listeners
        for listener in listeners:
            try:
                listener(state, status_msg, cam_path)
            except Exception as e:
                print(f"[STATE ERROR] Listener failed: {e}", flush=True)

    def get_state(self):
        """Return the current state and message."""
        with self._lock:
            return self.current_state, self.status_message
