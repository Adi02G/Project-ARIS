PROJECT ARIS — MASTER PROJECT SPECIFICATION
===========================================

Version: 1.0
Project Name: ARIS
Full Form: Artificial Responsive Intelligence System
Project Type: Offline-First Multimodal AI Agent
Base Repository: be-more-agent
Primary Language: Python
Development Platform: PC/Laptop
Target Edge Hardware: Raspberry Pi 5

PURPOSE OF THIS DOCUMENT
------------------------

This document is the master project specification for ARIS. It combines the project vision, architecture, features, repository modification plan, proposed file structure, development phases, technical decisions, rules, and tracking approach discussed during the planning process.

This file is intended to be given to an IDE/AI development environment as the primary reference for building Project ARIS.

IMPORTANT DEVELOPMENT PRINCIPLE:

ARIS is being built by using the existing "be-more-agent" repository as the working foundation. The repository should NOT be completely rewritten from scratch. Existing working functionality should be preserved, understood, tested, and gradually transformed into the ARIS architecture.

============================================================
1. PROJECT IDENTITY
============================================================

ARIS stands for:

Artificial Responsive Intelligence System

ARIS is an offline-first, multimodal, tool-using AI assistant designed for local and edge hardware.

The primary objective is to build an intelligent assistant that:

- Processes core tasks locally.
- Works even when there is no internet connection.
- Uses voice as a primary interaction method.
- Can understand camera input.
- Can speak responses.
- Can display reactive visual states.
- Can selectively access the internet for live information.
- Can use specialized tools for different types of tasks.
- Can eventually plan and execute multi-step tasks.

ARIS is not intended to be only a chatbot.

The intended system is closer to:

An intelligent edge AI assistant with local inference, voice interaction, vision, memory, tool use, and selective internet connectivity.

============================================================
2. CORE PROJECT VISION
============================================================

The central idea of ARIS is an OFFLINE-FIRST HYBRID AI SYSTEM.

The system should not send every request to the internet.

Instead, ARIS should determine whether a task can be completed locally or whether it requires external/live information.

Example:

User:
"What is recursion?"

ARIS should use the local AI model.

No internet should be required.

User:
"What's the weather today?"

ARIS should recognize that current information is required.

ARIS should route the request through the Internet Bridge.

User:
"What am I holding?"

ARIS should route the request to the Vision Agent.

User:
"Play lofi music."

ARIS should route the request to the Media Agent.

The core philosophy is:

LOCAL BY DEFAULT.
INTERNET WHEN NECESSARY.

============================================================
3. HIGH-LEVEL SYSTEM ARCHITECTURE
============================================================

The intended ARIS processing pipeline is:

USER
  |
  v
WAKE WORD DETECTION
  |
  v
MICROPHONE INPUT
  |
  v
SPEECH-TO-TEXT
  |
  v
ARIS ORCHESTRATOR
  |
  v
INTENT ROUTER
  |
  +------------------------------------------------+
  |                    |             |             |
  v                    v             v             v
LOCAL LLM          INTERNET       VISION        SYSTEM/
OFFLINE            AGENT          AGENT         TOOL AGENT
PATH               |              |             |
  |                 |              |             |
  |                 +--> Web       Camera         Device/
  |                 +--> Media     Vision         OS Tasks
  |                 +--> APIs      Model
  |
  +-----------------------+
                          |
                          v
                    RESPONSE
                          |
                          v
                       PIPER TTS
                          |
                          v
                  SPEAKER / EARPHONES


============================================================
4. BASE REPOSITORY STRATEGY
============================================================

ARIS will be built using the "be-more-agent" repository as the base project.

The existing repository should be treated as a working foundation.

The development strategy is:

STEP 1:
Run the original repository successfully.

STEP 2:
Verify all existing features individually.

STEP 3:
Rename and customize the project as ARIS.

STEP 4:
Add ARIS-specific architecture gradually.

STEP 5:
Modularize components without breaking working functionality.

STEP 6:
Add intelligent routing and specialized agents.

STEP 7:
Deploy and optimize for Raspberry Pi 5.

DO NOT:

- Rewrite the entire repository immediately.
- Replace every library before testing the original implementation.
- Delete working wake-word functionality.
- Delete working audio functionality.
- Replace working STT without a reason.
- Replace the LLM backend before the base system works.
- Add many features before the current feature is stable.

============================================================
5. EXISTING BASE FUNCTIONALITY TO PRESERVE
============================================================

The base repository is expected to provide or support important functionality such as:

- Main agent/orchestrator logic.
- Wake-word activation.
- Microphone interaction.
- Speech-to-Text.
- Local language model integration.
- Text-to-Speech.
- Reactive visual face states.
- Sound effects.
- Web search.
- Camera/vision capability.
- Configuration.
- Startup scripts.
- Conversation or memory functionality.

The first development task is to inspect the actual repository files and verify exactly which features currently work.

Existing working code should be preserved wherever practical.

============================================================
6. PROJECT IDENTITY CHANGES
============================================================

The base project identity must be converted to ARIS.

Replace:

- Base project name.
- Base assistant name.
- Base personality references.
- Base startup messages.
- Base system prompt.
- Base documentation references.
- Base branding where applicable.

With:

ARIS
Artificial Responsive Intelligence System

ARIS should have its own:

- System prompt.
- Assistant identity.
- Voice/personality configuration.
- Visual identity.
- Startup messages.
- Documentation.

============================================================
7. ARIS CORE COMPONENTS
============================================================

The intended ARIS architecture includes the following logical layers.

7.1 MAIN ENTRY POINT
--------------------

agent.py

Purpose:

- Start the ARIS application.
- Initialize major components.
- Start the main event loop.
- Coordinate application startup and shutdown.

The long-term goal is for agent.py to remain relatively small.

It should NOT permanently contain all logic for:

- Audio.
- Vision.
- Internet.
- Memory.
- Media.
- Task planning.

Those responsibilities should gradually move into modules.

============================================================
7.2 ORCHESTRATOR
============================================================

core/orchestrator.py

Purpose:

The orchestrator is the central coordination layer.

Responsibilities:

- Receive processed user requests.
- Ask the Intent Router what should handle the request.
- Send tasks to the correct agent/tool.
- Collect results.
- Manage the final response pipeline.
- Coordinate multi-step tasks.
- Handle failures and fallbacks.

The orchestrator should coordinate specialized components rather than trying to perform every task itself.

============================================================
7.3 INTENT ROUTER
============================================================

core/intent_router.py

Purpose:

Determine which component should handle a request.

Example intents:

GENERAL_LOCAL_QUERY
LIVE_INFORMATION
WEB_SEARCH
MEDIA_REQUEST
VISION_REQUEST
SYSTEM_COMMAND
MEMORY_REQUEST
COMPLEX_MULTI_STEP_TASK

Desired routing:

General question
    -> Local LLM

Current/live information
    -> Internet Agent

Music/media request
    -> Media Agent

Camera question
    -> Vision Agent

System/device request
    -> System Agent

Memory request
    -> Memory Manager

Complex multi-step request
    -> Task Planner

IMPORTANT:

The first prototype may use simple routing logic, but the long-term design should not depend only on keyword matching.

The system should evolve toward intelligent intent classification using deterministic rules and/or a local model.

============================================================
7.4 LOCAL LLM MANAGER
============================================================

core/llm_manager.py

Purpose:

Provide a stable interface for local language model inference.

The implementation should allow flexibility.

Possible backends include:

- Existing repository LLM backend.
- Ollama.
- llama.cpp.
- llama-cpp-python.

DEVELOPMENT DECISION:

Initially, preserve the existing working LLM backend.

Do not replace it immediately.

Later, ARIS can use an abstraction such as:

LLM Manager
    |
    +--> Existing/Ollama Backend
    |
    +--> llama.cpp Backend

This allows optimization without rewriting the entire application.

============================================================
7.5 TASK PLANNER
============================================================

core/task_planner.py

Purpose:

Handle complex multi-step tasks.

Example:

User:
"Find the cheapest Raspberry Pi 5 and compare three options."

Possible plan:

1. Identify product search requirement.
2. Call search tool.
3. Collect relevant results.
4. Extract useful information.
5. Compare results.
6. Return final answer.

The task planner should eventually:

- Detect complex tasks.
- Break tasks into steps.
- Assign steps to specialized agents.
- Collect results.
- Handle failures.
- Generate final output.

This is a future advanced capability.

============================================================
7.6 STATE MANAGER
============================================================

core/state_manager.py

Purpose:

Track ARIS application state.

Possible states:

- idle
- listening
- processing
- thinking
- searching
- vision
- speaking
- offline
- error

The State Manager should coordinate visual face states and, where appropriate, sounds.

============================================================
8. SPECIALIZED AGENTS
============================================================

ARIS should gradually move toward a modular tool/agent architecture.

Suggested directory:

agents/

8.1 AUDIO AGENT
---------------

File:

agents/audio_agent.py

Responsibilities:

- Microphone input.
- Audio device handling.
- Speech capture.
- Speech detection where supported.
- Speech-to-Text integration.
- Text-to-Speech integration.
- Speaker/earphone output.

Audio pipeline:

Microphone
    |
    v
Speech Capture
    |
    v
Speech-to-Text
    |
    v
ARIS Processing
    |
    v
Text-to-Speech
    |
    v
Speaker/Earphones

Preferred design:

Where supported by the selected libraries, process temporary audio in memory instead of constantly writing temporary WAV files to storage.

This is intended to reduce unnecessary disk I/O.

============================================================
8.2 VISION AGENT
============================================================

File:

agents/vision_agent.py

Responsibilities:

- Camera initialization.
- Camera capture.
- Frame handling.
- Vision model integration.
- Scene description.
- Object-related queries.

Example:

User:
"What am I holding?"

ARIS
    |
    v
Intent Router
    |
    v
Vision Agent
    |
    v
Camera
    |
    v
Vision Model
    |
    v
Result returned to Orchestrator

The planned local vision model discussed for ARIS is Moondream or an equivalent model compatible with the final implementation.

============================================================
8.3 INTERNET AGENT
============================================================

File:

agents/internet_agent.py

Purpose:

Provide controlled internet access.

Responsibilities:

- Check connectivity.
- Perform web searches.
- Retrieve relevant external information.
- Process search results.
- Return useful context.
- Handle network errors.
- Provide offline fallback behavior.

This component is part of the ARIS Internet Bridge concept.

The Internet Agent should only be called when the task actually requires external information.

============================================================
8.4 MEDIA AGENT
============================================================

File:

agents/media_agent.py

Responsibilities:

- Detect media requests.
- Search for media.
- Integrate media tools.
- Handle YouTube audio requests.
- Manage playback where supported.
- Support stop/pause/resume functionality as implementation develops.

Example:

User:
"Play lofi music."

Pipeline:

User
  |
  v
Intent Router
  |
  v
Media Agent
  |
  v
Media Search / Tool
  |
  v
Audio Playback

The planned tooling discussed for this feature includes yt-dlp and an appropriate playback backend.

============================================================
8.5 SYSTEM AGENT
============================================================

File:

agents/system_agent.py

Future responsibilities may include:

- System commands.
- Device status.
- Application launching.
- Raspberry Pi controls.
- Hardware information.

This should be developed carefully and incrementally.

============================================================
9. INTERNET BRIDGE
============================================================

The Internet Bridge is one of the main ARIS concepts.

ARIS should not automatically use the internet for every question.

The system should determine whether external/live information is required.

Architecture:

User Query
    |
    v
Intent Router
    |
    +---------------------------+
    |                           |
    v                           v
OFFLINE TASK                 ONLINE TASK
    |                           |
    v                           v
Local AI                   Internet Bridge
                                |
                    +-----------+-----------+
                    |           |           |
                    v           v           v
                 Search       Media        APIs

Advantages:

1. Offline fallback.

If the device has no internet, core local functionality should still work.

2. Privacy.

Local voice and camera processing should remain local whenever possible.

3. Lower unnecessary network usage.

Simple questions should not require internet access.

4. Better architecture.

Online tools become explicit components rather than hidden fallback behavior.

============================================================
10. SPEECH-TO-TEXT
============================================================

The ARIS Phase 1 plan discussed Faster-Whisper.

The base repository may use a different STT implementation.

DEVELOPMENT RULE:

Do not immediately replace a working STT system.

First:

- Inspect the existing implementation.
- Run it.
- Measure its behavior.
- Verify compatibility with the development environment and Raspberry Pi target.

Later, ARIS may support an STT abstraction allowing different engines.

Possible structure:

STT Interface
    |
    +--> Existing STT Backend
    |
    +--> Faster-Whisper Backend

The final choice should prioritize:

- Reliability.
- Latency.
- Raspberry Pi compatibility.
- Resource usage.
- Python integration.

============================================================
11. TEXT-TO-SPEECH
============================================================

The planned ARIS TTS engine is Piper or the TTS system already working in the base repository.

Responsibilities:

- Convert final ARIS response into speech.
- Output through speaker or earphones.
- Work with the configured voice model.

Where practical, streaming/in-memory audio should be preferred over repeatedly creating temporary files.

============================================================
12. WAKE WORD
============================================================

ARIS should support hands-free activation.

The base repository includes wake-word functionality/model support.

Initial strategy:

- Preserve the existing wake-word system.
- Verify it works.
- Rename/configure the user-facing assistant identity as ARIS.
- Only replace the wake-word implementation if necessary.

Wake-word functionality is a core feature and should be tested before major architecture changes.

============================================================
13. VISION
============================================================

ARIS should support camera-based interaction.

Potential flow:

Camera
  |
  v
OpenCV / Camera Layer
  |
  v
Vision Agent
  |
  v
Local Vision Model
  |
  v
Result
  |
  v
ARIS Orchestrator

Example commands:

- "What do you see?"
- "Describe what is in front of you."
- "What am I holding?"

============================================================
14. REACTIVE FACE / VISUAL STATES
============================================================

The existing reactive face system should be retained and customized.

Suggested states:

faces/
    idle/
    listening/
    thinking/
    searching/
    vision/
    speaking/
    error/
    offline/

State examples:

Idle
    -> idle face

Listening to user
    -> listening face

Processing
    -> thinking face

Searching the web
    -> searching face

Using camera
    -> vision face

Speaking
    -> speaking face

No internet where internet task failed
    -> offline face

Error
    -> error face

The State Manager should eventually coordinate these transitions.

============================================================
15. MEMORY SYSTEM
============================================================

Suggested structure:

memory/
    memory_manager.py
    short_term_memory.json
    long_term_memory.json

SHORT-TERM MEMORY:

Used for current conversation context.

LONG-TERM MEMORY:

Used for selected persistent information, preferences, and project-relevant remembered data.

The Memory Manager should eventually handle:

- Storing.
- Retrieving.
- Updating.
- Deleting.
- Deciding what information should persist.

Memory functionality should be controlled and explicit.

============================================================
16. PROPOSED FINAL PROJECT STRUCTURE
============================================================

Project_ARIS/
|
├── agent.py
├── TRACKER.md
|
├── core/
│   ├── orchestrator.py
│   ├── intent_router.py
│   ├── task_planner.py
│   ├── llm_manager.py
│   └── state_manager.py
|
├── agents/
│   ├── audio_agent.py
│   ├── vision_agent.py
│   ├── internet_agent.py
│   ├── media_agent.py
│   └── system_agent.py
|
├── memory/
│   ├── memory_manager.py
│   ├── short_term_memory.json
│   └── long_term_memory.json
|
├── models/
│   ├── llm/
│   ├── vision/
│   └── stt/
|
├── voices/
|
├── faces/
│   ├── idle/
│   ├── listening/
│   ├── thinking/
│   ├── searching/
│   ├── vision/
│   ├── speaking/
│   ├── error/
│   └── offline/
|
├── sounds/
│   ├── greeting_sounds/
│   ├── thinking_sounds/
│   ├── ack_sounds/
│   └── error_sounds/
|
├── tools/
│   ├── web_search.py
│   ├── youtube_tool.py
│   └── system_tools.py
|
├── config/
│   └── config.json
|
├── wakeword.onnx
├── requirements.txt
├── setup.sh
├── start_agent.sh
├── README.md
└── .gitignore

IMPORTANT:

This is the target architecture.

Do not create or migrate every file immediately if the base repository has a different working structure.

Migration should happen gradually and safely.

============================================================
17. MODELS
============================================================

The ARIS design discussed local models.

Suggested organization:

models/
    llm/
    vision/
    stt/

Possible use cases:

models/llm/
    Local language model files.

models/vision/
    Local vision model files.

models/stt/
    Speech recognition model files.

The exact model and runtime implementation should remain flexible until the base system is verified and Raspberry Pi performance is evaluated.

============================================================
18. CONFIGURATION
============================================================

Configuration should be centralized where possible.

Suggested location:

config/config.json

Potential configuration categories:

- Assistant name.
- LLM backend.
- Model selection.
- Microphone device.
- Speaker device.
- Camera device.
- Wake-word configuration.
- Internet settings.
- Voice settings.
- Memory settings.
- Debug settings.

Avoid hardcoding machine-specific values throughout the code.

============================================================
19. DEVELOPMENT PHASES
============================================================

PHASE 1 — BASE REPOSITORY SETUP
--------------------------------

Goal:

Run the original base repository successfully.

Tasks:

- Clone/download the repository.
- Inspect the file structure.
- Install dependencies.
- Configure required models/services.
- Run the original assistant.
- Verify wake word.
- Verify microphone.
- Verify STT.
- Verify local LLM.
- Verify TTS.
- Verify audio output.
- Verify face animation.
- Verify web functionality.
- Verify camera/vision if available.

RULE:

Do not begin major refactoring until the base system has been understood and tested.

------------------------------------------------------------

PHASE 2 — ARIS IDENTITY CONVERSION
----------------------------------

Tasks:

- Rename project identity.
- Change assistant name to ARIS.
- Update system prompt.
- Remove base-project-specific personality references.
- Update startup messages.
- Update configuration.
- Update documentation.
- Begin ARIS visual branding.

------------------------------------------------------------

PHASE 3 — SAFE MODULARIZATION
-----------------------------

Tasks:

- Inspect the existing agent.py.
- Identify logical sections.
- Move one component at a time.
- Test after every change.
- Introduce core/ structure gradually.
- Introduce agents/ structure gradually.
- Preserve functionality.

RULE:

Move one component.
Test it.
Confirm it works.
Then continue.

------------------------------------------------------------

PHASE 4 — INTERNET BRIDGE
-------------------------

Tasks:

- Implement connectivity awareness.
- Implement controlled web access.
- Add Internet Agent.
- Add search processing.
- Add external context handling.
- Add failure handling.
- Add offline fallback.

------------------------------------------------------------

PHASE 5 — INTENT ROUTING
------------------------

Tasks:

- Define supported intents.
- Implement router.
- Route local tasks.
- Route online tasks.
- Route media tasks.
- Route vision tasks.
- Handle unknown requests.
- Improve routing intelligence over time.

------------------------------------------------------------

PHASE 6 — AUDIO AGENT
---------------------

Tasks:

- Separate audio logic.
- Configure microphone.
- Test earphone microphone.
- Improve STT integration if required.
- Configure TTS.
- Test speaker/earphone output.
- Prefer efficient in-memory processing where practical.
- Test complete voice interaction.

------------------------------------------------------------

PHASE 7 — VISION AGENT
----------------------

Tasks:

- Configure camera.
- Separate vision logic.
- Integrate vision model.
- Test image/frame processing.
- Test voice-triggered vision requests.

------------------------------------------------------------

PHASE 8 — MEDIA AGENT
---------------------

Tasks:

- Detect media intent.
- Search media.
- Integrate media tooling.
- Implement playback.
- Implement stop.
- Implement pause.
- Implement resume.
- Add failure handling.

------------------------------------------------------------

PHASE 9 — MEMORY SYSTEM
-----------------------

Tasks:

- Implement Memory Manager.
- Short-term conversation memory.
- Long-term memory.
- Retrieval.
- Update.
- Deletion.
- Persistence testing.

------------------------------------------------------------

PHASE 10 — TASK PLANNING
------------------------

Tasks:

- Detect complex requests.
- Break requests into steps.
- Assign steps to agents/tools.
- Collect results.
- Handle failures.
- Produce final result.

------------------------------------------------------------

PHASE 11 — RASPBERRY PI DEPLOYMENT
----------------------------------

Tasks:

- Prepare Raspberry Pi.
- Install operating system and dependencies.
- Configure microphone.
- Configure speaker.
- Configure camera.
- Configure local models.
- Optimize memory.
- Optimize CPU usage.
- Test startup.
- Test offline mode.
- Test online mode.
- Test end-to-end functionality.

============================================================
20. PROJECT TRACKING
============================================================

A file named TRACKER.md should exist in the repository root.

Purpose:

TRACKER.md is the central project progress record.

It should track:

- Current phase.
- Completed features.
- Features in progress.
- Planned features.
- Current task.
- Next action.
- Known issues.
- Changes made.
- Files modified.
- Testing results.

After every significant development step, update TRACKER.md.

Recommended status symbols:

[ ] Not started
[~] In progress
[x] Completed
[!] Blocked / issue
[-] Skipped / deprecated

============================================================
21. DEVELOPMENT RULES
============================================================

RULE 1:

Do not rewrite working code unnecessarily.

RULE 2:

Test after every significant change.

RULE 3:

Make changes incrementally.

RULE 4:

Keep modules independent where practical.

RULE 5:

Offline functionality should not depend on internet connectivity.

RULE 6:

Internet access should be used only when required.

RULE 7:

Do not add many major features before current functionality is stable.

RULE 8:

Do not move multiple major components simultaneously.

RULE 9:

Every major modification should be recorded in TRACKER.md.

RULE 10:

Before replacing an existing working library or component, verify why the replacement is necessary.

RULE 11:

Keep configuration separate from application logic where practical.

RULE 12:

Do not break the base repository while converting it into ARIS.

============================================================
22. TESTING REQUIREMENTS
============================================================

Before marking a module complete:

[ ] Module starts successfully.
[ ] Module performs its intended task.
[ ] Basic error handling works.
[ ] Integration with ARIS works.
[ ] Existing functionality is not broken.
[ ] Relevant offline behavior is tested.
[ ] Relevant online failure behavior is tested.
[ ] Raspberry Pi compatibility is considered.

============================================================
23. PROJECT COMPLETION CRITERIA
============================================================

ARIS should eventually demonstrate:

[ ] Wake-word activation.
[ ] Microphone input.
[ ] Speech-to-Text.
[ ] Local AI response generation.
[ ] Text-to-Speech.
[ ] Offline operation.
[ ] Internet-aware routing.
[ ] Live web information retrieval.
[ ] Media handling.
[ ] Camera/vision interaction.
[ ] Conversation memory.
[ ] Controlled long-term memory.
[ ] Multi-step task execution.
[ ] Reactive visual states.
[ ] Raspberry Pi deployment.

============================================================
24. CURRENT DEVELOPMENT STARTING POINT
============================================================

CURRENT STATUS:

Project planning and architecture design completed.

CURRENT BASE:

be-more-agent repository.

CURRENT PRIORITY:

Run and verify the original base repository before major ARIS modifications.

IMMEDIATE NEXT STEPS:

1. Obtain the repository locally.
2. Inspect the actual repository structure.
3. Read the main agent entry point and configuration.
4. Install dependencies.
5. Run the project.
6. Record what works and what fails.
7. Update TRACKER.md.
8. Only then begin ARIS-specific modifications.

============================================================
25. FINAL PROJECT VISION
============================================================

ARIS

Artificial Responsive Intelligence System

OFFLINE-FIRST
      +
VOICE INTERACTION
      +
LOCAL AI
      +
VISION
      +
MEMORY
      +
REACTIVE VISUAL STATES
      +
SPECIALIZED TOOLS/AGENTS
      +
INTERNET BRIDGE
      +
TASK PLANNING
      |
      v
INTELLIGENT EDGE AI ASSISTANT


END OF MASTER PROJECT SPECIFICATION
