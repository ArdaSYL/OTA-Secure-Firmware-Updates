// ota_agent: manifest -> check -> download -> verify -> install -> reboot.
// Mirrors simulator/device.py (_update) and simulator/README.md.
#include "ota_agent.h"

#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "psa/crypto.h"

#include "certs.h"
#include "devinfo.h"
#include "manifest_verify.h"
#include "mqtt_link.h"
#include "ota_internal.h"
#include "ota_state.h"

#define CHUNK            4096
#define HTTP_TIMEOUT_MS  15000
#define AGENT_STACK      8192

static const char *TAG = "ota";

typedef struct {
    char *json;
    int len;
} ota_msg_t;

static QueueHandle_t s_queue;
static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static bool s_busy;

// ------------------------------------------------------------------ shared helpers

bool ota_try_claim(void)
{
    bool ok;
    taskENTER_CRITICAL(&s_lock);
    ok = !s_busy;
    s_busy = true;
    taskEXIT_CRITICAL(&s_lock);
    return ok;
}

void ota_release(void)
{
    taskENTER_CRITICAL(&s_lock);
    s_busy = false;
    taskEXIT_CRITICAL(&s_lock);
}

static int64_t s_boot_base_ms;

int64_t ota_now_ms(void) { return esp_timer_get_time() / 1000; }

int64_t ota_boot_ms(void) { return ota_now_ms() - s_boot_base_ms; }

void ota_metrics_json(char *buf, size_t len, int64_t verify_ms, int64_t download_ms,
                      int64_t total_ms, int64_t bytes)
{
    snprintf(buf, len,
             "{\"verify_ms\":%" PRId64 ",\"download_ms\":%" PRId64 ",\"total_ms\":%" PRId64 ",\"bytes\":%" PRId64 "}",
             verify_ms, download_ms, total_ms, bytes);
}

// ------------------------------------------------------------------ MQTT callback (MQTT task)

static void on_manifest(const char *json, int len)
{
    // Only copy and hand over: never do the work in the MQTT task.
    if (!ota_try_claim()) {
        ESP_LOGW(TAG, "manifest ignored: an update (or a self-test) is already running");
        return;
    }
    ota_msg_t msg = {.json = malloc(len + 1), .len = len};
    if (msg.json == NULL) {
        ESP_LOGE(TAG, "manifest dropped: out of memory");
        ota_release();
        return;
    }
    memcpy(msg.json, json, len);
    msg.json[len] = '\0';
    if (xQueueSend(s_queue, &msg, 0) != pdTRUE) {
        ESP_LOGE(TAG, "manifest dropped: queue full");
        free(msg.json);
        ota_release();
    }
}

// ------------------------------------------------------------------ one update

typedef struct {
    int64_t t0;            // manifest received
    int64_t verify_ms;     // rules 1-6 + size/hash check
    int64_t download_ms;
    int64_t bytes;
    const char *update_id; // NULL if unknown (malformed)
} run_t;

static void report(const run_t *r, const char *state, ota_reason_t reason, bool with_metrics)
{
    char metrics[160];
    if (with_metrics) {
        ota_metrics_json(metrics, sizeof(metrics), r->verify_ms, r->download_ms,
                         ota_now_ms() - r->t0, r->bytes);
    }
    mqtt_link_publish_status(state, reason == OTA_OK ? NULL : ota_reason_str(reason),
                             r->update_id, with_metrics ? metrics : NULL);
}

static void final(const run_t *r, const char *state, ota_reason_t reason)
{
    ESP_LOGW(TAG, "update %s: %s / %s (verify %" PRId64 " ms, download %" PRId64 " ms, %" PRId64
             " bytes, total %" PRId64 " ms)", r->update_id ? r->update_id : "?", state,
             reason == OTA_OK ? "-" : ota_reason_str(reason), r->verify_ms, r->download_ms,
             r->bytes, ota_now_ms() - r->t0);
    report(r, state, reason, true);
}

typedef enum { DL_OK, DL_TOO_BIG, DL_ERROR } dl_result_t;

// Streams the image into `part` while hashing it. Stops as soon as it is
// bigger than expected. *write_err is set if esp_ota_write refused the data
// (e.g. not an ESP image); the download still finishes so size and hash are
// checked first, as the contract orders them.
static dl_result_t download(const ota_manifest_t *m, esp_ota_handle_t ota, run_t *r,
                            psa_hash_operation_t *sha, esp_err_t *write_err)
{
    size_t ca_len, crt_len, key_len;
    esp_http_client_config_t cfg = {
        .url = m->url,
        .cert_pem = certs_ca(&ca_len),            // server cert checked, hostname check on
        .client_cert_pem = certs_device_crt(&crt_len),   // 8443 wants a client cert too
        .client_key_pem = certs_device_key(&key_len),
        .timeout_ms = HTTP_TIMEOUT_MS,
        .keep_alive_enable = false,
    };
    esp_http_client_handle_t http = esp_http_client_init(&cfg);
    if (http == NULL) {
        return DL_ERROR;
    }
    dl_result_t res = DL_ERROR;
    char *buf = malloc(CHUNK);
    esp_err_t err = buf ? esp_http_client_open(http, 0) : ESP_ERR_NO_MEM;
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "download: connect to %s failed: %s", m->url, esp_err_to_name(err));
        goto out;
    }
    int64_t content_length = esp_http_client_fetch_headers(http);
    int status = esp_http_client_get_status_code(http);
    if (status != 200) {
        ESP_LOGE(TAG, "download: HTTP %d from %s", status, m->url);
        goto out;
    }
    ESP_LOGI(TAG, "download: HTTP 200, content-length %" PRId64 ", expecting %" PRId64,
             content_length, m->size);
    while (true) {
        int n = esp_http_client_read(http, buf, CHUNK);
        if (n < 0) {
            ESP_LOGE(TAG, "download: read error after %" PRId64 " bytes", r->bytes);
            goto out;
        }
        if (n == 0) {
            if (!esp_http_client_is_complete_data_received(http) && content_length > 0 &&
                r->bytes < content_length) {
                ESP_LOGE(TAG, "download: connection closed after %" PRId64 " of %" PRId64 " bytes",
                         r->bytes, content_length);
                goto out;
            }
            break;
        }
        if (r->bytes + n > m->size) {   // contract: abort as soon as it exceeds size
            r->bytes += n;
            ESP_LOGW(TAG, "download: more than %" PRId64 " bytes, aborting", m->size);
            res = DL_TOO_BIG;
            goto out;
        }
        psa_hash_update(sha, (const uint8_t *)buf, n);
        if (*write_err == ESP_OK) {
            *write_err = esp_ota_write(ota, buf, n);
        }
        r->bytes += n;
    }
    res = DL_OK;
out:
    free(buf);
    esp_http_client_close(http);
    esp_http_client_cleanup(http);
    return res;
}

static void run_update(const char *json, int len)
{
    char peeked_id[128];
    run_t r = {.t0 = ota_now_ms()};
    if (ota_peek_update_id(json, len, peeked_id, sizeof(peeked_id))) {
        r.update_id = peeked_id;
    }

    // Rules 1-6 (no status before this, as in the simulator)
    size_t pub_len;
    ota_manifest_t m;
    ota_reason_t reason = ota_check_manifest(json, len, certs_signing_pub(&pub_len),
                                             devinfo_device_id(), devinfo_model(),
                                             devinfo_fw_version(), &m);
    r.verify_ms = ota_now_ms() - r.t0;
    if (reason != OTA_OK) {
        ESP_LOGW(TAG, "manifest check: %s (%" PRId64 " ms)", ota_reason_str(reason), r.verify_ms);
        final(&r, "rejected", reason);
        return;
    }
    r.update_id = m.update_id;
    ESP_LOGI(TAG, "manifest check: ok (%" PRId64 " ms): v%d -> v%" PRId64 ", %" PRId64 " bytes from %s",
             r.verify_ms, devinfo_fw_version(), m.version, m.size, m.url);

    // Download into the inactive slot, hashing while we go
    report(&r, "downloading", OTA_OK, false);
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    if (part == NULL || m.size > (int64_t)part->size) {
        ESP_LOGE(TAG, "no OTA slot for %" PRId64 " bytes (slot %s, %" PRIu32 " bytes)", m.size,
                 part ? part->label : "none", part ? part->size : 0);
        final(&r, "failed", OTA_R_DOWNLOAD_FAILED);
        goto done;
    }
    esp_ota_handle_t ota = 0;
    esp_err_t err = esp_ota_begin(part, OTA_WITH_SEQUENTIAL_WRITES, &ota);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "esp_ota_begin(%s): %s", part->label, esp_err_to_name(err));
        final(&r, "failed", OTA_R_DOWNLOAD_FAILED);
        goto done;
    }
    psa_hash_operation_t sha = PSA_HASH_OPERATION_INIT;
    psa_crypto_init();
    psa_hash_setup(&sha, PSA_ALG_SHA_256);
    esp_err_t write_err = ESP_OK;
    int64_t t_dl = ota_now_ms();
    dl_result_t dl = download(&m, ota, &r, &sha, &write_err);
    r.download_ms = ota_now_ms() - t_dl;
    ESP_LOGI(TAG, "download: %" PRId64 " bytes into %s in %" PRId64 " ms", r.bytes, part->label,
             r.download_ms);
    if (dl != DL_OK) {
        psa_hash_abort(&sha);
        esp_ota_abort(ota);
        final(&r, dl == DL_TOO_BIG ? "rejected" : "failed",
              dl == DL_TOO_BIG ? OTA_R_SIZE_MISMATCH : OTA_R_DOWNLOAD_FAILED);
        goto done;
    }

    // Rules 7-8: size, then hash
    report(&r, "verifying", OTA_OK, false);
    int64_t t_v = ota_now_ms();
    uint8_t digest[32];
    size_t dlen = 0;
    char hex[65];
    psa_hash_finish(&sha, digest, sizeof(digest), &dlen);
    for (int i = 0; i < 32; i++) {
        sprintf(hex + 2 * i, "%02x", digest[i]);
    }
    ota_reason_t bad = OTA_OK;
    if (r.bytes != m.size) {
        bad = OTA_R_SIZE_MISMATCH;
    } else if (strcmp(hex, m.sha256) != 0) {
        bad = OTA_R_HASH_MISMATCH;
    }
    r.verify_ms += ota_now_ms() - t_v;
    ESP_LOGI(TAG, "verify: size %s, sha256 %s (%" PRId64 " ms)", r.bytes == m.size ? "ok" : "WRONG",
             bad == OTA_R_HASH_MISMATCH ? "WRONG" : (bad == OTA_OK ? "ok" : "-"), ota_now_ms() - t_v);
    if (bad != OTA_OK) {
        esp_ota_abort(ota);
        final(&r, "rejected", bad);
        goto done;
    }
    if (write_err != ESP_OK) {   // genuine file, but not a valid ESP image for this slot
        ESP_LOGE(TAG, "install: esp_ota_write refused the image: %s", esp_err_to_name(write_err));
        esp_ota_abort(ota);
        final(&r, "failed", OTA_R_DOWNLOAD_FAILED);
        goto done;
    }

    // Install: finish the slot (validates the image), boot it next
    report(&r, "installing", OTA_OK, false);
    int64_t t_i = ota_now_ms();
    err = esp_ota_end(ota);
    if (err == ESP_OK) {
        err = esp_ota_set_boot_partition(part);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "install: %s", esp_err_to_name(err));
        final(&r, "failed", OTA_R_DOWNLOAD_FAILED);
        goto done;
    }
    ota_pending_t p = {
        .new_version = m.version,
        .prev_version = devinfo_fw_version(),
        .elapsed_ms = ota_now_ms() - r.t0,
        .verify_ms = r.verify_ms,
        .download_ms = r.download_ms,
        .bytes = r.bytes,
    };
    strlcpy(p.update_id, m.update_id, sizeof(p.update_id));
    ota_state_save(&p);
    ESP_LOGI(TAG, "install: v%" PRId64 " written to %s, boots next (%" PRId64 " ms)", m.version,
             part->label, ota_now_ms() - t_i);

    // Still the old firmware talking: fw_version is the old one, as in the simulator.
    final(&r, "rebooting", OTA_OK);
    mqtt_link_flush(3000);   // let "rebooting" reach the broker
    mqtt_link_stop();        // clean disconnect: the retained status stays "rebooting"
    ota_manifest_free(&m);
    ESP_LOGW(TAG, "restarting into v%" PRId64, p.new_version);
    vTaskDelay(pdMS_TO_TICKS(200));
    esp_restart();

done:
    ota_manifest_free(&m);
}

static void agent_task(void *arg)
{
    ota_msg_t msg;
    while (true) {
        if (xQueueReceive(s_queue, &msg, portMAX_DELAY) == pdTRUE) {
            ESP_LOGI(TAG, "manifest received (%d bytes)", msg.len);
            run_update(msg.json, msg.len);
            free(msg.json);
            ota_release();
        }
    }
}

esp_err_t ota_agent_init(void)
{
    s_boot_base_ms = ota_now_ms();
    s_queue = xQueueCreate(1, sizeof(ota_msg_t));
    if (s_queue == NULL || xTaskCreate(agent_task, "ota_agent", AGENT_STACK, NULL, 5, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    // An image that still has to pass its self-test must not be replaced by
    // another update first (it would overwrite the slot we roll back to).
    const esp_partition_t *running = esp_ota_get_running_partition();
    esp_ota_img_states_t st;
    if (esp_ota_get_state_partition(running, &st) == ESP_OK && st == ESP_OTA_IMG_PENDING_VERIFY) {
        ota_try_claim();   // released by selftest_run() once the image is valid
    }
    mqtt_link_on_ota(on_manifest);
    return ESP_OK;
}
