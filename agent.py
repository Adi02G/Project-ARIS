# =========================================================================
#  Project ARIS 🤖
#  Artificial Responsive Intelligence System
#  An Offline-First Multimodal AI Agent for Edge & Local Hardware
#
#  Licensed under the MIT License
# =========================================================================

import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk
import threading
import time
import json
import os
import subprocess
import random
import re
import sys
import select
import shutil
import traceback
import atexit
import datetime
import warnings
import sounddevice as sd

# --- CORE ARCHITECTURE ---
from core.state_manager import BotStates, SoundManager, StateManager 
from core.llm_manager import LLMManager 
from core.intent_router import IntentRouter
from core.orchestrator import Orchestrator 
from agents.audio_agent import AudioAgent
from tools.camera import SystemCamera
from core.vision_models import OllamaVisionModel
from core.ocr import TesseractOCR
from agents.vision_agent import VisionAgent

# =========================================================================
# 1. CONFIGURATION & CONSTANTS
# =========================================================================

CONFIG_FILE = "config.json"
DESKTOP_CLIENT_ID = "desktop_local"
DESKTOP_CLIENT_TYPE = "desktop"
DESKTOP_SESSION_ID = "desktop_main"

ARIS_IMAGE_FILE = "current_image.jpg"
WAKE_WORD_MODEL = "./wakeword.onnx"
WAKE_WORD_THRESHOLD = 0.5

# HARDWARE SETTINGS
INPUT_DEVICE_NAME = None

DEFAULT_CONFIG = {
    "assistant_name": "ARIS",
    "full_name": "Artificial Responsive Intelligence System",
    "text_model": "gemma3:1b",
    "vision_model": "moondream",
    "voice_model": "piper/en_GB-semaine-medium.onnx",
    "chat_memory": True,
    "camera_rotation": 0,
    "system_prompt": "You are ARIS (Artificial Responsive Intelligence System), an offline-first multimodal AI assistant. Personality: Helpful, intelligent, concise, responsive. Style: Clear and direct. Short sentences. Friendly and proactive. If no tool is needed, reply normally. If a physical action is required, reply ONLY with the JSON tool format.",
    "system_prompt_extras": "",
    "input_device": None,
    "input_sample_rate": None
}

# LLM SETTINGS
OLLAMA_OPTIONS = {
    'keep_alive': -1,     
    'num_thread': 4,
    'temperature': 0.7,     
    'top_k': 40,
    'top_p': 0.9
}

def load_config():
    config = DEFAULT_CONFIG.copy()
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                user_config = json.load(f)
                config.update(user_config)
        except Exception as e:
            print(f"Config Error: {e}. Using defaults.")
    return config

CURRENT_CONFIG = load_config()
TEXT_MODEL = CURRENT_CONFIG["text_model"]
VISION_MODEL = CURRENT_CONFIG["vision_model"]

INPUT_DEVICE_NAME = AudioAgent.resolve_input_device(CURRENT_CONFIG.get("input_device"))
if INPUT_DEVICE_NAME is not None:
    try:
        device_info = sd.query_devices(INPUT_DEVICE_NAME)
        print(f"[AUDIO] Using input device: {device_info.get('name', INPUT_DEVICE_NAME)}", flush=True)
    except Exception:
        print(f"[AUDIO] Using input device index: {INPUT_DEVICE_NAME}", flush=True)

# --- SYSTEM PROMPT ---
BASE_SYSTEM_PROMPT = """You are ARIS (Artificial Responsive Intelligence System), an intelligent, offline-first multimodal AI assistant.
Personality: Helpful, intelligent, concise, responsive.
Style: Clear and direct. Short sentences. Friendly and proactive.

INSTRUCTIONS:
- If the user asks for a physical action (time, search, photo), output JSON.
- If the user just wants to chat, reply with NORMAL TEXT.

### EXAMPLES ###

User: What time is it?
You: {"action": "get_time", "value": "now"}

User: Hello!
You: Hi! I am ARIS, ready to assist you.

User: Search for news about robotics.
You: {"action": "search_web", "value": "robotics news"}

User: What do you see right now?
You: {"action": "capture_image", "value": "environment"}

### END EXAMPLES ###
"""

SYSTEM_PROMPT = CURRENT_CONFIG.get("system_prompt", BASE_SYSTEM_PROMPT) + ("\n\n" + CURRENT_CONFIG.get("system_prompt_extras", "") if CURRENT_CONFIG.get("system_prompt_extras") else "")



# =========================================================================
# 2. GUI CLASS
# =========================================================================

class BotGUI:
    BG_WIDTH, BG_HEIGHT = 800, 480 
    OVERLAY_WIDTH, OVERLAY_HEIGHT = 400, 300 

    def __init__(self, master):
        self.master = master
        master.title("ARIS — Artificial Responsive Intelligence System")
        master.attributes('-fullscreen', True) 
        master.bind('<Escape>', self.exit_fullscreen)
        master.bind('<F11>', self.toggle_fullscreen)
        
        # Inputs
        master.bind('<Return>', self.handle_ptt_toggle)
        master.bind('<space>', self.handle_speaking_interrupt)
        atexit.register(self.safe_exit)
        
        # Core State & Sound Managers
        self.sound_manager = SoundManager()
        self.state_manager = StateManager(self.sound_manager)
        self.state_manager.register_listener(self._on_state_change)
        
        # LLM Manager
        self.llm_manager = LLMManager(
            text_model=TEXT_MODEL,
            vision_model=VISION_MODEL,
            options=OLLAMA_OPTIONS
        )

        # Intent Router
        self.intent_router = IntentRouter(llm_manager=self.llm_manager)

        # Vision Subsystem (Phase 7 Production Integration)
        self.camera = SystemCamera(
            rotation=CURRENT_CONFIG.get("camera_rotation", 0),
            default_path=ARIS_IMAGE_FILE,
        )
        self.vision_model_backend = OllamaVisionModel(
            model_name=VISION_MODEL,
            options=OLLAMA_OPTIONS,
        )
        self.ocr_engine = TesseractOCR()
        self.vision_agent = VisionAgent(
            camera=self.camera,
            vision_model=self.vision_model_backend,
            ocr=self.ocr_engine,
        )

        # Media Subsystem (Phase 8 Production Integration)
        self.media_search = None
        self.media_resolver = None
        self.media_player = None
        self.media_agent = None

        try:
            media_enabled = CURRENT_CONFIG.get("media_enabled", False)
            if media_enabled:
                media_source = CURRENT_CONFIG.get("media_source", "mock")
                if media_source in ("online", "youtube"):
                    from tools.media_search import YouTubeMediaSearch
                    from tools.media_resolver import YouTubeMediaResolver
                    self.media_search = YouTubeMediaSearch()
                    self.media_resolver = YouTubeMediaResolver()
                else:
                    from tools.media_search import MockMediaSearch
                    self.media_search = MockMediaSearch()
                    self.media_resolver = None

                from tools.media_player import SystemMediaPlayer
                from agents.media_agent import MediaAgent

                self.media_player = SystemMediaPlayer()
                self.media_agent = MediaAgent(
                    media_search=self.media_search,
                    media_player=self.media_player,
                    media_resolver=self.media_resolver,
                )
        except Exception as e:
            print(f"[MEDIA] MediaAgent initialization skipped/failed: {e}", flush=True)
            self.media_search = None
            self.media_resolver = None
            self.media_player = None
            self.media_agent = None


        # Orchestrator
        self.orchestrator = Orchestrator(
            state_manager=self.state_manager,
            llm_manager=self.llm_manager,
            system_prompt=SYSTEM_PROMPT,
            intent_router=self.intent_router,
            vision_agent=self.vision_agent,
            media_agent=self.media_agent,
            chat_memory=CURRENT_CONFIG.get("chat_memory", True),
            tts_enqueue_callback=self._enqueue_tts,
            stream_text_callback=self.append_to_text,
            camera_callback=self.capture_image,
        )
        
        self.current_state = BotStates.WARMUP
        self.current_volume = 0 
        self.animations = {}
        self.current_frame_index = 0
        self.current_overlay_image = None
        


        self.thinking_sound_active = self.sound_manager.thinking_sound_active
        
        self.last_ptt_time = 0 
        self.ptt_event = threading.Event()       
        self.recording_active = threading.Event() 
        self.interrupted = threading.Event() 
        self.exiting = False
        
        # Audio Agent
        self.audio_agent = AudioAgent(
            voice_model=CURRENT_CONFIG.get("voice_model", "piper/en_GB-semaine-medium.onnx"),
            wake_word_model=WAKE_WORD_MODEL,
            wake_word_threshold=WAKE_WORD_THRESHOLD,
            input_device=INPUT_DEVICE_NAME,
            input_sample_rate=CURRENT_CONFIG.get("input_sample_rate"),
            sound_manager=self.sound_manager,
        )
        self.audio_agent.load_wake_word()
        self.oww_model = self.audio_agent.oww_model

        # GUI Setup
        self.background_label = tk.Label(master)
        self.background_label.place(x=0, y=0, width=self.BG_WIDTH, height=self.BG_HEIGHT)
        self.background_label.bind('<Button-1>', self.toggle_hud_visibility) 
        
        self.overlay_label = tk.Label(master, bg='black')
        self.overlay_label.bind('<Button-1>', self.toggle_hud_visibility)
        
        self.response_text = tk.Text(master, height=6, width=60, wrap=tk.WORD, 
                                     state=tk.DISABLED, bg="#ffffff", fg="#000000", font=('Arial', 12)) 
        
        self.status_var = tk.StringVar(value="Initializing...")
        self.status_label = ttk.Label(master, textvariable=self.status_var, background="#2e2e2e", foreground="white")
        
        self.exit_button = ttk.Button(master, text="Exit & Save", command=self.safe_exit)

        self.load_animations()
        self.update_animation() 
        
        self.master.after(200, lambda: threading.Thread(target=self.safe_main_execution, daemon=True).start())

    # --- HELPERS ---

    def _enqueue_tts(self, text):
        print(f"[ARIS_DIAG 10] Text sent to Piper TTS: '{text}'", flush=True)
        self.audio_agent.enqueue_tts(text)

    def safe_exit(self):
        if self.exiting:
            return
        self.exiting = True
        print("\n--- ARIS SHUTDOWN SEQUENCE ---", flush=True)
        self.audio_agent.cleanup()

        self.recording_active.clear()
        self.thinking_sound_active.clear()
        

        
        if hasattr(self, "orchestrator") and self.orchestrator:
            try:
                self.orchestrator.close()
            except Exception:
                pass

        try:
            self.llm_manager.unload()
        except Exception: pass


        try:
            self.master.quit()
        except Exception:
            pass
        
    def toggle_fullscreen(self, event=None):
        current = self.master.attributes('-fullscreen')
        self.master.attributes('-fullscreen', not current)

    def exit_fullscreen(self, event=None):
        self.master.attributes('-fullscreen', False)
        self.safe_exit()

    def toggle_hud_visibility(self, event=None):
        try:
            if self.response_text.winfo_ismapped():
                self.response_text.place_forget()
                self.status_label.place_forget()
                self.exit_button.place_forget()
            else:
                self.response_text.place(relx=0.5, rely=0.82, anchor=tk.S)
                self.status_label.place(relx=0.5, rely=1.0, anchor=tk.S, relwidth=1)
                self.exit_button.place(x=10, y=10)
        except tk.TclError: pass

    def handle_ptt_toggle(self, event=None):
        current_time = time.time()
        if current_time - self.last_ptt_time < 0.3: 
            return 
        self.last_ptt_time = current_time

        if self.recording_active.is_set():
            print("[PTT] Toggle OFF", flush=True)
            self.recording_active.clear() 
        else:
            if self.current_state in (BotStates.SPEAKING, BotStates.THINKING) or self.audio_agent.is_tts_busy():
                print("[PTT] Interrupting active speech for PTT recording...", flush=True)
                self.thinking_sound_active.clear()
                self.audio_agent.interrupt_tts()
                self.interrupted.clear()
                self.set_state(BotStates.IDLE, "Interrupted.")

            if self.current_state == BotStates.IDLE or "Wait" in self.status_var.get():
                print("[PTT] Toggle ON", flush=True)
                self.recording_active.set() 
                self.ptt_event.set()

    def handle_speaking_interrupt(self, event=None):
        if self.current_state in (BotStates.SPEAKING, BotStates.THINKING):
            self.interrupted.set()
            self.thinking_sound_active.clear()
            self.audio_agent.interrupt_tts()
            self.set_state(BotStates.IDLE, "Interrupted.")

    def load_animations(self):
        base_path = "faces"
        states = ["idle", "listening", "thinking", "speaking", "error", "capturing", "warmup"] 
        for state in states:
            folder = os.path.join(base_path, state)
            self.animations[state] = []
            if os.path.exists(folder):
                files = sorted([f for f in os.listdir(folder) if f.lower().endswith('.png')])
                for f in files:
                    img = Image.open(os.path.join(folder, f)).resize((self.BG_WIDTH, self.BG_HEIGHT))
                    self.animations[state].append(ImageTk.PhotoImage(img))
            if not self.animations[state]:
                if state in self.animations.get("idle", []):
                     self.animations[state] = self.animations["idle"]
                else:
                    # Blue screen fallback
                    blank = Image.new('RGB', (self.BG_WIDTH, self.BG_HEIGHT), color='#0000FF')
                    self.animations[state].append(ImageTk.PhotoImage(blank))

    def update_animation(self):
        frames = self.animations.get(self.current_state, []) or self.animations.get(BotStates.IDLE, [])
        if not frames:
            self.master.after(500, self.update_animation)
            return

        if self.current_state == BotStates.SPEAKING:
            if len(frames) > 1:
                self.current_frame_index = random.randint(1, len(frames) - 1)
            else:
                self.current_frame_index = 0 
        else:
            self.current_frame_index = (self.current_frame_index + 1) % len(frames)

        self.background_label.config(image=frames[self.current_frame_index])
        
        speed = 50 if self.current_state == BotStates.SPEAKING else 500
        self.master.after(speed, self.update_animation)

    def _on_state_change(self, state, msg="", cam_path=None):
        def _update():
            if msg: print(f"[STATE] {state.upper()}: {msg}", flush=True)
            if self.current_state != state:
                self.current_state = state
                self.current_frame_index = 0
            if msg: self.status_var.set(msg)
            if cam_path and os.path.exists(cam_path) and state in [BotStates.THINKING, BotStates.SPEAKING]:
                try:
                    img = Image.open(cam_path).resize((self.OVERLAY_WIDTH, self.OVERLAY_HEIGHT))
                    self.current_overlay_image = ImageTk.PhotoImage(img)
                    self.overlay_label.config(image=self.current_overlay_image)
                    self.overlay_label.place(x=200, y=90)
                except: pass
            else:
                self.overlay_label.place_forget()
        try:
            self.master.after(0, _update)
        except (RuntimeError, tk.TclError):
            pass

    def set_state(self, state, msg="", cam_path=None):
        self.state_manager.set_state(state, msg, cam_path)

    def append_to_text(self, text, newline=True):
        def _update():
            self.response_text.config(state=tk.NORMAL)
            if newline: 
                self.response_text.insert(tk.END, text + "\n")
            else: 
                self.response_text.insert(tk.END, text)
            
            self.response_text.see(tk.END)
            self.response_text.config(state=tk.DISABLED)
            
        try:
            self.master.after(0, _update)
        except (RuntimeError, tk.TclError):
            pass

    def _stream_to_text(self, chunk):
        def update_text_stream():
            self.response_text.config(state=tk.NORMAL)
            self.response_text.insert(tk.END, chunk)
            self.response_text.see(tk.END) 
            self.response_text.config(state=tk.DISABLED)
        try:
            self.master.after(0, update_text_stream)
        except (RuntimeError, tk.TclError):
            pass



    # =========================================================================
    # 4. CORE LOGIC
    # =========================================================================

    def safe_main_execution(self):
        try:
            self.warm_up_logic()
            self.audio_agent.start_tts_worker(interrupt_check=self.interrupted.is_set)
            
            while True:
                trigger_source = self.detect_wake_word_or_ptt()
                if self.interrupted.is_set():
                    self.interrupted.clear()
                    self.set_state(BotStates.IDLE, "Resetting...")
                    continue

                self.set_state(BotStates.LISTENING, "I'm listening!")
                
                t_rec_start = time.time()
                print(f"[ARIS_DIAG 2] Time recording starts at {datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]}", flush=True)
                audio_file = None
                if trigger_source == "PTT":
                    audio_file = self.record_voice_ptt()
                else:
                    audio_file = self.record_voice_adaptive()
                t_rec_stop = time.time()
                rec_elapsed = t_rec_stop - t_rec_start
                print(f"[ARIS_DIAG 3] Time recording stops at {datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]} (elapsed: {rec_elapsed:.2f}s)", flush=True)
                
                if not audio_file: 
                    was_interrupted = self.interrupted.is_set()
                    if was_interrupted:
                        self.interrupted.clear()
                        self.set_state(BotStates.IDLE, "Recording interrupted.")
                    else:
                        self.set_state(BotStates.IDLE, "Heard nothing.")
                    continue
                
                import wave
                with wave.open(audio_file, "rb") as wf:
                    nframes = wf.getnframes()
                    frate = wf.getframerate()
                    wav_dur = nframes / frate
                print(f"[ARIS_DIAG 4] Recorded WAV duration: {wav_dur:.2f}s ({nframes} frames at {frate} Hz)", flush=True)

                user_text = self.transcribe_audio(audio_file)
                print(f"[ARIS_DIAG 5] Raw Faster-Whisper transcription: '{user_text}'", flush=True)
                if not user_text:
                    self.set_state(BotStates.IDLE, "Transcription empty.")
                    continue
                
                print(f"[ARIS_DIAG 6] Text passed into the orchestrator: '{user_text}'", flush=True)
                self.append_to_text(f"YOU: {user_text}")
                self.interrupted.clear()
                self.chat_and_respond(user_text, img_path=None)
                    
        except Exception as e:
            traceback.print_exc()
            self.set_state(BotStates.ERROR, f"Fatal Error: {str(e)[:40]}")

    def warm_up_logic(self):
        self.set_state(BotStates.WARMUP, "ARIS warming up...")
        self.llm_manager.warm_up()
        self.sound_manager.play_greeting()
        print("Models loaded.", flush=True)

    def detect_wake_word_or_ptt(self):
        self.set_state(BotStates.IDLE, "Waiting...")
        self.ptt_event.clear()
        print(f"[ARIS_DIAG 13] Wake-word listener active and waiting at {datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]}", flush=True)
        trigger = self.audio_agent.wait_for_wake_word(ptt_event=self.ptt_event)
        print(f"[ARIS_DIAG 1] Wake-word detected at {datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]} (trigger: {trigger})", flush=True)
        return trigger

    def record_voice_adaptive(self, filename="input.wav", interrupt_check=None):
        check = interrupt_check or self.interrupted.is_set
        return self.audio_agent.record_voice_adaptive(filename=filename, interrupt_check=check)

    def record_voice_ptt(self, filename="input.wav"):
        return self.audio_agent.record_voice_ptt(self.recording_active, filename=filename)

    def save_audio_buffer(self, buffer, filename, samplerate=16000):
        return self.audio_agent.save_audio_buffer(buffer, filename, samplerate=samplerate)

    def transcribe_audio(self, filename):
        return self.audio_agent.transcribe(filename)

    def capture_image(self):
        self.set_state(BotStates.CAPTURING, "ARIS watching...")
        try:
            if shutil.which("rpicam-still"):
                subprocess.run(["rpicam-still", "-t", "500", "-n", "--width", "640", "--height", "480", "-o", ARIS_IMAGE_FILE], check=True)
            else:
                import cv2
                cap = cv2.VideoCapture(0)
                ret, frame = cap.read()
                cap.release()
                if ret and frame is not None:
                    cv2.imwrite(ARIS_IMAGE_FILE, frame)
                else:
                    print("Camera Error: Webcam capture failed", flush=True)
                    return None
            rotation = CURRENT_CONFIG.get("camera_rotation", 0)
            if rotation != 0:
                img = Image.open(ARIS_IMAGE_FILE)
                img = img.rotate(rotation, expand=True) 
                img.save(ARIS_IMAGE_FILE)
            return ARIS_IMAGE_FILE
        except Exception as e:
            print(f"Camera Error: {e}")
            return None

    # =========================================================================
    # 5. CHAT & RESPOND
    # =========================================================================

    def chat_and_respond(self, text, img_path=None):
        self.orchestrator.handle_request(
            text,
            img_path=img_path,
            is_interrupted_func=self.interrupted.is_set,
            session_id=DESKTOP_SESSION_ID,
            client_id=DESKTOP_CLIENT_ID,
            client_type=DESKTOP_CLIENT_TYPE,
        )
        print(f"[ARIS_DIAG 11] Waiting for Piper TTS playback to finish...", flush=True)
        self.wait_for_tts()
        print(f"[ARIS_DIAG 11] TTS playback complete at {datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]}", flush=True)
        self.set_state(BotStates.IDLE, "ARIS ready")
        print(f"[ARIS_DIAG 12] Transition back to IDLE at {datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]}", flush=True)

    def wait_for_tts(self):
        self.audio_agent.wait_for_tts(interrupt_check=self.interrupted.is_set)

    def speak(self, text):
        return self.audio_agent.speak(text, interrupt_check=self.interrupted.is_set)

    def _run_thinking_sound_loop(self):
        self.sound_manager.start_thinking_sound_loop()

    def get_random_sound(self, directory):
        return self.sound_manager.get_random_sound(directory)

    def play_sound(self, file_path):
        self.sound_manager.play_sound(file_path)

if __name__ == "__main__":
    print("==================================================", flush=True)
    print("  ARIS — Artificial Responsive Intelligence System", flush=True)
    print("  Offline-First Multimodal AI Agent", flush=True)
    print("==================================================", flush=True)
    root = tk.Tk()
    app = BotGUI(root)
    root.mainloop()
