# Project ARIS 🤖
**Artificial Responsive Intelligence System — Offline-First Multimodal AI Agent**

![Python](https://img.shields.io/badge/Python-3.9%2B-blue) ![Platform](https://img.shields.io/badge/Platform-Raspberry%20Pi%205%20%2F%20PC-red) ![License](https://img.shields.io/badge/License-MIT-green)

**ARIS** (**A**rtificial **R**esponsive **I**ntelligence **S**ystem) is an offline-first, multimodal AI agent designed for edge and local hardware (such as the Raspberry Pi 5). Guided by the philosophy **"Local by Default, Internet When Necessary,"** ARIS processes core conversation, voice recognition, vision, and actions locally on-device, and selectively queries the internet only when live external data is required.

## ✨ Features

* **Local by Default Intelligence**: Powered by **Ollama** (`gemma3:1b`) and **Faster-Whisper** / **Whisper.cpp** (Speech-to-Text). Zero cloud latency or subscription fees for local queries.
* **Open Source Wake Word**: Continuous hands-free activation using **OpenWakeWord** (`wakeword.onnx`).
* **Multimodal Edge Vision**: Can "see" and describe the environment using a connected camera and the **Moondream** vision model.
* **Fast Neural Text-to-Speech**: Employs **Piper TTS** for ultra-responsive, high-quality voice synthesis.
* **Hardware-Aware Audio**: Intelligently handles sample rate detection and in-memory processing.
* **Selective Internet Bridge**: Connects via DuckDuckGo for live news and web searches only when required.
* **Reactive Face Display**: Dynamic GUI states (Idle, Listening, Thinking, Speaking, Capturing, Warmup).

## 🛠️ Hardware Requirements

* **Raspberry Pi 5** (Target edge hardware) or PC/Laptop (Development)
* USB Microphone & Speaker / Earphones
* Display / LCD Screen
* Camera Module (Raspberry Pi Camera or USB Webcam)

---

## 📂 Project Structure

```text
Project_ARIS/
├── agent.py                   # Main lifecycle entry point
├── config.json                # User settings & ARIS system prompts
├── TRACKER.md                 # Development roadmap & test matrix
├── requirements.txt           # Python dependencies
├── wakeword.onnx              # OpenWakeWord model
├── setup.sh                   # Environment setup script
├── start_agent.sh             # Agent startup script
├── aris.desktop               # Desktop application launcher
├── piper/                     # Piper TTS engine & voice models
├── sounds/                    # Sound effects folder
│   ├── greeting_sounds/       # Startup audio
│   ├── thinking_sounds/       # Processing audio
│   ├── ack_sounds/            # Wake acknowledgement
│   └── error_sounds/          # Error audio
└── faces/                     # Reactive face state frames
    ├── idle/
    ├── listening/
    ├── thinking/
    ├── speaking/
    ├── capturing/
    └── warmup/
```

---

## 🚀 Installation

### 1. Prerequisites
Ensure your Raspberry Pi OS is up to date.
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install git -y
```

### 2. Install Ollama
This agent relies on [Ollama](https://ollama.com) to run the brain.
```bash
curl -fsSL https://ollama.com/install.sh| sh
```
*Pull the required models:*
```bash
ollama pull gemma:2b
ollama pull moondream
```

### 3. Clone & Setup
```bash
git clone https://github.com/brenpoly/be-more-agent.git
cd be-more-agent
chmod +x setup.sh
./setup.sh
```
*The setup script will install system libraries, create necessary folders, download Piper TTS, and set up the Python virtual environment.*

### 4. Configure the Wake Word
The setup script downloads a default wake word ("Hey Jarvis"). To use your own:
1. Train a model at [OpenWakeWord](https://github.com/dscripka/openWakeWord).
2. Place the `.onnx` file in the root folder.
3. Rename it to `wakeword.onnx`.

### 5. Run the Agent
```bash
source venv/bin/activate
python agent.py
```

---

## 📂 Configuration (`config.json`)

You can modify the hardware behavior, personality, and search API keys in `config.json`. The `agent.py` script creates this on the first run if it doesn't exist, but you can create it manually:

```json
{
    "assistant_name": "ARIS",
    "full_name": "Artificial Responsive Intelligence System",
    "text_model": "gemma3:1b",
    "vision_model": "moondream",
    "voice_model": "piper/en_GB-semaine-medium.onnx",
    "chat_memory": true,
    "camera_rotation": 0,
    "system_prompt_extras": "",
    "tavily_api_key": "YOUR_TAVILY_API_KEY",
    "brave_api_key": ""
}
```

---

## 🌐 Real-Time Web Search (Powered by Tavily)

ARIS uses **Tavily AI Search** as its primary real-time search engine, tailored specifically for AI agents and Raspberry Pi deployment:
* **Raspberry Pi Optimized**: Offloads scraping and extraction to Tavily's cloud API, saving CPU and RAM on the Pi.
* **Agent-Ready**: Delivers direct answers and concise factual summaries, helping small models (`gemma3:1b`) speak accurate, up-to-date facts without hallucinating.
* **Automatic Fallback**: If no API key is provided, ARIS automatically falls back to an embedded keyless search engine (`ddgs`), ensuring search never fails.

To configure Tavily:
1. Get a free API key at [tavily.com](https://tavily.com) (1,000 free searches/month).
2. Set `"tavily_api_key": "tvly-..."` in `config.json` or set `export TAVILY_API_KEY="tvly-..."` in your environment.

---

## 🎨 Customizing Your Character

This software is a generic framework. You can give it a new personality by replacing the assets:

1.  **Faces:** The script looks for PNG sequences in `faces/[state]/`. It will loop through all images found in the folder.
2.  **Sounds:** Put multiple `.wav` files in the `sounds/[category]/` folders. The robot will pick one at random each time (e.g., different "thinking" hums or "error" buzzes).

---
## 🗣️ The Custom BMO Voice

This project features a custom, locally fine-tuned text-to-speech model to make the agent sound authentic! 

When you run the `setup.sh` script, it will automatically download the compiled `.onnx` model and its `.json` configuration file from the [Releases page](https://github.com/brenpoly/be-more-agent/releases) and place them into a local `voices/` directory.

**Manual Installation (if you are not using setup.sh):**
1. Download `bmo.onnx` and `bmo.onnx.json` from the [Latest Release](https://github.com/brenpoly/be-more-agent/releases).
2. Create a folder named `voices/` in the root directory of this repository.
3. Place both downloaded files inside the `voices/` folder.
4. Ensure your `config.json` file points to the new model:
   ```json
   "voice_model": "voices/bmo.onnx"
---

## ⚠️ Troubleshooting

* **"No search library found":** If web search fails, ensure you are in the virtual environment and `duckduckgo-search` is installed via pip.
* **Shutdown Errors:** When you exit the script (Ctrl+C), you might see `Expression 'alsa_snd_pcm_mmap_begin' failed`. **This is normal.** It just means the audio stream was cut off mid-sample. It does not affect the functionality.
* **Audio Glitches:** If the voice sounds fast or slow, the script attempts to auto-detect sample rates. Ensure your `config.json` points to a valid `.onnx` voice model in the `piper/` folder.
If your custom BMO voice sounds incredibly deep, slow, or "demonic," don't panic! This is not an issue with the Piper installation or the setup script. It is almost always caused by a **Sample Rate (Hz)** mismatch between the model and the audio player.

Here is how to fix it:

**Fix 1: Match the Sample Rate**
By default, `agent.py` expects "medium" quality models and plays audio at 22050 Hz. If your custom model was trained at a different quality (like 48000 Hz or 16000 Hz), playing it at the default rate will stretch or compress the audio, severely altering the pitch.

1. Open your model's configuration file (e.g., `voices/bmo.onnx.json`).
2. Look for the `"sample_rate"` property and note the number (e.g., `22050`, `16000`, `48000`).
3. Open `agent.py` and find the line: `PIPER_RATE = 22050`.
4. Change that number to match the sample rate in your `.json` file.
5. Save the file and restart the agent.

**Fix 2: Check the Length Scale**
If the sample rates match perfectly, the issue might be the model's internal pacing setting.

1. Open your `voices/bmo.onnx.json` file.
2. Look inside the `"inference"` block for a setting called `"length_scale"`. 
3. Piper uses this to determine the speed of the voice. If this value is set significantly higher than `1.0`, it will stretch the audio and make BMO sound like a zombie. Lower it closer to `1.0` to speed the voice back up to normal.

## 📄 License
This project is dual-licensed:

* **Software / Code:** All source code is licensed under the [MIT License](LICENSE).
* **Hardware / 3D Models:** The `.obj`, `.stl`, and other 3D modeling files associated with the physical case are licensed under the [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License](https://creativecommons.org/licenses/by-nc-sa/4.0/)

## ⚖️ Legal Disclaimer
Disclaimer: Fan Project
This repository and the associated voice model are a non-commercial, open-source fan project. "BMO" and Adventure Time are registered trademarks and copyrights of Cartoon Network and Warner Bros. Discovery. This project is not affiliated with, endorsed by, or sponsored by Cartoon Network or its parent companies.

Voice Model Attribution
The text-to-speech capabilities of this project are powered by Piper. The custom voice model was fine-tuned locally using Piper's base "Amy" model (en_US-amy-medium). The original Piper engine and base models are developed by the Rhasspy project and distributed under the MIT License.
