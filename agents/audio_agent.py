"""ARIS Audio Agent — Audio Input, Output, STT, and TTS Coordination.

Encapsulates:
1. Piper Text-to-Speech (real-time streamed playback via sounddevice)
2. Microphone input configuration and device querying
3. Audio capture (adaptive silence detection and PTT)
4. Speech-to-Text transcription (faster-whisper / whisper.cpp)
5. Wake-word detection (openwakeword)
"""

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from typing import Callable, List, Optional

import numpy as np
import scipy.signal
import sounddevice as sd


class AudioAgent:
    """Manages all audio input/output, speech synthesis, transcription, and wake word detection."""

    def __init__(
        self,
        voice_model: str = "piper/en_GB-semaine-medium.onnx",
        wake_word_model: str = "./wakeword.onnx",
        wake_word_threshold: float = 0.5,
        input_device=None,
        input_sample_rate: Optional[int] = None,
        sound_manager=None,
    ):
        self.voice_model = voice_model
        self.wake_word_model_path = wake_word_model
        self.wake_word_model = wake_word_model
        self.wake_word_threshold = wake_word_threshold
        self.input_device = self.resolve_input_device(input_device)
        self.input_sample_rate = input_sample_rate
        self.sound_manager = sound_manager

        # TTS state
        self.current_audio_process: Optional[subprocess.Popen] = None
        self.tts_queue: List[str] = []
        self.tts_queue_lock = threading.Lock()
        self.tts_active = threading.Event()
        self.tts_thread: Optional[threading.Thread] = None
        self.tts_running = threading.Event()
        self.current_volume: int = 0

        # Interrupt flag callable
        self._external_interrupt_check: Optional[Callable[[], bool]] = None

        # STT model cache
        self._whisper_model = None

        # Wake word model
        self.oww_model = None

    # =========================================================================
    # DEVICE RESOLUTION HELPERS
    # =========================================================================

    @staticmethod
    def resolve_input_device(requested):
        """Query sounddevice to match an input device by name or index."""
        if requested in (None, "", "default"):
            return None

        try:
            devices = sd.query_devices()
        except Exception as e:
            print(f"[AUDIO] Device query failed: {e}", flush=True)
            return None

        if isinstance(requested, int) or (isinstance(requested, str) and requested.isdigit()):
            index = int(requested)
            if 0 <= index < len(devices):
                return index
            print(f"[AUDIO] Input device index not found: {index}", flush=True)
            return None

        requested_lower = str(requested).lower()
        for idx, dev in enumerate(devices):
            if dev.get("max_input_channels", 0) > 0 and requested_lower in dev.get("name", "").lower():
                return idx

        print(f"[AUDIO] Input device name not found: {requested}", flush=True)
        return None

    def get_input_samplerate(self, preferred: Optional[int] = None) -> int:
        """Find a hardware-compatible input sample rate."""
        candidates = []
        if preferred or self.input_sample_rate:
            candidates.append(preferred or self.input_sample_rate)

        try:
            device_info = sd.query_devices(self.input_device)
            if "default_samplerate" in device_info:
                candidates.append(int(device_info["default_samplerate"]))
        except Exception:
            pass

        candidates.extend([48000, 44100, 32000, 16000])
        seen = set()
        for rate in candidates:
            if not rate or rate in seen:
                continue
            seen.add(rate)
            try:
                sd.check_input_settings(
                    device=self.input_device, samplerate=rate, channels=1, dtype="int16"
                )
                return rate
            except Exception:
                continue

        return int(candidates[0]) if candidates else 44100

    # =========================================================================
    # PIPER TTS & AUDIO PLAYBACK (STEP 3)
    # =========================================================================

    @staticmethod
    def _find_piper_binary() -> str:
        """Locate the Piper TTS binary across platforms."""
        candidates = ["./piper/piper", "./piper/piper.exe", "piper"]
        for cand in candidates:
            if os.path.exists(cand):
                return cand
            found = shutil.which(cand)
            if found:
                return found
        return "piper"

    def speak(
        self,
        text: str,
        interrupt_check: Optional[Callable[[], bool]] = None,
        volume_callback: Optional[Callable[[int], None]] = None,
    ) -> bool:
        """Synthesize text via Piper and stream raw PCM audio through sounddevice."""
        clean = re.sub(r"[^\w\s,.!?:-]", "", text)
        if not clean.strip():
            return False

        print(f"[AUDIO_AGENT] Piper speaking: '{clean}'", flush=True)
        piper_bin = self._find_piper_binary()

        try:
            self.current_audio_process = subprocess.Popen(
                [piper_bin, "--model", self.voice_model, "--output-raw"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )

            if self.current_audio_process.stdin:
                self.current_audio_process.stdin.write(clean.encode() + b"\n")
                self.current_audio_process.stdin.close()

            try:
                device_info = sd.query_devices(kind="output")
                native_rate = int(device_info["default_samplerate"])
            except Exception:
                native_rate = 48000

            PIPER_RATE = 22050
            use_native_rate = False

            try:
                sd.check_output_settings(device=None, samplerate=PIPER_RATE)
            except Exception:
                use_native_rate = True

            target_rate = native_rate if use_native_rate else PIPER_RATE

            with sd.RawOutputStream(
                samplerate=target_rate,
                channels=1,
                dtype="int16",
                device=None,
                latency="low",
                blocksize=2048,
            ) as stream:
                while True:
                    if interrupt_check and interrupt_check():
                        print("[AUDIO_AGENT] Speech playback interrupted.", flush=True)
                        break

                    if self._external_interrupt_check and self._external_interrupt_check():
                        print("[AUDIO_AGENT] External interrupt triggered.", flush=True)
                        break

                    if not self.current_audio_process or not self.current_audio_process.stdout:
                        break

                    data = self.current_audio_process.stdout.read(4096)
                    if not data:
                        break

                    audio_chunk = np.frombuffer(data, dtype=np.int16)
                    if len(audio_chunk) > 0:
                        vol = int(np.max(np.abs(audio_chunk)))
                        self.current_volume = vol
                        if volume_callback:
                            volume_callback(vol)

                        if use_native_rate:
                            num_samples = int(len(audio_chunk) * (native_rate / PIPER_RATE))
                            audio_chunk = scipy.signal.resample(audio_chunk, num_samples).astype(np.int16)

                        stream.write(audio_chunk.tobytes())
                    else:
                        self.current_volume = 0
                        if volume_callback:
                            volume_callback(0)

                time.sleep(0.3)

            return True

        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] TTS playback failed: {e}", flush=True)
            return False

        finally:
            self.current_volume = 0
            if volume_callback:
                volume_callback(0)
            if self.current_audio_process:
                try:
                    if self.current_audio_process.stdout:
                        self.current_audio_process.stdout.close()
                    if self.current_audio_process.poll() is None:
                        self.current_audio_process.terminate()
                except Exception:
                    pass
                self.current_audio_process = None

    # =========================================================================
    def is_tts_busy(self) -> bool:
        """Check if TTS queue has pending sentences or audio is actively playing."""
        with self.tts_queue_lock:
            return bool(self.tts_queue) or self.tts_active.is_set()

    def enqueue_tts(self, text: str):
        """Add text sentence to the background speech queue."""
        with self.tts_queue_lock:
            self.tts_queue.append(text)

    def start_tts_worker(self, interrupt_check: Optional[Callable[[], bool]] = None):
        """Start the background TTS consumer thread."""
        self._external_interrupt_check = interrupt_check
        self.tts_running.set()
        self.tts_thread = threading.Thread(target=self._tts_worker_loop, daemon=True)
        self.tts_thread.start()

    def stop_tts_worker(self):
        """Stop background TTS worker."""
        self.tts_running.clear()
        self.interrupt_tts()

    def interrupt_tts(self):
        """Cancel queued and currently speaking TTS."""
        with self.tts_queue_lock:
            self.tts_queue.clear()
            self.tts_active.clear()
        if self.current_audio_process:
            try:
                self.current_audio_process.terminate()
            except Exception:
                pass
            self.current_audio_process = None

    def wait_for_tts(self, stall_timeout: float = 10.0, interrupt_check: Optional[Callable[[], bool]] = None):
        """Block until all queued TTS speech has completed playing.
        Does not time out while speech is actively progressing."""
        last_progress = time.time()
        while True:
            if interrupt_check and interrupt_check():
                break

            with self.tts_queue_lock:
                busy = bool(self.tts_queue) or self.tts_active.is_set()

            if not busy:
                break

            # If TTS is actively speaking, refresh progress timer
            if self.tts_active.is_set():
                last_progress = time.time()
            elif time.time() - last_progress > stall_timeout:
                print("[AUDIO_AGENT WARNING] TTS wait stalled (inactivity timeout).", flush=True)
                break

            time.sleep(0.05)

    def _tts_worker_loop(self):
        """Dedicated background consumer for synthesized speech queue."""
        while self.tts_running.is_set():
            text = None
            with self.tts_queue_lock:
                if self.tts_queue:
                    text = self.tts_queue.pop(0)
                    self.tts_active.set()
                else:
                    self.tts_active.clear()

            if text:
                self.speak(text, interrupt_check=self._external_interrupt_check)
                with self.tts_queue_lock:
                    if not self.tts_queue:
                        self.tts_active.clear()
            else:
                time.sleep(0.02)

    # =========================================================================
    # MICROPHONE RECORDING (STEP 4)
    # =========================================================================

    def record_voice_adaptive(
        self,
        filename: str = "input.wav",
        silence_threshold: float = 0.0015,
        silence_duration: float = 1.8,
        pre_speech_timeout: float = 6.0,
        max_record_time: float = 45.0,
    ) -> Optional[str]:
        """Record audio adaptively with ambient noise calibration and two-stage speech/silence detection.

        Allows the user up to pre_speech_timeout seconds to begin speaking, accommodates natural
        inter-clause pauses, and halts recording after trailing silence or max_record_time.
        """
        print("[AUDIO_AGENT] Recording (Adaptive)...", flush=True)
        time.sleep(0.3)
        samplerate = self.get_input_samplerate()

        buffer = []
        chunk_duration = 0.05
        chunk_size = int(samplerate * chunk_duration)

        trailing_silence_chunks = int(silence_duration / chunk_duration)
        pre_speech_chunks = int(pre_speech_timeout / chunk_duration)
        max_chunks = int(max_record_time / chunk_duration)
        min_speech_chunks = int(0.4 / chunk_duration)

        recorded_chunks = 0
        ambient_samples = []
        has_spoken = False
        speech_chunks = 0
        silent_chunks = 0
        recording_done = False

        dynamic_speech_thresh = 0.0020
        dynamic_silence_thresh = 0.0012

        def callback(indata, frames, time_info, status):
            nonlocal recorded_chunks, has_spoken, speech_chunks, silent_chunks, recording_done
            nonlocal dynamic_speech_thresh, dynamic_silence_thresh

            chunk = indata.copy()
            buffer.append(chunk)
            recorded_chunks += 1

            vol = np.linalg.norm(chunk) / np.sqrt(len(chunk))

            # Dynamic noise floor calibration over first 6 chunks (~300ms)
            if recorded_chunks <= 6:
                ambient_samples.append(vol)
                if recorded_chunks == 6:
                    ambient_rms = float(np.mean(ambient_samples))
                    dynamic_speech_thresh = max(0.0018, ambient_rms * 2.2)
                    dynamic_silence_thresh = max(0.0010, ambient_rms * 1.35)
                return

            if not has_spoken:
                # Stage 1: Waiting for speech onset
                if vol > dynamic_speech_thresh:
                    has_spoken = True
                    speech_chunks += 1
                    silent_chunks = 0
                elif recorded_chunks >= pre_speech_chunks:
                    # Timed out waiting for user speech
                    recording_done = True
            else:
                # Stage 2: Speech detected, monitor for trailing silence
                if vol >= dynamic_silence_thresh:
                    speech_chunks += 1
                    silent_chunks = 0
                else:
                    silent_chunks += 1
                    if silent_chunks >= trailing_silence_chunks and speech_chunks >= min_speech_chunks:
                        recording_done = True

        try:
            try:
                sd.stop()
            except Exception:
                pass
            time.sleep(0.1)

            with sd.InputStream(
                samplerate=samplerate,
                channels=1,
                callback=callback,
                device=self.input_device,
                blocksize=chunk_size,
            ):
                while not recording_done and recorded_chunks < max_chunks:
                    sd.sleep(int(chunk_duration * 1000))
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Adaptive Recording Failed: {e}", flush=True)
            return None

        return self.save_audio_buffer(buffer, filename, samplerate)

    def record_voice_ptt(
        self,
        recording_active_event: threading.Event,
        filename: str = "input.wav",
    ) -> Optional[str]:
        """Record audio while recording_active_event is set."""
        if self.is_tts_busy():
            print("[AUDIO_AGENT] Halting remaining speech for PTT recording...", flush=True)
            self.interrupt_tts()

        print("[AUDIO_AGENT] Recording (PTT)...", flush=True)
        samplerate = self.get_input_samplerate()

        buffer = []

        def callback(indata, frames, time_info, status):
            buffer.append(indata.copy())

        try:
            try:
                sd.stop()
            except Exception:
                pass
            time.sleep(0.05)

            with sd.InputStream(
                samplerate=samplerate,
                channels=1,
                callback=callback,
                device=self.input_device,
            ):
                while recording_active_event.is_set():
                    sd.sleep(50)
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] PTT Recording Failed: {e}", flush=True)
            return None

        return self.save_audio_buffer(buffer, filename, samplerate)

    def save_audio_buffer(self, buffer, filename: str, samplerate: int = 16000) -> Optional[str]:
        """Save captured in-memory audio buffer to standard WAV file with nominal gain normalization."""
        if not buffer:
            return None
        audio_data = np.concatenate(buffer, axis=0).flatten()
        audio_data = np.nan_to_num(audio_data, nan=0.0, posinf=0.0, neginf=0.0)

        if np.issubdtype(audio_data.dtype, np.floating):
            peak = np.max(np.abs(audio_data))
            if peak > 0 and peak < 0.35:
                boost = min(0.70 / peak, 8.0)
                audio_data = audio_data * boost
            audio_data = np.clip(audio_data, -1.0, 1.0)
            pcm_data = (audio_data * 32767).astype(np.int16)
        else:
            pcm_data = audio_data.astype(np.int16)

        with wave.open(filename, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(samplerate)
            wf.writeframes(pcm_data.tobytes())

        if self.sound_manager and hasattr(self.sound_manager, "play_ack"):
            self.sound_manager.play_ack()

        return filename

    # =========================================================================
    # SPEECH-TO-TEXT (STEP 4)
    # =========================================================================

    def transcribe(self, filename: str) -> str:
        """Transcribe an audio file using whisper.cpp (if compiled) or faster-whisper."""
        print(f"[AUDIO_AGENT] Transcribing '{filename}'...", flush=True)
        try:
            whisper_bin = "./whisper.cpp/build/bin/whisper-cli"
            if os.path.exists(whisper_bin):
                result = subprocess.run(
                    [
                        whisper_bin,
                        "-m",
                        "./whisper.cpp/models/ggml-base.en.bin",
                        "-l",
                        "en",
                        "-t",
                        "4",
                        "-f",
                        filename,
                    ],
                    capture_output=True,
                    text=True,
                )
                transcription_lines = result.stdout.strip().split("\n")
                if transcription_lines and transcription_lines[-1].strip():
                    last_line = transcription_lines[-1].strip()
                    if "]" in last_line:
                        transcription = last_line.split("]")[1].strip()
                    else:
                        transcription = last_line
                else:
                    transcription = ""
                print(f"[AUDIO_AGENT] Heard (whisper.cpp): '{transcription}'", flush=True)
                return transcription.strip()
            else:
                if self._whisper_model is None:
                    from faster_whisper import WhisperModel
                    print("[AUDIO_AGENT] Loading Faster-Whisper (tiny.en)...", flush=True)
                    self._whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")

                segments, _ = self._whisper_model.transcribe(
                    filename,
                    condition_on_previous_text=False,
                    vad_filter=True,
                )
                transcription = " ".join(seg.text for seg in segments).strip()
                print(f"[AUDIO_AGENT] Heard (faster-whisper): '{transcription}'", flush=True)
                return transcription.strip()
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Transcription Error: {e}", flush=True)
            return ""

    def listen(
        self,
        mode: str = "adaptive",
        recording_active_event: Optional[threading.Event] = None,
        filename: str = "input.wav",
    ) -> str:
        """Convenience method: record speech from microphone and transcribe to text."""
        audio_file = None
        if mode == "ptt" and recording_active_event:
            audio_file = self.record_voice_ptt(recording_active_event, filename=filename)
        else:
            audio_file = self.record_voice_adaptive(filename=filename)

        if not audio_file:
            return ""
        return self.transcribe(audio_file)

    # =========================================================================
    # WAKE-WORD DETECTION (STEP 5)
    # =========================================================================

    def load_wake_word(self) -> bool:
        """Load OpenWakeWord model."""
        if not os.path.exists(self.wake_word_model):
            print(f"[AUDIO_AGENT WARNING] Wake Word model '{self.wake_word_model}' not found.", flush=True)
            self.oww_model = None
            return False

        try:
            from openwakeword.model import Model
            self.oww_model = Model(wakeword_models=[self.wake_word_model], inference_framework="onnx")
            print("[AUDIO_AGENT] Wake Word Loaded (New API).", flush=True)
            return True
        except Exception as e:
            print(f"[AUDIO_AGENT ERROR] Failed to load wake word model: {e}", flush=True)
            self.oww_model = None
            return False

    def wait_for_wake_word(self, ptt_event: Optional[threading.Event] = None) -> str:
        """Continuously capture audio and detect wake word."""
        if self.oww_model:
            self.oww_model.reset()

        if self.oww_model is None:
            if ptt_event:
                ptt_event.wait()
                ptt_event.clear()
                return "PTT"
            return "NO_MODEL"

        CHUNK_SIZE = 1280
        OWW_SAMPLE_RATE = 16000

        input_rate = self.get_input_samplerate(self.input_sample_rate)
        use_resampling = (input_rate != OWW_SAMPLE_RATE)
        input_chunk_size = int(CHUNK_SIZE * (input_rate / OWW_SAMPLE_RATE)) if use_resampling else CHUNK_SIZE

        stream_args = {
            "samplerate": input_rate,
            "channels": 1,
            "dtype": "int16",
            "blocksize": input_chunk_size,
            "device": self.input_device,
        }

        while True:
            try:
                if self.is_tts_busy():
                    self.wait_for_tts(stall_timeout=10.0)
                try:
                    sd.stop()
                except Exception:
                    pass
                time.sleep(0.1)
                return self._listen_loop(stream_args, input_chunk_size, CHUNK_SIZE, use_resampling, ptt_event)
            except StopIteration as si:
                return str(si)
            except Exception as e:
                if ptt_event and ptt_event.is_set():
                    ptt_event.clear()
                    return "PTT"
                print(f"[AUDIO_AGENT] Wake Word Stream error: {e}. Reopening stream in 0.5s...", flush=True)
                time.sleep(0.5)

    def _listen_loop(self, stream_args, input_chunk_size, target_chunk_size, use_resampling, ptt_event):
        dev_info = "default" if stream_args['device'] is None else stream_args['device']
        try:
            actual_dev = sd.query_devices(stream_args['device'], 'input') if stream_args['device'] is not None else sd.query_devices(kind='input')
            dev_name = f"{actual_dev['name']} (index {actual_dev['index']})"
        except Exception:
            dev_name = str(dev_info)

        with sd.InputStream(**stream_args) as stream:
            print(
                f"[AUDIO_AGENT] Wake Word Listening (rate={stream_args['samplerate']}, block={stream_args['blocksize']})",
                flush=True,
            )

            while True:
                if ptt_event and ptt_event.is_set():
                    ptt_event.clear()
                    raise StopIteration("PTT")

                read_size = input_chunk_size
                if stream_args.get("blocksize") == 0:
                    read_size = 1024

                try:
                    data, overflow = stream.read(read_size)
                    if overflow:
                        print("!", end="", flush=True)
                except Exception as e:
                    raise RuntimeError(f"Audio read failed: {e}")

                audio_data = np.frombuffer(data, dtype=np.int16)
                if audio_data.ndim > 1:
                    audio_data = audio_data.flatten()

                if use_resampling:
                    step = len(audio_data) / target_chunk_size
                    indices = np.arange(0, len(audio_data), step)[:target_chunk_size].astype(int)
                    audio_data = audio_data[indices]

                self.oww_model.predict(audio_data)
                for mdl in self.oww_model.prediction_buffer.keys():
                    score = list(self.oww_model.prediction_buffer[mdl])[-1]
                    if score > self.wake_word_threshold:
                        print(f"\n[AUDIO_AGENT WAKE] Triggered on '{mdl}' with score: {score:.2f}", flush=True)
                        self.oww_model.reset()
                        return "WAKE"

    # =========================================================================
    # RESOURCE MANAGEMENT & CLEANUP
    # =========================================================================

    def cleanup(self):
        """Release audio devices, subprocesses, and streams cleanly."""
        print("[AUDIO_AGENT] Cleaning up audio resources...", flush=True)
        self.stop_tts_worker()
        if self.current_audio_process:
            try:
                self.current_audio_process.terminate()
                self.current_audio_process.wait(timeout=1.0)
            except Exception:
                pass
            self.current_audio_process = None

        try:
            sd.stop()
        except Exception:
            pass
