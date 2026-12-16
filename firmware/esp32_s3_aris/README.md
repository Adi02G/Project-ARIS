# ARIS ESP32-S3 Firmware (`firmware/esp32_s3_aris/`)

Firmware for **ESP32-S3 N16R8** integrating the **SH1106 128x64 OLED**, **INMP441 I2S Microphone**, and **MAX98357A I2S Amplifier** with the ARIS FastAPI + WebSocket backend (`backend/server.py`).

## Verified Pin Mapping

| Peripheral | Signal | ESP32-S3 GPIO | Notes |
| :--- | :--- | :---: | :--- |
| **SH1106 OLED (128x64 I2C)** | `SDA` | `GPIO 8` | I2C data (`U8g2` SH1106) |
| **SH1106 OLED (128x64 I2C)** | `SCL` | `GPIO 9` | I2C clock |
| **MAX98357A Speaker (`I2S_NUM_1`)** | `DIN` | `GPIO 7` | I2S audio data out |
| **MAX98357A Speaker (`I2S_NUM_1`)** | `BCLK` | `GPIO 15` | I2S bit clock |
| **MAX98357A Speaker (`I2S_NUM_1`)** | `LRC` | `GPIO 16` | I2S word/LR clock |
| **INMP441 Microphone (`I2S_NUM_0`)** | `WS` | `GPIO 4` | I2S word select (`16000 Hz`) |
| **INMP441 Microphone (`I2S_NUM_0`)** | `SCK` | `GPIO 5` | I2S serial clock |
| **INMP441 Microphone (`I2S_NUM_0`)** | `SD` | `GPIO 6` | I2S serial data in |
| **Push-to-Talk Button** | `BOOT` | `GPIO 0` | Active-LOW built-in button (`INPUT_PULLUP`) |

> Mic (`I2S_NUM_0`) and Speaker (`I2S_NUM_1`) run strictly half-duplex (`AudioMode` guard) and call `.end()` between turns so peripherals never conflict.

## Arduino IDE Setup, Compile & Upload

1. **Install Board Support:**
   - Open Arduino IDE -> **Boards Manager** -> install **`esp32` by Espressif Systems** (v3.x, providing `ESP_I2S.h`).
2. **Install Required Libraries (Library Manager):**
   - **`U8g2`** (by oliver)
   - **`WebSockets`** (by Markus Sattler / Links2004)
   - **`ArduinoJson`** (by Benoit Blanchon, v6 or v7)
3. **Select Board Settings (`Tools` menu):**
   - **Board:** `ESP32S3 Dev Module`
   - **Flash Size:** `16MB (128Mb)`
   - **PSRAM:** `OPI PSRAM`
   - **USB CDC On Boot:** `Enabled` (when connected via native USB port)
4. **Configure `secrets.h`:**
   - Copy `secrets.example.h` to `secrets.h` in `firmware/esp32_s3_aris/`.
   - Set `WIFI_SSID`, `WIFI_PASSWORD`, `ARIS_SERVER_HOST` (your Windows PC's local IPv4 address from `ipconfig`), `ARIS_SERVER_PORT` (`8000`), `ARIS_DEVICE_ID` (`esp32-s3-1`), and `ARIS_DEVICE_TOKEN` (matching `ARIS_DEVICE_KEYS` on the backend; `secrets.h` is excluded from Git and credentials are sent only via HTTP/WebSocket headers, never URL query strings).
5. **Compile & Upload:**
   - Open `firmware/esp32_s3_aris/esp32_s3_aris.ino` in Arduino IDE.
   - Select the ESP32-S3 COM port and click **Upload**.
6. **Serial Monitor Commands (`115200` baud):**
   - Hold **`BOOT` (`GPIO 0`)** or send `r` — Record up to 6s at `16000 Hz` -> upload to `/api/audio/turn` -> play ARIS Piper response on MAX98357A.
   - `e` — Cycle through all 10 OLED expressions (`neutral`, `listening`, `thinking`, `happy`, `sad`, `confused`, `surprised`, `speaking`, `error`, `sleeping`).
   - `t` — Send a test WebSocket text chat message.
   - `h` — Send an immediate WebSocket heartbeat.
