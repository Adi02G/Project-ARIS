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

static const char* ARIS_HEALTH_URL = "http://192.168.1.48:8000/health";
static const char* ARIS_VISION_URL = "http://192.168.1.48:8000/v1/vision";
static const char* ARIS_VISION_PROMPT = "Describe what you see in detail.";
static const char* MULTIPART_BOUNDARY = "----ARISBoundary7MA4YWxkTrZu0gW";

unsigned long lastReconnectAttemptMs = 0;
unsigned long lastStatusLogMs = 0;
unsigned long lastHealthCheckMs = 0;
bool wasConnected = false;
bool cameraReady = false;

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

void handleSerialCommands() {
  while (Serial.available() > 0) {
    char cmd = (char)Serial.read();
    if (cmd == '\r' || cmd == '\n' || cmd == ' ' || cmd == '\t') {
      continue;
    }
    if (cmd == 'c') {
      captureSingleFrame();
    } else {
      Serial.print("[SERIAL] Unknown command '");
      Serial.print(cmd);
      Serial.println("'. Send 'c' to capture one JPEG frame.");
    }
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(1000);  // Allow native USB CDC serial monitor time to attach

  Serial.println();
  Serial.println("ARIS Stage D2.3 — ESP32-S3 Wi-Fi, Health Check & OV3660 Vision Upload");
  cameraReady = initCamera();
  if (!cameraReady) {
    Serial.println("[CAM WARN] Continuing without camera; Wi-Fi and HTTP health check remain active.");
  } else {
    Serial.println("[CAM] Send 'c' in Serial Monitor to capture and upload one JPEG frame.");
  }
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



