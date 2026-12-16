/*
 * ARIS Stage D1.1 — Minimal ESP32-S3 Wi-Fi Foundation
 *
 * Target Hardware:
 *   - ESP32-S3 N16R8 (16 MB Flash, 8 MB OPI PSRAM)
 *
 * Arduino IDE Settings:
 *   - Board: ESP32S3 Dev Module
 *   - Flash Size: 16MB (128Mb)
 *   - PSRAM: OPI PSRAM
 *   - USB CDC On Boot: Enabled (when using native USB port)
 *
 * Scope:
 *   - Connects to 2.4 GHz Wi-Fi using credentials in local secrets.h
 *   - Prints connection status, IP, gateway, MAC, and RSSI
 *   - Handles connection timeouts and automatic reconnection
 *   - Polls ARIS HTTP GET /health endpoint and prints status + JSON response
 */

#include <WiFi.h>
#include <WiFiClient.h>
#include <HTTPClient.h>
#include "esp_camera.h"
#include <ESP_I2S.h>
#include "wav_header.h"
#include <math.h>

// Verified Keyestudio MB0184 / CAMERA_MODEL_ESP32S3_EYE pin mapping
#define PWDN_GPIO_NUM   -1
#define RESET_GPIO_NUM  -1
#define XCLK_GPIO_NUM   15
#define SIOD_GPIO_NUM   4
#define SIOC_GPIO_NUM   5
#define Y9_GPIO_NUM     16
#define Y8_GPIO_NUM     17
#define Y7_GPIO_NUM     18
#define Y6_GPIO_NUM     12
#define Y5_GPIO_NUM     10
#define Y4_GPIO_NUM     8
#define Y3_GPIO_NUM     9
#define Y2_GPIO_NUM     11
#define VSYNC_GPIO_NUM  6
#define HREF_GPIO_NUM   7
#define PCLK_GPIO_NUM   13

// Verified INMP441 I2S microphone pin mapping (D3.2)
#define MIC_I2S_SCK_PIN   1
#define MIC_I2S_WS_PIN    2
#define MIC_I2S_SD_PIN    21

#if __has_include("secrets.h")
  #include "secrets.h"
#else
  #error "Missing secrets.h! Copy secrets.example.h to secrets.h and set your Wi-Fi credentials."
#endif

#ifndef ARIS_API_KEY
  #error "Missing ARIS_API_KEY in secrets.h! Define ARIS_API_KEY for ARIS Vision API authentication."
#endif

static const unsigned long SERIAL_BAUD = 115200;
static const unsigned long WIFI_CONNECT_TIMEOUT_MS = 20000;
static const unsigned long WIFI_POLL_INTERVAL_MS = 500;
static const unsigned long WIFI_RECONNECT_INTERVAL_MS = 10000;
static const unsigned long STATUS_LOG_INTERVAL_MS = 30000;
static const unsigned long HEALTH_CHECK_INTERVAL_MS = 30000;
static const uint16_t HTTP_TIMEOUT_MS = 5000;
static const uint16_t VISION_HTTP_TIMEOUT_MS = 60000;
static const size_t MAX_VISION_IMAGE_BYTES = 5 * 1024 * 1024;
static const int CAMERA_XCLK_FREQ_HZ = 20000000;
static const int CAMERA_JPEG_QUALITY = 12;
static const uint32_t MIC_SAMPLE_RATE_HZ = 16000;
static const uint16_t MIC_BITS_PER_SAMPLE = 16;
static const uint16_t MIC_CHANNELS = 1;
static const size_t MIC_RECORD_SECONDS = 5;
static const size_t MIC_CHUNK_SAMPLES = 512;

static const char* ARIS_HEALTH_URL = "http://192.168.1.48:8000/health";
static const char* ARIS_VISION_URL = "http://192.168.1.48:8000/v1/vision";
static const char* ARIS_VISION_PROMPT = "Describe what you see in detail.";
static const char* MULTIPART_BOUNDARY = "----ARISBoundary7MA4YWxkTrZu0gW";

unsigned long lastReconnectAttemptMs = 0;
unsigned long lastStatusLogMs = 0;
unsigned long lastHealthCheckMs = 0;
bool wasConnected = false;
bool cameraReady = false;
bool micReady = false;
I2SClass i2sMic(I2S_NUM_0);

const char* wifiStatusToString(wl_status_t status) {
  switch (status) {
    case WL_IDLE_STATUS:     return "WL_IDLE_STATUS";
    case WL_NO_SSID_AVAIL:   return "WL_NO_SSID_AVAIL (SSID not found - verify 2.4 GHz band)";
    case WL_SCAN_COMPLETED:  return "WL_SCAN_COMPLETED";
    case WL_CONNECTED:       return "WL_CONNECTED";
    case WL_CONNECT_FAILED:  return "WL_CONNECT_FAILED (check Wi-Fi password or auth mode)";
    case WL_CONNECTION_LOST: return "WL_CONNECTION_LOST";
    case WL_DISCONNECTED:    return "WL_DISCONNECTED";
    default:                 return "UNKNOWN_STATUS";
  }
}

void printWifiDetails() {
  Serial.println();
  Serial.println("=== ARIS ESP32-S3 Wi-Fi Connected ===");
  Serial.print("Status:   ");
  Serial.println(wifiStatusToString(WiFi.status()));
  Serial.print("SSID:     ");
  Serial.println(WiFi.SSID());
  Serial.print("IP:       ");
  Serial.println(WiFi.localIP());
  Serial.print("Gateway:  ");
  Serial.println(WiFi.gatewayIP());
  Serial.print("MAC:      ");
  Serial.println(WiFi.macAddress());
  Serial.print("RSSI:     ");
  Serial.print(WiFi.RSSI());
  Serial.println(" dBm");
  Serial.println("=====================================");
}

void checkArisHealth() {
  if (WiFi.status() != WL_CONNECTED) {
    return;
  }

  WiFiClient client;
  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);

  Serial.print("[HTTP] GET ");
  Serial.println(ARIS_HEALTH_URL);

  if (!http.begin(client, ARIS_HEALTH_URL)) {
    Serial.println("[HTTP ERROR] Failed to initialize HTTP client for ARIS health URL.");
    http.end();
    return;
  }

  int httpCode = http.GET();
  if (httpCode > 0) {
    Serial.print("[HTTP] Status Code: ");
    Serial.println(httpCode);
    String payload = http.getString();
    Serial.print("[HTTP] Response Body: ");
    Serial.println(payload);
  } else {
    Serial.print("[HTTP ERROR] Request failed: ");
    Serial.println(http.errorToString(httpCode));
  }

  http.end();
  lastHealthCheckMs = millis();
}

bool connectToWifi() {
  Serial.print("Connecting to 2.4 GHz Wi-Fi SSID: ");
  Serial.println(WIFI_SSID);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  unsigned long startMs = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - startMs) < WIFI_CONNECT_TIMEOUT_MS) {
    delay(WIFI_POLL_INTERVAL_MS);
    Serial.print(".");
  }
  Serial.println();

  wl_status_t status = WiFi.status();
  if (status == WL_CONNECTED) {
    wasConnected = true;
    lastStatusLogMs = millis();
    printWifiDetails();
    checkArisHealth();
    return true;
  }

  wasConnected = false;
  Serial.print("[WIFI ERROR] Connection timed out or failed. Status: ");
  Serial.println(wifiStatusToString(status));
  WiFi.disconnect(false);
  return false;
}

bool initCamera() {
  Serial.println("[CAM] Checking PSRAM...");
  if (!psramFound()) {
    Serial.println("[CAM ERROR] PSRAM not detected! Enable Tools -> PSRAM -> OPI PSRAM.");
    return false;
  }
  Serial.print("[CAM] PSRAM OK (free bytes: ");
  Serial.print(ESP.getFreePsram());
  Serial.println(")");

  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = CAMERA_XCLK_FREQ_HZ;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_VGA;
  config.jpeg_quality = CAMERA_JPEG_QUALITY;
  config.fb_count = 1;
  config.fb_location = CAMERA_FB_IN_PSRAM;
  config.grab_mode = CAMERA_GRAB_WHEN_EMPTY;
  config.jpeg_buffer_size = 0;

  Serial.println("[CAM] Initializing OV3660 camera (JPEG, VGA, quality=12, 1 FB in PSRAM, 20 MHz XCLK)...");
  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("[CAM ERROR] esp_camera_init failed with error 0x%x\n", err);
    return false;
  }
  Serial.println("[CAM] esp_camera_init succeeded.");

  sensor_t *s = esp_camera_sensor_get();
  if (s == nullptr) {
    Serial.println("[CAM ERROR] esp_camera_sensor_get() returned NULL.");
    return false;
  }

  Serial.printf("[CAM] Detected sensor PID: 0x%04X\n", s->id.PID);
  if (s->id.PID != OV3660_PID) {
    Serial.printf("[CAM ERROR] Unexpected sensor PID 0x%04X (expected 0x%04X for OV3660).\n",
                  s->id.PID, OV3660_PID);
    return false;
  }

  Serial.println("[CAM] OV3660 confirmed (0x3660). Applying OV3660 tuning...");
  s->set_vflip(s, 1);
  s->set_brightness(s, 1);
  s->set_saturation(s, -2);
  Serial.println("[CAM] Camera ready.");
  return true;
}

const char* pixelFormatToString(pixformat_t fmt) {
  switch (fmt) {
    case PIXFORMAT_JPEG:      return "PIXFORMAT_JPEG";
    case PIXFORMAT_RGB565:    return "PIXFORMAT_RGB565";
    case PIXFORMAT_YUV422:    return "PIXFORMAT_YUV422";
    case PIXFORMAT_GRAYSCALE: return "PIXFORMAT_GRAYSCALE";
    default:                  return "UNKNOWN_FORMAT";
  }
}

const char* visionHttpErrorLabel(int httpCode) {
  switch (httpCode) {
    case 401: return "Unauthorized (check X-ARIS-API-Key)";
    case 403: return "Forbidden (client lacks 'vision' scope)";
    case 413: return "Payload Too Large (exceeds 5 MB limit)";
    case 415: return "Unsupported Media Type (invalid image format)";
    case 422: return "Unprocessable Entity (invalid multipart form fields)";
    case 500: return "Internal Server Error";
    case 503: return "Service Unavailable (server busy or vision model unavailable)";
    case 504: return "Gateway Timeout (vision inference timed out)";
    default:  return "Unexpected HTTP Error";
  }
}

void uploadFrameToVision(const uint8_t *jpegBuf, size_t jpegLen) {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[VISION ERROR] Wi-Fi is not connected; cannot upload frame.");
    return;
  }

  if (jpegBuf == nullptr || jpegLen == 0) {
    Serial.println("[VISION ERROR] Empty JPEG buffer; skipping upload.");
    return;
  }

  if (jpegLen > MAX_VISION_IMAGE_BYTES) {
    Serial.printf("[VISION ERROR] Frame size (%u bytes) exceeds 5 MB limit (%u bytes).\n",
                  (unsigned int)jpegLen, (unsigned int)MAX_VISION_IMAGE_BYTES);
    return;
  }

  String head;
  head.reserve(256);
  head += "--";
  head += MULTIPART_BOUNDARY;
  head += "\r\nContent-Disposition: form-data; name=\"prompt\"\r\n\r\n";
  head += ARIS_VISION_PROMPT;
  head += "\r\n--";
  head += MULTIPART_BOUNDARY;
  head += "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"frame.jpg\"\r\n";
  head += "Content-Type: image/jpeg\r\n\r\n";

  String tail = "\r\n--";
  tail += MULTIPART_BOUNDARY;
  tail += "--\r\n";

  size_t headLen = head.length();
  size_t tailLen = tail.length();
  size_t totalLen = headLen + jpegLen + tailLen;

  uint8_t *payload = (uint8_t *)ps_malloc(totalLen);
  if (payload == nullptr) {
    Serial.printf("[VISION ERROR] Failed to allocate %u bytes in PSRAM for multipart upload.\n",
                  (unsigned int)totalLen);
    return;
  }

  memcpy(payload, head.c_str(), headLen);
  memcpy(payload + headLen, jpegBuf, jpegLen);
  memcpy(payload + headLen + jpegLen, tail.c_str(), tailLen);

  WiFiClient client;
  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(VISION_HTTP_TIMEOUT_MS);

  Serial.print("[VISION] POST ");
  Serial.print(ARIS_VISION_URL);
  Serial.printf(" (%u bytes multipart)...\n", (unsigned int)totalLen);

  if (!http.begin(client, ARIS_VISION_URL)) {
    Serial.println("[VISION ERROR] Failed to initialize HTTP client for ARIS Vision URL.");
    free(payload);
    http.end();
    return;
  }

  http.addHeader("X-ARIS-API-Key", ARIS_API_KEY);
  http.addHeader("Content-Type", String("multipart/form-data; boundary=") + MULTIPART_BOUNDARY);

  int httpCode = http.POST(payload, totalLen);
  free(payload);
  payload = nullptr;

  if (httpCode <= 0) {
    Serial.print("[VISION ERROR] Request failed: ");
    Serial.println(http.errorToString(httpCode));
  } else {
    String responseBody = http.getString();
    if (httpCode == 200) {
      Serial.println("[VISION] Status Code: 200");
      Serial.print("[VISION] Response Body: ");
      Serial.println(responseBody);
    } else {
      Serial.printf("[VISION ERROR] HTTP %d - %s\n", httpCode, visionHttpErrorLabel(httpCode));
      Serial.print("[VISION ERROR] Response Body: ");
      Serial.println(responseBody);
    }
  }

  http.end();
}

void captureSingleFrame() {
  if (!cameraReady) {
    Serial.println("[CAM ERROR] Camera is not initialized; cannot capture frame.");
    return;
  }

  Serial.println("[CAM] Capturing single JPEG frame...");
  camera_fb_t *fb = esp_camera_fb_get();
  if (fb == nullptr) {
    Serial.println("[CAM ERROR] Frame capture failed (esp_camera_fb_get returned NULL).");
    return;
  }

  bool hasValidBuffer = (fb->buf != nullptr && fb->len >= 3);
  bool isJpeg = hasValidBuffer &&
                (fb->buf[0] == 0xFF && fb->buf[1] == 0xD8 && fb->buf[2] == 0xFF);

  Serial.print("[CAM] Width: ");
  Serial.print(fb->width);
  Serial.print(" | Height: ");
  Serial.print(fb->height);
  Serial.print(" | Format: ");
  Serial.print(pixelFormatToString(fb->format));
  Serial.print(" (");
  Serial.print((int)fb->format);
  Serial.print(") | Size: ");
  Serial.print(fb->len);
  Serial.println(" bytes");

  if (isJpeg) {
    Serial.println("[CAM] JPEG magic bytes verified: FF D8 FF");
    uploadFrameToVision(fb->buf, fb->len);
  } else if (hasValidBuffer) {
    Serial.printf("[CAM ERROR] Invalid JPEG header: %02X %02X %02X (expected FF D8 FF)\n",
                  fb->buf[0], fb->buf[1], fb->buf[2]);
  } else {
    Serial.println("[CAM ERROR] Framebuffer is empty or NULL.");
  }

  esp_camera_fb_return(fb);
  Serial.println("[CAM] Framebuffer released.");
}

bool initMicrophone() {
  Serial.println("[MIC] Checking PSRAM...");
  if (!psramFound()) {
    Serial.println("[MIC ERROR] PSRAM not detected! Enable Tools -> PSRAM -> OPI PSRAM.");
    return false;
  }

  i2sMic.setPins(MIC_I2S_SCK_PIN, MIC_I2S_WS_PIN, -1, MIC_I2S_SD_PIN);
  if (!i2sMic.begin(I2S_MODE_STD, MIC_SAMPLE_RATE_HZ, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO, I2S_STD_SLOT_LEFT)) {
    Serial.printf("[MIC ERROR] I2S begin failed (port=%d, err=%d).\n",
                  (int)i2sMic.getPort(), i2sMic.lastError());
    return false;
  }

  Serial.printf("[MIC] INMP441 I2S initialized on port %d (16000 Hz, 32-bit RX -> 16-bit mono PCM).\n",
                (int)i2sMic.getPort());
  return true;
}

void recordMicSample() {
  if (!micReady) {
    Serial.println("[MIC ERROR] Microphone is not initialized; cannot record.");
    return;
  }

  const size_t totalSamples = (size_t)MIC_SAMPLE_RATE_HZ * MIC_RECORD_SECONDS;
  const size_t pcmBytes = totalSamples * sizeof(int16_t);
  const size_t wavSize = PCM_WAV_HEADER_SIZE + pcmBytes;

  uint8_t *wavBuf = (uint8_t *)ps_malloc(wavSize);
  if (wavBuf == nullptr) {
    Serial.printf("[MIC ERROR] Failed to allocate %u bytes in PSRAM for WAV buffer.\n",
                  (unsigned int)wavSize);
    return;
  }

  int32_t *chunkBuf = (int32_t *)ps_malloc(MIC_CHUNK_SAMPLES * sizeof(int32_t));
  if (chunkBuf == nullptr) {
    Serial.println("[MIC ERROR] Failed to allocate PSRAM chunk buffer.");
    free(wavBuf);
    return;
  }

  const pcm_wav_header_t wavHeader = PCM_WAV_HEADER_DEFAULT(
    (uint32_t)pcmBytes, MIC_BITS_PER_SAMPLE, MIC_SAMPLE_RATE_HZ, MIC_CHANNELS
  );
  memcpy(wavBuf, &wavHeader, PCM_WAV_HEADER_SIZE);

  int16_t *pcmOut = (int16_t *)(wavBuf + PCM_WAV_HEADER_SIZE);
  size_t samplesCaptured = 0;
  double sumSquares = 0.0;
  int32_t peakAbs = 0;
  int32_t rawFirst8[8] = {0};
  size_t rawFirstCount = 0;
  int32_t rawMin = INT32_MAX;
  int32_t rawMax = INT32_MIN;

  Serial.printf("[MIC] Recording %u seconds (%u samples at %u Hz)...\n",
                (unsigned int)MIC_RECORD_SECONDS,
                (unsigned int)totalSamples,
                (unsigned int)MIC_SAMPLE_RATE_HZ);

  unsigned long startMs = millis();

  while (samplesCaptured < totalSamples) {
    size_t remaining = totalSamples - samplesCaptured;
    size_t samplesThisChunk = (remaining < MIC_CHUNK_SAMPLES) ? remaining : MIC_CHUNK_SAMPLES;
    size_t bytesToRead = samplesThisChunk * sizeof(int32_t);

    size_t bytesRead = i2sMic.readBytes((char *)chunkBuf, bytesToRead);
    if (bytesRead == 0 || (bytesRead % sizeof(int32_t)) != 0 || i2sMic.lastError() != 0) {
      Serial.printf("[MIC ERROR] I2S read failed (bytesRead=%u, err=%d).\n",
                    (unsigned int)bytesRead, i2sMic.lastError());
      free(chunkBuf);
      free(wavBuf);
      return;
    }

    size_t samplesRead = bytesRead / sizeof(int32_t);
    for (size_t i = 0; i < samplesRead; i++) {
      int32_t rawSample = chunkBuf[i];
      if (rawFirstCount < 8) {
        rawFirst8[rawFirstCount++] = rawSample;
      }
      if (rawSample < rawMin) {
        rawMin = rawSample;
      }
      if (rawSample > rawMax) {
        rawMax = rawSample;
      }

      // INMP441 sends 24-bit signed MSB-aligned audio in a 32-bit I2S frame.
      int16_t sample16 = (int16_t)(rawSample >> 16);
      pcmOut[samplesCaptured + i] = sample16;

      double s = (double)sample16;
      sumSquares += s * s;
      int32_t absSample = (sample16 < 0) ? -(int32_t)sample16 : (int32_t)sample16;
      if (absSample > peakAbs) {
        peakAbs = absSample;
      }
    }
    samplesCaptured += samplesRead;
  }

  unsigned long elapsedMs = millis() - startMs;
  double rmsLevel = (samplesCaptured > 0) ? sqrt(sumSquares / (double)samplesCaptured) : 0.0;
  bool validWavHeader = (wavSize >= PCM_WAV_HEADER_SIZE &&
                         memcmp(wavBuf, "RIFF", 4) == 0 &&
                         memcmp(wavBuf + 8, "WAVE", 4) == 0);

  Serial.printf("[MIC] Duration: %lu ms (%.2f s)\n", elapsedMs, elapsedMs / 1000.0);
  Serial.printf("[MIC] Samples:  %u\n", (unsigned int)samplesCaptured);
  Serial.printf("[MIC] WAV Size: %u bytes\n", (unsigned int)wavSize);
  Serial.printf("[MIC] RMS Level:  %.2f / 32767\n", rmsLevel);
  Serial.printf("[MIC] Peak Level: %ld / 32767\n", (long)peakAbs);
  Serial.print("[MIC] First 8 raw 32-bit samples:");
  for (size_t i = 0; i < rawFirstCount; i++) {
    Serial.printf(" 0x%08lX", (unsigned long)(uint32_t)rawFirst8[i]);
  }
  Serial.println();
  Serial.printf("[MIC] Raw 32-bit Min: %ld (0x%08lX) | Max: %ld (0x%08lX)\n",
                (long)rawMin, (unsigned long)(uint32_t)rawMin,
                (long)rawMax, (unsigned long)(uint32_t)rawMax);
  Serial.printf("[MIC] RIFF/WAVE Header: %s\n", validWavHeader ? "VALID" : "INVALID");

  free(chunkBuf);
  free(wavBuf);
  Serial.println("[MIC] PSRAM audio buffers released.");
}

// ---------------------------------------------------------------------------
// Temporary Isolated ARIS D3.3 INMP441 Left/Right Channel Diagnostic
// ---------------------------------------------------------------------------
static const size_t D3_3_DIAG_SECONDS = 2;

void testInmp441Channel(const char *slotLabel, i2s_std_slot_mask_t slotMask) {
  Serial.println();
  Serial.printf("=== [D3.3] Testing %s (%u s at %u Hz) ===\n",
                slotLabel,
                (unsigned int)D3_3_DIAG_SECONDS,
                (unsigned int)MIC_SAMPLE_RATE_HZ);

  if (!psramFound()) {
    Serial.printf("[D3.3 ERROR][%s] PSRAM not detected.\n", slotLabel);
    return;
  }

  int32_t *chunkBuf = (int32_t *)ps_malloc(MIC_CHUNK_SAMPLES * sizeof(int32_t));
  if (chunkBuf == nullptr) {
    Serial.printf("[D3.3 ERROR][%s] Failed to allocate PSRAM chunk buffer.\n", slotLabel);
    return;
  }

  i2sMic.setPins(MIC_I2S_SCK_PIN, MIC_I2S_WS_PIN, -1, MIC_I2S_SD_PIN);
  if (!i2sMic.begin(I2S_MODE_STD, MIC_SAMPLE_RATE_HZ, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO, slotMask)) {
    Serial.printf("[D3.3 ERROR][%s] I2S begin failed (port=%d, err=%d).\n",
                  slotLabel, (int)i2sMic.getPort(), i2sMic.lastError());
    free(chunkBuf);
    i2sMic.end();
    return;
  }

  const size_t totalSamples = (size_t)MIC_SAMPLE_RATE_HZ * D3_3_DIAG_SECONDS;
  size_t samplesCaptured = 0;
  double sumSquares = 0.0;
  int32_t peakAbs = 0;
  int32_t rawFirst8[8] = {0};
  size_t rawFirstCount = 0;
  int32_t rawMin = INT32_MAX;
  int32_t rawMax = INT32_MIN;
  size_t nonZeroRawCount = 0;
  size_t validNonZeroSamples = 0;
  bool readFailed = false;

  unsigned long startMs = millis();

  while (samplesCaptured < totalSamples) {
    size_t remaining = totalSamples - samplesCaptured;
    size_t samplesThisChunk = (remaining < MIC_CHUNK_SAMPLES) ? remaining : MIC_CHUNK_SAMPLES;
    size_t bytesToRead = samplesThisChunk * sizeof(int32_t);

    size_t bytesRead = i2sMic.readBytes((char *)chunkBuf, bytesToRead);
    if (bytesRead == 0 || (bytesRead % sizeof(int32_t)) != 0 || i2sMic.lastError() != 0) {
      Serial.printf("[D3.3 ERROR][%s] I2S read failed (bytesRead=%u, err=%d).\n",
                    slotLabel, (unsigned int)bytesRead, i2sMic.lastError());
      readFailed = true;
      break;
    }

    size_t samplesRead = bytesRead / sizeof(int32_t);
    for (size_t i = 0; i < samplesRead; i++) {
      int32_t rawSample = chunkBuf[i];
      if (rawFirstCount < 8) {
        rawFirst8[rawFirstCount++] = rawSample;
      }
      if (rawSample < rawMin) {
        rawMin = rawSample;
      }
      if (rawSample > rawMax) {
        rawMax = rawSample;
      }
      if (rawSample != 0) {
        nonZeroRawCount++;
        if (rawSample != -1) {
          validNonZeroSamples++;
        }
      }

      // INMP441 sends 24-bit signed MSB-aligned audio in a 32-bit I2S frame.
      int16_t sample16 = (int16_t)(rawSample >> 16);
      double s = (double)sample16;
      sumSquares += s * s;
      int32_t absSample = (sample16 < 0) ? -(int32_t)sample16 : (int32_t)sample16;
      if (absSample > peakAbs) {
        peakAbs = absSample;
      }
    }
    samplesCaptured += samplesRead;
  }

  unsigned long elapsedMs = millis() - startMs;
  double rmsLevel = (samplesCaptured > 0) ? sqrt(sumSquares / (double)samplesCaptured) : 0.0;
  bool gotValidSamples = (!readFailed && samplesCaptured > 0 && validNonZeroSamples > 0);

  Serial.printf("[D3.3][%s] Duration: %lu ms (%.2f s)\n", slotLabel, elapsedMs, elapsedMs / 1000.0);
  Serial.printf("[D3.3][%s] Samples received: %u\n", slotLabel, (unsigned int)samplesCaptured);
  Serial.printf("[D3.3][%s] First 8 raw 32-bit samples:", slotLabel);
  for (size_t i = 0; i < rawFirstCount; i++) {
    Serial.printf(" 0x%08lX", (unsigned long)(uint32_t)rawFirst8[i]);
  }
  Serial.println();
  if (samplesCaptured > 0) {
    Serial.printf("[D3.3][%s] Raw 32-bit Min: %ld (0x%08lX) | Max: %ld (0x%08lX)\n",
                  slotLabel,
                  (long)rawMin, (unsigned long)(uint32_t)rawMin,
                  (long)rawMax, (unsigned long)(uint32_t)rawMax);
  } else {
    Serial.printf("[D3.3][%s] Raw 32-bit Min/Max: N/A (0 samples)\n", slotLabel);
  }
  Serial.printf("[D3.3][%s] RMS Level: %.2f / 32767 | Peak Level: %ld / 32767\n",
                slotLabel, rmsLevel, (long)peakAbs);
  Serial.printf("[D3.3][%s] Non-zero raw samples (raw != 0): %u | Non-0xFFFFFFFF valid samples: %u\n",
                slotLabel, (unsigned int)nonZeroRawCount, (unsigned int)validNonZeroSamples);
  Serial.printf("[D3.3][%s] Valid non-zero samples received: %s\n",
                slotLabel, gotValidSamples ? "YES" : "NO");

  bool stopped = i2sMic.end();
  Serial.printf("[D3.3][%s] i2sMic.end() -> %s\n",
                slotLabel, stopped ? "OK (I2S stopped and released)" : "FAILED");
  free(chunkBuf);
}

void runInmp441ChannelDiagnostic() {
  Serial.println();
  Serial.println("============================================================");
  Serial.println("[D3.3] Starting Isolated INMP441 LEFT/RIGHT Channel Test");
  Serial.printf("[D3.3] Pins unchanged: SCK=%d, WS=%d, SD=%d\n",
                MIC_I2S_SCK_PIN, MIC_I2S_WS_PIN, MIC_I2S_SD_PIN);
  Serial.println("============================================================");

  // Release any active I2S instance before running sequential channel tests.
  bool preStopped = i2sMic.end();
  micReady = false;
  Serial.printf("[D3.3] Pre-test I2S release (i2sMic.end()) -> %s\n",
                preStopped ? "OK" : "FAILED");
  delay(100);

  testInmp441Channel("I2S_STD_SLOT_LEFT", I2S_STD_SLOT_LEFT);
  delay(150);
  testInmp441Channel("I2S_STD_SLOT_RIGHT", I2S_STD_SLOT_RIGHT);

  Serial.println("============================================================");
  Serial.println("[D3.3] Diagnostic Complete. I2S remains stopped.");
  Serial.println("============================================================");
}

void handleSerialCommands() {
  while (Serial.available() > 0) {
    char cmd = (char)Serial.read();
    if (cmd == '\r' || cmd == '\n' || cmd == ' ' || cmd == '\t') {
      continue;
    }
    if (cmd == 'c') {
      captureSingleFrame();
    } else if (cmd == 'm') {
      recordMicSample();
    } else if (cmd == 'd') {
      runInmp441ChannelDiagnostic();
    } else {
      Serial.print("[SERIAL] Unknown command '");
      Serial.print(cmd);
      Serial.println("'. Send 'c' for camera capture/upload, 'm' for 5s mic capture, or 'd' for D3.3 L/R diagnostic.");
    }
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(1000);  // Allow native USB CDC serial monitor time to attach

  Serial.println();
  Serial.println("ARIS Stage D3.2 (+ Temp Isolated D3.3 L/R Diag) — ESP32-S3");
  cameraReady = initCamera();
  if (!cameraReady) {
    Serial.println("[CAM WARN] Continuing without camera; Wi-Fi and HTTP health check remain active.");
  } else {
    Serial.println("[CAM] Send 'c' in Serial Monitor to capture and upload one JPEG frame.");
  }
  micReady = initMicrophone();
  if (!micReady) {
    Serial.println("[MIC WARN] Continuing without microphone; Wi-Fi, HTTP, and camera remain active.");
  } else {
    Serial.println("[MIC] Send 'm' in Serial Monitor to record a 5-second WAV sample.");
  }
  Serial.println("[D3.3] Send 'd' in Serial Monitor to run temporary 2s LEFT + 2s RIGHT INMP441 diagnostic.");
  connectToWifi();
}

void loop() {
  handleSerialCommands();

  wl_status_t status = WiFi.status();
  unsigned long nowMs = millis();

  if (status != WL_CONNECTED) {
    if (wasConnected) {
      Serial.print("[WIFI WARN] Disconnected. Status: ");
      Serial.println(wifiStatusToString(status));
      wasConnected = false;
    }

    if (nowMs - lastReconnectAttemptMs >= WIFI_RECONNECT_INTERVAL_MS) {
      lastReconnectAttemptMs = nowMs;
      Serial.println("[WIFI] Attempting reconnect...");
      connectToWifi();
    }
    return;
  }

  if (nowMs - lastStatusLogMs >= STATUS_LOG_INTERVAL_MS) {
    lastStatusLogMs = nowMs;
    Serial.print("[WIFI OK] IP: ");
    Serial.print(WiFi.localIP());
    Serial.print(" | RSSI: ");
    Serial.print(WiFi.RSSI());
    Serial.println(" dBm");
  }

  if (nowMs - lastHealthCheckMs >= HEALTH_CHECK_INTERVAL_MS) {
    checkArisHealth();
  }
}



