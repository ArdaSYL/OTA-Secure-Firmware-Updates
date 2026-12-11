// devinfo: identity and build settings, see include/devinfo.h.
#include "devinfo.h"

#include <stdio.h>
#include "sdkconfig.h"
#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"

// Build-time overrides written by tools/build_overrides.py (gitignored).
#if __has_include("ota_overrides.h")
#include "ota_overrides.h"
#endif

#ifndef OTA_OVR_DEVICE_ID
#define OTA_OVR_DEVICE_ID CONFIG_OTA_DEVICE_ID
#endif
#ifndef OTA_OVR_FW_VERSION
#define OTA_OVR_FW_VERSION CONFIG_OTA_FW_VERSION
#endif
#ifndef OTA_OVR_BROKER_HOST
#define OTA_OVR_BROKER_HOST CONFIG_OTA_BROKER_HOST
#endif
#ifndef OTA_OVR_BROKER_PORT
#define OTA_OVR_BROKER_PORT CONFIG_OTA_BROKER_PORT
#endif
#ifndef OTA_OVR_WIFI_SSID
#ifdef CONFIG_OTA_WIFI_SSID
#define OTA_OVR_WIFI_SSID CONFIG_OTA_WIFI_SSID
#else
#define OTA_OVR_WIFI_SSID ""
#endif
#endif
#ifndef OTA_OVR_WIFI_PASS
#ifdef CONFIG_OTA_WIFI_PASS
#define OTA_OVR_WIFI_PASS CONFIG_OTA_WIFI_PASS
#else
#define OTA_OVR_WIFI_PASS ""
#endif
#endif

#ifndef OTA_OVR_FAULT_MODE
#if defined(CONFIG_OTA_FAULT_SELFTEST_FAIL)
#define OTA_OVR_FAULT_MODE "selftest_fail"
#elif defined(CONFIG_OTA_FAULT_CRASH_ON_BOOT)
#define OTA_OVR_FAULT_MODE "crash_on_boot"
#else
#define OTA_OVR_FAULT_MODE "none"
#endif
#endif

const char *devinfo_fault_mode(void) { return OTA_OVR_FAULT_MODE; }

const char *devinfo_device_id(void) { return OTA_OVR_DEVICE_ID; }
const char *devinfo_model(void) { return CONFIG_OTA_DEVICE_MODEL; }
int devinfo_fw_version(void) { return OTA_OVR_FW_VERSION; }
const char *devinfo_broker_host(void) { return OTA_OVR_BROKER_HOST; }
int devinfo_broker_port(void) { return OTA_OVR_BROKER_PORT; }
const char *devinfo_wifi_ssid(void) { return OTA_OVR_WIFI_SSID; }
const char *devinfo_wifi_pass(void) { return OTA_OVR_WIFI_PASS; }

const char *devinfo_running_partition(void)
{
    const esp_partition_t *p = esp_ota_get_running_partition();
    return p ? p->label : "?";
}

const char *devinfo_running_state(void)
{
    const esp_partition_t *p = esp_ota_get_running_partition();
    if (p == NULL) {
        return "unknown";
    }
    if (p->subtype == ESP_PARTITION_SUBTYPE_APP_FACTORY) {
        return "n/a (factory)";
    }
    esp_ota_img_states_t st;
    if (esp_ota_get_state_partition(p, &st) != ESP_OK) {
        return "unknown";
    }
    switch (st) {
    case ESP_OTA_IMG_NEW:            return "new";
    case ESP_OTA_IMG_PENDING_VERIFY: return "pending verify";
    case ESP_OTA_IMG_VALID:          return "valid";
    case ESP_OTA_IMG_INVALID:        return "invalid";
    case ESP_OTA_IMG_ABORTED:        return "aborted";
    default:                         return "undefined";
    }
}

void devinfo_chip(char *buf, size_t len)
{
    esp_chip_info_t info;
    esp_chip_info(&info);
    uint32_t flash = 0;
    esp_flash_get_size(NULL, &flash);
    snprintf(buf, len, "%s rev v%d.%d, %d cores, %lu MB flash",
             CONFIG_IDF_TARGET, info.revision / 100, info.revision % 100,
             info.cores, (unsigned long)(flash / (1024 * 1024)));
}
