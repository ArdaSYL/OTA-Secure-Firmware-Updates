// net: bring the network up.
//   real board (CONFIG_OTA_NET_WIFI):    Wi-Fi station, SSID/password from devinfo
//   QEMU       (CONFIG_OTA_NET_OPENETH): emulated OpenCores Ethernet, DHCP from QEMU (10.0.2.15)
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

// Start the interface and wait up to CONFIG_OTA_NET_TIMEOUT_S for an IP address,
// then restart the connection attempt once and wait the same time again.
// ESP_OK: we have an IP. ESP_ERR_TIMEOUT: still no IP, but the driver keeps
// trying in the background; net_is_up() turns true when it gets one.
// Needs esp_netif_init() and the default event loop (app_main does both).
esp_err_t net_connect(void);

bool net_is_up(void);

// Our IPv4 address as text ("0.0.0.0" when down).
void net_ip_str(char *buf, size_t len);

// "wifi" or "ethernet (open_eth)"
const char *net_kind(void);

#ifdef __cplusplus
}
#endif
