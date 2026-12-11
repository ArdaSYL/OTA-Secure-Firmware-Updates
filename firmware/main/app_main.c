// Secure OTA firmware: boot banner, network, mutual-TLS MQTT (M2),
// telemetry every 5 s, secure OTA agent + post-update self-test (M3).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "nvs_flash.h"

#include "devinfo.h"
#include "mqtt_link.h"
#include "net.h"
#include "ota_agent.h"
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
    ESP_LOGI(TAG, " fault     %s", devinfo_fault_mode());
    ESP_LOGI(TAG, "==============================================");
    if (strcmp(devinfo_fault_mode(), "none") != 0) {
        for (int i = 0; i < 3; i++) {
            ESP_LOGE(TAG, "!!! FAULT INJECTION BUILD: OTA_FAULT_MODE=%s - test image, must roll back !!!",
                     devinfo_fault_mode());
        }
    }
}

// OTA_FAULT_MODE=crash_on_boot: crash 3 s after boot, before the self-test can
// pass. The bootloader then rolls back on the next boot.
static void crash_now(void *arg)
{
    ESP_LOGE(TAG, "!!! OTA_FAULT_MODE=crash_on_boot: abort() now !!!");
    abort();
}

static void start_crash_timer(void)
{
    const esp_timer_create_args_t a = {.callback = crash_now, .name = "fault_crash"};
    esp_timer_handle_t t;
    if (esp_timer_create(&a, &t) == ESP_OK) {
        esp_timer_start_once(t, 3000 * 1000);
    }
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
    if (strcmp(devinfo_fault_mode(), "crash_on_boot") == 0) {
        start_crash_timer();
    }

    init_nvs();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    net_connect();   // keeps trying in the background if it times out

    ESP_ERROR_CHECK(ota_agent_init());   // before MQTT, so no manifest is missed
    mqtt_link_start();   // retries with backoff until the broker answers

    sensor_init();

    // After an update: self-test within 60 s -> valid + "updated", or roll back.
    // After a rollback: report "rolled_back". Runs in its own task.
    selftest_run();

    while (true) {
        float t = 0;
        char ip[16];
        net_ip_str(ip, sizeof(ip));
        if (sensor_read_celsius(&t) == ESP_OK) {
            bool mqtt = mqtt_link_is_connected();
            ESP_LOGI(TAG, "temp=%.2f C%s  net=%s ip=%s mqtt=%s", t,
                     sensor_is_simulated() ? " (sim)" : "",
                     net_is_up() ? "up" : "down", ip, mqtt ? "up" : "down");
            // Telemetry goes out from here (never from the MQTT event handler);
            // publish only queues it, so this does not block.
            if (mqtt) {
                mqtt_link_publish_telemetry(t);
            }
        } else {
            ESP_LOGW(TAG, "temperature read failed");
        }
        vTaskDelay(pdMS_TO_TICKS(TEMP_PERIOD_MS));
    }
}
