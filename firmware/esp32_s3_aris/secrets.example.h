#pragma once

// Copy this file to "secrets.h" in the same directory and enter your local settings.
// Never commit "secrets.h" to version control.

#define WIFI_SSID "YOUR_2_4GHZ_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// IPv4 address and port of the Windows PC running ARIS backend.server
#define ARIS_SERVER_HOST "192.168.1.100"
#define ARIS_SERVER_PORT 8000
#define ARIS_DEVICE_ID "esp32-s3-1"

// Per-device secret matching backend ARIS_DEVICE_KEYS (never commit real secrets.h)
#define ARIS_DEVICE_TOKEN "CHANGE_ME_TO_STRONG_DEVICE_TOKEN"

// Optional operator API key fallback (leave empty "" when using per-device ARIS_DEVICE_TOKEN)
#define ARIS_API_KEY ""
