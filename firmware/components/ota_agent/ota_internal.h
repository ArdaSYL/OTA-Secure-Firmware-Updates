// Shared between ota_agent.c and selftest.c (private).
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// One update at a time: an update, or a self-test of a new image, holds the claim.
bool ota_try_claim(void);
void ota_release(void);

int64_t ota_now_ms(void);   // ms, monotonic (NOT reset by esp_restart in QEMU)

// ms since this boot's baseline, taken in ota_agent_init(). Used for the 60 s
// self-test window and for total_ms across the reboot. esp_timer is not
// reset by esp_restart() in QEMU, so ota_now_ms() alone would count the
// previous boot twice there.
int64_t ota_boot_ms(void);

// {"verify_ms":..,"download_ms":..,"total_ms":..,"bytes":..} into buf.
void ota_metrics_json(char *buf, size_t len, int64_t verify_ms, int64_t download_ms,
                      int64_t total_ms, int64_t bytes);
