// devinfo: who this device is and how it was built.
//
// Every value comes from the "Secure OTA" Kconfig menu, unless
// tools/build_overrides.py set an override at build time (env var or
// firmware/secrets.ini). Other components ask here instead of reading
// CONFIG_OTA_* directly, so there is one place that decides.
#pragma once

#include <stdbool.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

const char *devinfo_device_id(void);     // e.g. "dev01" (= certificate CN)
const char *devinfo_model(void);         // "esp32s3-sensor"
int devinfo_fw_version(void);            // FW_VERSION, a single increasing integer

const char *devinfo_broker_host(void);   // 10.0.2.2 (QEMU) or 192.168.137.1 (hotspot)
int devinfo_broker_port(void);           // 8883

const char *devinfo_wifi_ssid(void);     // "" when not configured (or in QEMU)
const char *devinfo_wifi_pass(void);

// Label of the app partition we are running from: "factory", "ota_0" or "ota_1".
const char *devinfo_running_partition(void);

// Human readable OTA state of the running partition, e.g. "valid",
// "pending verify" or "n/a (factory)". Used in the boot banner.
const char *devinfo_running_state(void);

// Fault injection for rollback tests: "none", "selftest_fail" or "crash_on_boot".
const char *devinfo_fault_mode(void);

// "ESP32-S3 rev v0.2, 2 cores, 16 MB flash" into buf.
void devinfo_chip(char *buf, size_t len);

#ifdef __cplusplus
}
#endif
