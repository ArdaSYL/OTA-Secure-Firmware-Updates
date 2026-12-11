// selftest_run: what happens on the boot after an update (contract section 11,
// simulator/device.py run_selftest + on_connected).
//
//   running image "pending verify" (first boot of a new image):
//     within 60 s: network up + MQTT connected + one sensor value
//       pass -> esp_ota_mark_app_valid_cancel_rollback(), "updated", clear NVS
//       fail -> esp_ota_mark_app_invalid_rollback_and_reboot()
//     a crash or reset before that also rolls back: the bootloader marks a
//     pending image that boots a second time as aborted (rollback enabled).
//   running image valid, NVS still has a pending update, and we ARE the
//   previous version -> we were rolled back to: "rolled_back / selftest_failed"
#include "ota_agent.h"

#include <inttypes.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_ota_ops.h"

#include "devinfo.h"
#include "manifest_verify.h"
#include "mqtt_link.h"
#include "net.h"
#include "ota_internal.h"
#include "ota_state.h"
#include "sensor.h"

#define SELFTEST_WINDOW_MS 60000
// The image must also stay up this long before it is marked valid, so a crash
// in the first seconds (OTA_FAULT_MODE=crash_on_boot aborts after 3 s) rolls
// back instead of leaving a valid image that crashes.
#define SELFTEST_MIN_RUN_MS 10000
#define POLL_MS            250

static const char *TAG = "selftest";

static ota_pending_t s_pending;
static bool s_have_pending;

static void publish_final(const char *state, ota_reason_t reason)
{
    char metrics[160];
    int64_t total = s_pending.elapsed_ms + ota_boot_ms();   // manifest -> now, across reboots
    ota_metrics_json(metrics, sizeof(metrics), s_pending.verify_ms, s_pending.download_ms, total,
                     s_pending.bytes);
    ESP_LOGW(TAG, "update %s: %s%s%s, metrics %s", s_pending.update_id, state,
             reason == OTA_OK ? "" : " / ", reason == OTA_OK ? "" : ota_reason_str(reason), metrics);
    mqtt_link_publish_status(state, reason == OTA_OK ? NULL : ota_reason_str(reason),
                             s_pending.update_id, metrics);
}

static void roll_back(const char *why)
{
    ESP_LOGE(TAG, "self-test FAILED (%s) after %" PRId64 " ms: rolling back", why, ota_boot_ms());
    if (s_have_pending) {
        s_pending.elapsed_ms += ota_boot_ms();   // so the old firmware's total_ms includes this boot
        ota_state_save(&s_pending);
    }
    mqtt_link_flush(1000);
    mqtt_link_stop();
    esp_ota_mark_app_invalid_rollback_and_reboot();   // does not return on success
    ESP_LOGE(TAG, "rollback failed: no previous image? restarting");
    esp_restart();
}

static void selftest_task(void *arg)
{
    bool fault = strcmp(devinfo_fault_mode(), "selftest_fail") == 0;
    bool net = false, mqtt = false, sensor = false;
    float t = 0;
    ESP_LOGI(TAG, "new image v%d on %s is pending verify: self-test (network, MQTT, sensor; "
             "stay up %d s; limit %d s)", devinfo_fw_version(), devinfo_running_partition(),
             SELFTEST_MIN_RUN_MS / 1000, SELFTEST_WINDOW_MS / 1000);
    while (ota_boot_ms() < SELFTEST_WINDOW_MS) {
        net = net_is_up();
        mqtt = mqtt_link_is_connected();
        if (!sensor) {
            sensor = sensor_read_celsius(&t) == ESP_OK;
        }
        if (net && mqtt && sensor && ota_boot_ms() >= SELFTEST_MIN_RUN_MS) {
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
    }
    ESP_LOGI(TAG, "checks after %" PRId64 " ms: network %s, mqtt %s, sensor %s", ota_boot_ms(),
             net ? "ok" : "FAIL", mqtt ? "ok" : "FAIL", sensor ? "ok" : "FAIL");
    if (fault) {
        ESP_LOGE(TAG, "!!! OTA_FAULT_MODE=selftest_fail: failing the self-test on purpose !!!");
        roll_back("fault injection");
    }
    if (!(net && mqtt && sensor)) {
        roll_back(!net ? "no network" : (!mqtt ? "no MQTT connection" : "no sensor value"));
    }

    esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "mark valid: %s", esp_err_to_name(err));
        roll_back("could not mark the image valid");
    }
    ESP_LOGI(TAG, "self-test passed: v%d on %s is now valid (%.1f C)", devinfo_fw_version(),
             devinfo_running_partition(), t);
    if (s_have_pending && s_pending.new_version == devinfo_fw_version()) {
        publish_final("updated", OTA_OK);
    } else {
        ESP_LOGW(TAG, "no matching pending update in NVS: not reporting \"updated\"");
    }
    ota_state_clear();
    ota_release();   // claimed in ota_agent_init(): updates are accepted again
    vTaskDelete(NULL);
}

static void report_rollback_task(void *arg)
{
    while (!mqtt_link_is_connected()) {   // after "online", like the simulator
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
    }
    vTaskDelay(pdMS_TO_TICKS(200));
    publish_final("rolled_back", OTA_R_SELFTEST_FAILED);
    if (mqtt_link_flush(10000) != ESP_OK) {
        ESP_LOGW(TAG, "rolled_back not acknowledged yet; it stays queued (QoS1)");
    }
    ota_state_clear();
    vTaskDelete(NULL);
}

void selftest_run(void)
{
    s_have_pending = ota_state_load(&s_pending);
    const esp_partition_t *running = esp_ota_get_running_partition();
    esp_ota_img_states_t st = ESP_OTA_IMG_UNDEFINED;
    bool pending_verify = esp_ota_get_state_partition(running, &st) == ESP_OK &&
                          st == ESP_OTA_IMG_PENDING_VERIFY;
    if (s_have_pending) {
        ESP_LOGI(TAG, "NVS: pending update %s, v%" PRId64 " -> v%" PRId64 ", %" PRId64 " ms so far",
                 s_pending.update_id, s_pending.prev_version, s_pending.new_version, s_pending.elapsed_ms);
    }

    if (pending_verify) {
        xTaskCreate(selftest_task, "selftest", 4096, NULL, 5, NULL);
        return;
    }
    if (!s_have_pending) {
        ESP_LOGI(TAG, "no update pending, image %s", devinfo_running_partition());
        return;
    }
    if (devinfo_fw_version() == s_pending.prev_version) {
        ESP_LOGW(TAG, "back on v%d after a failed update to v%" PRId64 ": reporting rolled_back",
                 devinfo_fw_version(), s_pending.new_version);
        xTaskCreate(report_rollback_task, "rollback_rep", 4096, NULL, 5, NULL);
        return;
    }
    ESP_LOGW(TAG, "stale pending update in NVS (running v%d): cleared", devinfo_fw_version());
    ota_state_clear();
}
