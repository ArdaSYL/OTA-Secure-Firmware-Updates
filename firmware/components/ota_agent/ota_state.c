// ota_state: NVS namespace "ota", see ota_state.h.
#include "ota_state.h"

#include <string.h>
#include "esp_log.h"
#include "nvs.h"

static const char *TAG = "ota_state";
#define NS "ota"

esp_err_t ota_state_save(const ota_pending_t *p)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NS, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_str(h, "update_id", p->update_id);
    if (err == ESP_OK) err = nvs_set_i64(h, "new_ver", p->new_version);
    if (err == ESP_OK) err = nvs_set_i64(h, "prev_ver", p->prev_version);
    if (err == ESP_OK) err = nvs_set_i64(h, "elapsed_ms", p->elapsed_ms);
    if (err == ESP_OK) err = nvs_set_i64(h, "verify_ms", p->verify_ms);
    if (err == ESP_OK) err = nvs_set_i64(h, "download_ms", p->download_ms);
    if (err == ESP_OK) err = nvs_set_i64(h, "bytes", p->bytes);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "saving the pending update failed: %s", esp_err_to_name(err));
    }
    return err;
}

bool ota_state_load(ota_pending_t *p)
{
    memset(p, 0, sizeof(*p));
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READONLY, &h) != ESP_OK) {
        return false;   // namespace does not exist yet
    }
    size_t len = sizeof(p->update_id);
    bool ok = nvs_get_str(h, "update_id", p->update_id, &len) == ESP_OK &&
              nvs_get_i64(h, "new_ver", &p->new_version) == ESP_OK &&
              nvs_get_i64(h, "prev_ver", &p->prev_version) == ESP_OK &&
              nvs_get_i64(h, "elapsed_ms", &p->elapsed_ms) == ESP_OK;
    nvs_get_i64(h, "verify_ms", &p->verify_ms);
    nvs_get_i64(h, "download_ms", &p->download_ms);
    nvs_get_i64(h, "bytes", &p->bytes);
    nvs_close(h);
    return ok;
}

void ota_state_clear(void)
{
    nvs_handle_t h;
    if (nvs_open(NS, NVS_READWRITE, &h) == ESP_OK) {
        nvs_erase_all(h);
        nvs_commit(h);
        nvs_close(h);
    }
}
