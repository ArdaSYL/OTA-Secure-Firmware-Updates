// ota_state: the update in progress, kept in NVS across the reboot (private).
#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

typedef struct {
    char update_id[128];
    int64_t new_version;    // version being installed
    int64_t prev_version;   // version that installed it (where a rollback lands)
    int64_t elapsed_ms;     // manifest received -> last reboot (no wall clock on the device)
    int64_t verify_ms;
    int64_t download_ms;
    int64_t bytes;
} ota_pending_t;

esp_err_t ota_state_save(const ota_pending_t *p);
bool ota_state_load(ota_pending_t *p);   // false if there is no pending update
void ota_state_clear(void);
