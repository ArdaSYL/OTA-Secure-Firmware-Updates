// ota_agent: the secure OTA agent (contract sections 8-11, simulator/README.md).
//
//   manifest (MQTT task) -> copied into a queue -> ota_agent task:
//     check rules 1-6 -> downloading -> verifying -> installing -> rebooting
//   next boot, selftest_run():
//     image "pending verify" -> self-test within 60 s -> updated, or roll back
//     back on the old image after a rollback -> rolled_back (selftest_failed)
#pragma once

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

// Creates the agent task and registers the MQTT callback. Call BEFORE
// mqtt_link_start(), so no manifest is missed.
esp_err_t ota_agent_init(void);

// Boot logic after an update. Call after net_connect(), mqtt_link_start() and
// sensor_init(). Does not block: the self-test runs in its own task.
void selftest_run(void);

#ifdef __cplusplus
}
#endif
