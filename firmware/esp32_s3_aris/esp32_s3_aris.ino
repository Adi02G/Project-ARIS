/*
 * ARIS ESP32-S3 Client Firmware (Phases 3–5)
 *
 * Target Hardware:
 *   - ESP32-S3 N16R8 (16 MB Flash, 8 MB OPI PSRAM)
 *   - SH1106 128x64 I2C OLED: SDA=GPIO 8, SCL=GPIO 9
 *   - INMP441 I2S Microphone: WS=GPIO 4, SCK=GPIO 5, SD=GPIO 6 (16000 Hz)
 *   - MAX98357A I2S Amplifier: DIN=GPIO 7, BCLK=GPIO 15, LRC=GPIO 16
 *   - Built-in BOOT button (GPIO 0, active LOW) for Push-to-Talk voice capture
 *
 * Required Arduino Libraries:
 *   - U8g2 (by oliver)
 *   - WebSockets (by Markus Sattler / Links2004)
 *   - ArduinoJson (by Benoit Blanchon, v6 or v7)
 *   - Built-in ESP32 core libraries: WiFi, HTTPClient, Wire, ESP_I2S
 */

#include <WiFi.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <ESP_I2S.h>
#include <WebSocketsClient.h>
#include <ArduinoJson.h>
#include "wav_header.h"
#include "oled_faces.h"

#if __has_include("secrets.h")
  #include "secrets.h"
#else
  #error "Missing secrets.h! Copy secrets.example.h to secrets.h and set your Wi-Fi and server settings."
#endif

#ifndef ARIS_SERVER_HOST
  #define ARIS_SERVER_HOST "192.168.1.48"
#endif

#ifndef ARIS_SERVER_PORT
  #define ARIS_SERVER_PORT 8000
#endif

#ifndef ARIS_DEVICE_ID
  #define ARIS_DEVICE_ID "esp32-s3-1"
#endif

#ifndef ARIS_API_KEY
  #define ARIS_API_KEY ""
#endif

#ifndef ARIS_DEVICE_TOKEN
  #define ARIS_DEVICE_TOKEN ARIS_API_KEY
#endif

#ifndef ARIS_USE_TLS
  #define ARIS_USE_TLS 0
#endif

#ifndef ARIS_ROOT_CA_PEM
  #define ARIS_ROOT_CA_PEM ""
#endif

#if ARIS_USE_TLS
  // Verify CA PEM is present at compile-time; also checked fail-closed at runtime before TLS use.
#endif

// ---------------------------------------------------------------------------
// Hardware Pin Mapping (Do NOT alter)
// ---------------------------------------------------------------------------
#define OLED_SDA_PIN       8
#define OLED_SCL_PIN       9

#define SPK_I2S_DIN_PIN    7
#define SPK_I2S_BCLK_PIN   15
#define SPK_I2S_LRC_PIN    16

#define MIC_I2S_WS_PIN     4
#define MIC_I2S_SCK_PIN    5
#define MIC_I2S_SD_PIN     6

#define PTT_BUTTON_PIN     0

// ---------------------------------------------------------------------------
// Constants & Audio Configuration
// ---------------------------------------------------------------------------
static const unsigned long SERIAL_BAUD = 115200;
static const unsigned long WIFI_CONNECT_TIMEOUT_MS = 20000;
static const unsigned long WIFI_RECONNECT_INTERVAL_MS = 10000;
static const unsigned long HEARTBEAT_INTERVAL_MS = 15000;
static const unsigned long OLED_FRAME_INTERVAL_MS = 90;
static const uint16_t HTTP_TIMEOUT_MS = 15000;
static const uint16_t AUDIO_TURN_TIMEOUT_MS = 45000;

static const uint32_t MIC_SAMPLE_RATE_HZ = 16000;
static const uint16_t MIC_BITS_PER_SAMPLE = 16;
static const uint16_t MIC_CHANNELS = 1;
static const size_t MIC_MAX_SECONDS = 6;
static const size_t MIC_MIN_MS = 400;
static const size_t MIC_CHUNK_SAMPLES = 256;

static const char* FIRMWARE_VERSION = "aris-s3-1.0.0";
static const char* MULTIPART_BOUNDARY = "----ARISAudioBoundary9B3F12A";

enum AudioMode {
  AUDIO_IDLE = 0,
  AUDIO_CAPTURING,
  AUDIO_PLAYING
};

// ---------------------------------------------------------------------------
// Global State
// ---------------------------------------------------------------------------
U8G2_SH1106_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE, OLED_SCL_PIN, OLED_SDA_PIN);
WebSocketsClient webSocket;

// Dedicated I2S instances on separate ports, strictly mutually exclusive via audioMode
I2SClass i2sMic(I2S_NUM_0);
I2SClass i2sSpk(I2S_NUM_1);

volatile AudioMode audioMode = AUDIO_IDLE;
bool oledReady = false;
bool wsConnected = false;
bool wasWifiConnected = false;

ArisExpression currentExpr = EXPR_NEUTRAL;
String currentStateLabel = "IDLE";
String pendingAudioUrl = "";

unsigned long lastWifiAttemptMs = 0;
unsigned long lastHeartbeatMs = 0;
unsigned long lastOledDrawMs = 0;

// ---------------------------------------------------------------------------
// Helper Functions
// ---------------------------------------------------------------------------
String buildHttpUrl(const String& path) {
  if (path.startsWith("https://")) {
    return path;
  }
  if (path.startsWith("http://")) {
#if ARIS_USE_TLS
    // Reject silent downgrade to cleartext when TLS mode is enabled
    return "";
#else
    return path;
#endif
  }
#if ARIS_USE_TLS
  String url = "https://";
#else
  String url = "http://";
#endif
  url += ARIS_SERVER_HOST;
  url += ":";
  url += String(ARIS_SERVER_PORT);
  if (!path.startsWith("/")) {
    url += "/";
  }
  url += path;
  return url;
}

void refreshOledNow() {
  if (!oledReady) return;
  drawArisFace(
    u8g2,
    currentExpr,
    currentStateLabel.c_str(),
    WiFi.status() == WL_CONNECTED,
    wsConnected,
    millis()
  );
}

void setLocalMood(ArisExpression expr, const char* stateText) {
  currentExpr = expr;
  currentStateLabel = stateText ? String(stateText) : String(expressionToLabel(expr));
  refreshOledNow();
}

void sendWsJson(const JsonDocument& doc) {
  if (!wsConnected) return;
  String out;
  serializeJson(doc, out);
  webSocket.sendTXT(out);
}

void sendAudioEvent(const char* eventName) {
  JsonDocument doc;
  doc["type"] = "audio_event";
  doc["event"] = eventName;
  sendWsJson(doc);
}

void sendHeartbeat() {
  if (!wsConnected) return;
  JsonDocument doc;
  doc["type"] = "heartbeat";
  doc["rssi"] = WiFi.RSSI();
  doc["firmware_version"] = FIRMWARE_VERSION;
  sendWsJson(doc);
  lastHeartbeatMs = millis();
}

// ---------------------------------------------------------------------------
// INMP441 Microphone Capture -> POST /api/audio/turn
// ---------------------------------------------------------------------------
void captureAndUploadVoiceTurn(bool buttonHeld) {
  if (audioMode != AUDIO_IDLE) {
    Serial.println("[AUDIO WARN] Audio peripheral busy; skipping mic capture.");
    return;
  }
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[AUDIO ERROR] Wi-Fi disconnected; cannot upload voice turn.");
    setLocalMood(EXPR_ERROR, "NO WIFI");
    return;
  }
  if (!psramFound()) {
    Serial.println("[AUDIO ERROR] PSRAM required for bounded WAV buffering.");
    setLocalMood(EXPR_ERROR, "NO PSRAM");
    return;
  }

  audioMode = AUDIO_CAPTURING;
  sendAudioEvent("listening_start");
  setLocalMood(EXPR_LISTENING, "LISTENING");

  // Explicitly ensure speaker port is inactive before initializing mic
  i2sSpk.end();

  i2sMic.setPins(MIC_I2S_SCK_PIN, MIC_I2S_WS_PIN, -1, MIC_I2S_SD_PIN);
  if (!i2sMic.begin(I2S_MODE_STD, MIC_SAMPLE_RATE_HZ, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT)) {
    Serial.printf("[MIC ERROR] I2S mic begin failed (err=%d)\n", i2sMic.lastError());
    audioMode = AUDIO_IDLE;
    setLocalMood(EXPR_ERROR, "MIC ERR");
    return;
  }

  const size_t maxSamples = (size_t)MIC_SAMPLE_RATE_HZ * MIC_MAX_SECONDS;
  const size_t maxWavSize = PCM_WAV_HEADER_SIZE + (maxSamples * sizeof(int16_t));
  uint8_t* wavBuf = (uint8_t*)ps_malloc(maxWavSize);
  int32_t* chunkBuf = (int32_t*)ps_malloc(MIC_CHUNK_SAMPLES * sizeof(int32_t));

  if (wavBuf == nullptr || chunkBuf == nullptr) {
    Serial.println("[MIC ERROR] PSRAM allocation failed.");
    if (wavBuf) free(wavBuf);
    if (chunkBuf) free(chunkBuf);
    i2sMic.end();
    audioMode = AUDIO_IDLE;
    setLocalMood(EXPR_ERROR, "MEM ERR");
    return;
  }

  int16_t* pcmOut = (int16_t*)(wavBuf + PCM_WAV_HEADER_SIZE);
  size_t samplesCaptured = 0;
  unsigned long recStartMs = millis();

  Serial.println("[MIC] Recording 16 kHz mono audio...");
  while (samplesCaptured < maxSamples) {
    size_t remaining = maxSamples - samplesCaptured;
    size_t samplesThisChunk = (remaining < MIC_CHUNK_SAMPLES) ? remaining : MIC_CHUNK_SAMPLES;
    size_t bytesRead = i2sMic.readBytes((char*)chunkBuf, samplesThisChunk * sizeof(int32_t));
    if (bytesRead == 0 || (bytesRead % sizeof(int32_t)) != 0 || i2sMic.lastError() != 0) {
      Serial.printf("[MIC ERROR] I2S read failed (err=%d)\n", i2sMic.lastError());
      break;
    }

    size_t gotSamples = bytesRead / sizeof(int32_t);
    for (size_t i = 0; i < gotSamples; i++) {
      pcmOut[samplesCaptured + i] = (int16_t)(chunkBuf[i] >> 16);
    }
    samplesCaptured += gotSamples;

    unsigned long nowMs = millis();
    if (nowMs - lastOledDrawMs >= OLED_FRAME_INTERVAL_MS) {
      lastOledDrawMs = nowMs;
      refreshOledNow();
    }
    webSocket.loop();

    if (buttonHeld && digitalRead(PTT_BUTTON_PIN) == HIGH && (nowMs - recStartMs) >= MIC_MIN_MS) {
      break;
    }
  }

  // Always stop mic I2S before network upload / potential speaker playback
  i2sMic.end();
  free(chunkBuf);
  audioMode = AUDIO_IDLE;

  if (samplesCaptured < (MIC_SAMPLE_RATE_HZ / 4)) {
    Serial.println("[MIC WARN] Recording too short; discarding.");
    free(wavBuf);
    setLocalMood(EXPR_NEUTRAL, "IDLE");
    return;
  }

  const size_t pcmBytes = samplesCaptured * sizeof(int16_t);
  const size_t wavSize = PCM_WAV_HEADER_SIZE + pcmBytes;
  const pcm_wav_header_t header = PCM_WAV_HEADER_DEFAULT(
    (uint32_t)pcmBytes, MIC_BITS_PER_SAMPLE, MIC_SAMPLE_RATE_HZ, MIC_CHANNELS
  );
  memcpy(wavBuf, &header, PCM_WAV_HEADER_SIZE);

  setLocalMood(EXPR_THINKING, "THINKING");

  String head;
  head.reserve(512);
  head += "--" + String(MULTIPART_BOUNDARY) + "\r\n";
  head += "Content-Disposition: form-data; name=\"source\"\r\n\r\nesp32\r\n";
  head += "--" + String(MULTIPART_BOUNDARY) + "\r\n";
  head += "Content-Disposition: form-data; name=\"session_id\"\r\n\r\n" + String(ARIS_DEVICE_ID) + ":default\r\n";
  head += "--" + String(MULTIPART_BOUNDARY) + "\r\n";
  head += "Content-Disposition: form-data; name=\"client_id\"\r\n\r\n" + String(ARIS_DEVICE_ID) + "\r\n";
  head += "--" + String(MULTIPART_BOUNDARY) + "\r\n";
  head += "Content-Disposition: form-data; name=\"speak\"\r\n\r\ntrue\r\n";
  head += "--" + String(MULTIPART_BOUNDARY) + "\r\n";
  head += "Content-Disposition: form-data; name=\"file\"; filename=\"esp32_mic.wav\"\r\n";
  head += "Content-Type: audio/wav\r\n\r\n";

  String tail = "\r\n--" + String(MULTIPART_BOUNDARY) + "--\r\n";
  size_t totalLen = head.length() + wavSize + tail.length();
  uint8_t* payload = (uint8_t*)ps_malloc(totalLen);
  if (payload == nullptr) {
    Serial.println("[AUDIO ERROR] PSRAM multipart allocation failed.");
    free(wavBuf);
    setLocalMood(EXPR_ERROR, "MEM ERR");
    return;
  }

  memcpy(payload, head.c_str(), head.length());
  memcpy(payload + head.length(), wavBuf, wavSize);
  memcpy(payload + head.length() + wavSize, tail.c_str(), tail.length());
  free(wavBuf);

  String turnUrl = buildHttpUrl("/api/audio/turn");
  if (turnUrl.length() == 0) {
    free(payload);
    setLocalMood(EXPR_ERROR, "TLS ERR");
    return;
  }
  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(AUDIO_TURN_TIMEOUT_MS);

  Serial.printf("[AUDIO] POST %s (%u bytes)...\n", turnUrl.c_str(), (unsigned int)totalLen);
#if ARIS_USE_TLS
  if (strlen(ARIS_ROOT_CA_PEM) == 0) {
    Serial.println("[TLS ERROR] ARIS_ROOT_CA_PEM is empty; refusing unverified HTTPS POST.");
    free(payload);
    setLocalMood(EXPR_ERROR, "CA ERR");
    return;
  }
  WiFiClientSecure client;
  client.setCACert(ARIS_ROOT_CA_PEM);
  bool begun = http.begin(client, turnUrl);
#else
  WiFiClient client;
  bool begun = http.begin(client, turnUrl);
#endif
  if (!begun) {
    free(payload);
    setLocalMood(EXPR_ERROR, "HTTP ERR");
    return;
  }

  if (strlen(ARIS_DEVICE_TOKEN) > 0) {
    http.addHeader("X-ARIS-Device-Token", ARIS_DEVICE_TOKEN);
  }
  if (strlen(ARIS_API_KEY) > 0) {
    http.addHeader("X-ARIS-API-Key", ARIS_API_KEY);
  }
  http.addHeader("Content-Type", String("multipart/form-data; boundary=") + MULTIPART_BOUNDARY);

  int code = http.POST(payload, totalLen);
  free(payload);

  if (code == 200) {
    String respBody = http.getString();
    Serial.println("[AUDIO] Voice turn response: " + respBody);
  } else {
    Serial.printf("[AUDIO ERROR] /api/audio/turn HTTP %d\n", code);
    setLocalMood(EXPR_ERROR, "API ERR");
  }
  http.end();
}

// ---------------------------------------------------------------------------
// MAX98357A Speaker Streaming Playback <- GET /api/audio/{id}.wav
// ---------------------------------------------------------------------------
static uint16_t readLE16(const uint8_t* p) {
  return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t readLE32(const uint8_t* p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

void playAudioFromUrl(const String& audioPath) {
  if (audioMode != AUDIO_IDLE) {
    Serial.println("[SPK WARN] Audio peripheral busy; skipping playback.");
    return;
  }
  if (WiFi.status() != WL_CONNECTED || audioPath.length() == 0) {
    return;
  }

  audioMode = AUDIO_PLAYING;
  // Ensure mic port is stopped so I2S peripherals never conflict
  i2sMic.end();

  String fullUrl = buildHttpUrl(audioPath);
  if (fullUrl.length() == 0) {
    Serial.println("[TLS ERROR] Refusing cleartext audio download when ARIS_USE_TLS is enabled.");
    audioMode = AUDIO_IDLE;
    return;
  }
  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);

  Serial.println("[SPK] Streaming WAV: " + fullUrl);
#if ARIS_USE_TLS
  if (strlen(ARIS_ROOT_CA_PEM) == 0) {
    Serial.println("[TLS ERROR] ARIS_ROOT_CA_PEM is empty; refusing unverified HTTPS audio GET.");
    audioMode = AUDIO_IDLE;
    return;
  }
  WiFiClientSecure client;
  client.setCACert(ARIS_ROOT_CA_PEM);
  bool begun = http.begin(client, fullUrl);
#else
  WiFiClient client;
  bool begun = http.begin(client, fullUrl);
#endif
  if (!begun) {
    audioMode = AUDIO_IDLE;
    return;
  }
  if (strlen(ARIS_DEVICE_TOKEN) > 0) {
    http.addHeader("X-ARIS-Device-Token", ARIS_DEVICE_TOKEN);
  }
  if (strlen(ARIS_API_KEY) > 0) {
    http.addHeader("X-ARIS-API-Key", ARIS_API_KEY);
  }

  int code = http.GET();
  if (code != 200) {
    Serial.printf("[SPK ERROR] Audio GET failed with HTTP %d\n", code);
    http.end();
    audioMode = AUDIO_IDLE;
    return;
  }

  WiFiClient* stream = http.getStreamPtr();
  uint8_t riffHdr[12];
  if (stream->readBytes(riffHdr, 12) != 12 ||
      memcmp(riffHdr, "RIFF", 4) != 0 ||
      memcmp(riffHdr + 8, "WAVE", 4) != 0) {
    Serial.println("[SPK ERROR] Invalid WAV header.");
    http.end();
    audioMode = AUDIO_IDLE;
    return;
  }

  uint16_t numChannels = 1;
  uint32_t sampleRate = 22050;
  uint16_t bitsPerSample = 16;
  uint32_t dataBytesRemaining = 0;
  bool foundData = false;

  while (http.connected() || stream->available() >= 8) {
    uint8_t chunkHdr[8];
    if (stream->readBytes(chunkHdr, 8) != 8) break;
    uint32_t chunkSize = readLE32(chunkHdr + 4);
    if (memcmp(chunkHdr, "fmt ", 4) == 0 && chunkSize >= 16) {
      uint8_t fmtBuf[32];
      size_t toRead = min((size_t)chunkSize, sizeof(fmtBuf));
      if (stream->readBytes(fmtBuf, toRead) != toRead) break;
      numChannels = readLE16(fmtBuf + 2);
      sampleRate = readLE32(fmtBuf + 4);
      bitsPerSample = readLE16(fmtBuf + 14);
      if (chunkSize > toRead) {
        for (size_t s = 0; s < chunkSize - toRead; s++) stream->read();
      }
    } else if (memcmp(chunkHdr, "data", 4) == 0) {
      dataBytesRemaining = chunkSize;
      foundData = true;
      break;
    } else {
      for (uint32_t s = 0; s < chunkSize; s++) {
        while (stream->available() == 0 && http.connected()) delay(1);
        if (stream->available() > 0) stream->read();
      }
    }
  }

  if (!foundData || bitsPerSample != 16 || sampleRate == 0) {
    Serial.println("[SPK ERROR] Unsupported WAV format.");
    http.end();
    audioMode = AUDIO_IDLE;
    return;
  }

  i2sSpk.setPins(SPK_I2S_BCLK_PIN, SPK_I2S_LRC_PIN, SPK_I2S_DIN_PIN, -1);
  if (!i2sSpk.begin(I2S_MODE_STD, sampleRate, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO)) {
    Serial.printf("[SPK ERROR] I2S speaker begin failed (err=%d)\n", i2sSpk.lastError());
    http.end();
    audioMode = AUDIO_IDLE;
    return;
  }

  sendAudioEvent("playback_start");
  setLocalMood(EXPR_SPEAKING, "SPEAKING");

  static uint8_t rxBuf[1024];
  static int16_t stereoBuf[1024]; // 512 mono samples -> 1024 stereo int16 samples

  while (dataBytesRemaining > 0 && (http.connected() || stream->available() > 0)) {
    size_t want = min((size_t)dataBytesRemaining, sizeof(rxBuf));
    int avail = stream->available();
    if (avail <= 0) {
      delay(2);
      webSocket.loop();
      continue;
    }
    size_t toRead = min(want, (size_t)avail);
    // Keep sample-aligned reads
    size_t align = (numChannels == 2) ? 4 : 2;
    toRead = (toRead / align) * align;
    if (toRead == 0) {
      delay(1);
      continue;
    }

    size_t got = stream->readBytes(rxBuf, toRead);
    if (got == 0) break;
    dataBytesRemaining -= got;

    if (numChannels == 1) {
      size_t monoCount = got / 2;
      const int16_t* monoIn = (const int16_t*)rxBuf;
      for (size_t i = 0; i < monoCount; i++) {
        int16_t s = monoIn[i];
        stereoBuf[i * 2] = s;
        stereoBuf[i * 2 + 1] = s;
      }
      i2sSpk.write((const uint8_t*)stereoBuf, monoCount * 4);
    } else {
      i2sSpk.write(rxBuf, got);
    }

    unsigned long nowMs = millis();
    if (nowMs - lastOledDrawMs >= OLED_FRAME_INTERVAL_MS) {
      lastOledDrawMs = nowMs;
      refreshOledNow();
    }
    webSocket.loop();
  }

  i2sSpk.end();
  http.end();
  audioMode = AUDIO_IDLE;
  sendAudioEvent("playback_end");
  setLocalMood(EXPR_NEUTRAL, "IDLE");
  Serial.println("[SPK] Playback complete.");
}

// ---------------------------------------------------------------------------
// WebSocket Event Handler (/ws/device)
// ---------------------------------------------------------------------------
void onWebSocketEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_DISCONNECTED:
      wsConnected = false;
      Serial.println("[WS] Disconnected from ARIS backend.");
      refreshOledNow();
      break;

    case WStype_CONNECTED:
      wsConnected = true;
      Serial.println("[WS] Connected to ARIS backend /ws/device.");
      sendHeartbeat();
      refreshOledNow();
      break;

    case WStype_TEXT: {
      JsonDocument doc;
      DeserializationError err = deserializeJson(doc, payload, length);
      if (err) {
        Serial.printf("[WS ERROR] JSON parse failed: %s\n", err.c_str());
        return;
      }

      const char* msgType = doc["type"] | "";
      if (strcmp(msgType, "oled_expression") == 0 || strcmp(msgType, "state_update") == 0) {
        String exprName = doc["expression"] | "neutral";
        String stateName = doc["state"] | "IDLE";
        setLocalMood(parseExpressionName(exprName), stateName.c_str());
      } else if (strcmp(msgType, "audio_command") == 0) {
        String action = doc["action"] | "";
        String url = doc["audio_url"] | "";
        if (action == "play_url" && url.length() > 0) {
          pendingAudioUrl = url;
        }
      }
      break;
    }

    default:
      break;
  }
}

void connectWifi() {
  Serial.printf("[WIFI] Connecting to %s...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  unsigned long startMs = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - startMs) < WIFI_CONNECT_TIMEOUT_MS) {
    delay(300);
    refreshOledNow();
  }

  if (WiFi.status() == WL_CONNECTED) {
    wasWifiConnected = true;
    Serial.print("[WIFI] Connected! IP: ");
    Serial.println(WiFi.localIP());
  } else {
    wasWifiConnected = false;
    Serial.println("[WIFI WARN] Connection failed; will retry.");
  }
}

void initWebSocket() {
  String wsPath = "/ws/device?device_id=" + String(ARIS_DEVICE_ID);
  String extraHeaders = "";
  if (strlen(ARIS_DEVICE_TOKEN) > 0) {
    extraHeaders += String("X-ARIS-Device-Token: ") + ARIS_DEVICE_TOKEN;
  }
  if (strlen(ARIS_API_KEY) > 0) {
    if (extraHeaders.length() > 0) extraHeaders += "\r\n";
    extraHeaders += String("X-ARIS-API-Key: ") + ARIS_API_KEY;
  }
  if (extraHeaders.length() > 0) {
    webSocket.setExtraHeaders(extraHeaders.c_str());
  }
#if ARIS_USE_TLS
  if (strlen(ARIS_ROOT_CA_PEM) == 0) {
    Serial.println("[TLS ERROR] ARIS_ROOT_CA_PEM is empty; refusing unverified WSS connection.");
    return;
  }
  webSocket.beginSslWithCA(ARIS_SERVER_HOST, ARIS_SERVER_PORT, wsPath.c_str(), ARIS_ROOT_CA_PEM);
#else
  webSocket.begin(ARIS_SERVER_HOST, ARIS_SERVER_PORT, wsPath.c_str());
#endif
  webSocket.onEvent(onWebSocketEvent);
  webSocket.setReconnectInterval(5000);
}

void cycleAllExpressionsTest() {
  const char* allExprs[] = {
    "neutral", "listening", "thinking", "happy", "sad",
    "confused", "surprised", "speaking", "error", "sleeping"
  };
  for (int i = 0; i < 10; i++) {
    setLocalMood(parseExpressionName(allExprs[i]), expressionToLabel(parseExpressionName(allExprs[i])));
    delay(650);
  }
  setLocalMood(EXPR_NEUTRAL, "IDLE");
}

void handleSerialCommands() {
  while (Serial.available() > 0) {
    char cmd = (char)Serial.read();
    if (cmd == '\r' || cmd == '\n' || cmd == ' ') continue;
    if (cmd == 'r') {
      captureAndUploadVoiceTurn(false);
    } else if (cmd == 't') {
      JsonDocument doc;
      doc["type"] = "chat";
      doc["message"] = "Hello ARIS from ESP32-S3!";
      doc["session_id"] = String(ARIS_DEVICE_ID) + ":default";
      doc["speak"] = true;
      sendWsJson(doc);
    } else if (cmd == 'h') {
      sendHeartbeat();
    } else if (cmd == 'e') {
      cycleAllExpressionsTest();
    }
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(800);
  Serial.println("\nARIS ESP32-S3 Firmware Starting (SH1106 + INMP441 + MAX98357A)...");

  pinMode(PTT_BUTTON_PIN, INPUT_PULLUP);

  Wire.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  oledReady = u8g2.begin();
  if (oledReady) {
    setLocalMood(EXPR_NEUTRAL, "BOOTING");
  } else {
    Serial.println("[OLED WARN] SH1106 initialization failed.");
  }

  connectWifi();
  initWebSocket();
  setLocalMood(EXPR_NEUTRAL, "IDLE");

  Serial.println("Ready: hold BOOT (GPIO 0) or send 'r' in Serial Monitor to talk, 'e' to test OLED moods.");
}

void loop() {
  handleSerialCommands();

  wl_status_t wifiStatus = WiFi.status();
  unsigned long nowMs = millis();

  if (wifiStatus != WL_CONNECTED) {
    if (wasWifiConnected) {
      wasWifiConnected = false;
      wsConnected = false;
      setLocalMood(EXPR_ERROR, "NO WIFI");
    }
    if (nowMs - lastWifiAttemptMs >= WIFI_RECONNECT_INTERVAL_MS) {
      lastWifiAttemptMs = nowMs;
      connectWifi();
    }
    return;
  }

  if (!wasWifiConnected) {
    wasWifiConnected = true;
    initWebSocket();
  }

  webSocket.loop();

  if (pendingAudioUrl.length() > 0 && audioMode == AUDIO_IDLE) {
    String toPlay = pendingAudioUrl;
    pendingAudioUrl = "";
    playAudioFromUrl(toPlay);
  }

  if (digitalRead(PTT_BUTTON_PIN) == LOW && audioMode == AUDIO_IDLE) {
    delay(35);
    if (digitalRead(PTT_BUTTON_PIN) == LOW) {
      captureAndUploadVoiceTurn(true);
    }
  }

  if (wsConnected && (nowMs - lastHeartbeatMs >= HEARTBEAT_INTERVAL_MS)) {
    sendHeartbeat();
  }

  if (nowMs - lastOledDrawMs >= OLED_FRAME_INTERVAL_MS) {
    lastOledDrawMs = nowMs;
    refreshOledNow();
  }
}
