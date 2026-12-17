#pragma once

// Copy this file to "secrets.h" in the same directory and enter your rotated Wi-Fi & server settings.
// Never commit "secrets.h" to version control.

#define WIFI_SSID "YOUR_2_4GHZ_WIFI_SSID"
#define WIFI_PASSWORD "YOUR_ROTATED_WIFI_PASSWORD"

// Windows PC ARIS server endpoint & API key (matching .env ARIS_API_KEY / ARIS_DEVICE_KEYS)
#define ARIS_SERVER_HOST "192.168.1.100"
#define ARIS_SERVER_PORT 8000
#define ARIS_API_KEY "CHANGE_ME_TO_API_OR_DEVICE_KEY"
