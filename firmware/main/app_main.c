// Secure OTA firmware, M1 skeleton: boot banner, network up, temperature every 5 s.
//
// Later modules plug in at the TODO hooks below:
//   M2 mqtt_start()      mTLS MQTT link (telemetry, status, ota topics)
//   M3 ota_agent_init()  manifest check, download, verify, install
//   M3 selftest_run()    after an update: mark the image valid or roll back
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "nvs_flash.h"

#include "devinfo.h"
#include "net.h"
#include "sensor.h"

#define TEMP_PERIOD_MS 5000

static const char *TAG = "app";

static void print_banner(void)
{
    char chip[96];
    devinfo_chip(chip, sizeof(chip));
    ESP_LOGI(TAG, "==============================================");
    ESP_LOGI(TAG, " Secure OTA firmware");
    ESP_LOGI(TAG, " device    %s (model %s)", devinfo_device_id(), devinfo_model());
    ESP_LOGI(TAG, " FW_VERSION %d", devinfo_fw_version());
    ESP_LOGI(TAG, " partition %s, state %s", devinfo_running_partition(), devinfo_running_state());
    ESP_LOGI(TAG, " chip      %s", chip);
    ESP_LOGI(TAG, " network   %s, broker %s:%d", net_kind(), devinfo_broker_host(), devinfo_broker_port());
    ESP_LOGI(TAG, "==============================================");
}

static void init_nvs(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
}

void app_main(void)
{
    print_banner();

    init_nvs();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    // TODO(M3): selftest_run() - if this image is "pending verify" after an OTA,
    // check it within 60 s and mark it valid, or roll back. Until then a fresh
    // OTA image would roll back on the next reset (rollback is enabled).

    net_connect();   // keeps trying in the background if it times out

    // TODO(M2): mqtt_start() - mTLS connection to devinfo_broker_host():8883,
    // retained "online" status, last will "offline".
    // TODO(M3): ota_agent_init() - subscribe to devices/<id>/ota and handle manifests.

    sensor_init();

    while (true) {
        float t = 0;
        char ip[16];
        net_ip_str(ip, sizeof(ip));
        if (sensor_read_celsius(&t) == ESP_OK) {
            ESP_LOGI(TAG, "temp=%.2f C%s  net=%s ip=%s", t,
                     sensor_is_simulated() ? " (sim)" : "",
                     net_is_up() ? "up" : "down", ip);
            // TODO(M2): publish telemetry {fw_version, temp_c, uptime_s, ...} on devices/<id>/telemetry
        } else {
            ESP_LOGW(TAG, "temperature read failed");
        }
        vTaskDelay(pdMS_TO_TICKS(TEMP_PERIOD_MS));
    }
}
