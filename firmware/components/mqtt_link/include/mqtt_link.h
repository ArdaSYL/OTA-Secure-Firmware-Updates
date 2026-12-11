// mqtt_link: MQTT over mutual TLS to the broker (docs/contract.md sections 5-7).
//
//   URI        mqtts://<broker host>:<broker port>   (devinfo)
//   client id  the device id; our cert's CN is the MQTT username on the broker
//   TLS        broker checked against the embedded ca.crt, hostname check ON
//              (the server cert's SAN has 192.168.137.1, 10.0.2.2, 127.0.0.1);
//              we present the embedded device.crt / device.key
//   last will  devices/<id>/status  {"id":"<id>","state":"offline"}  QoS1 retained
//   on connect status "online" (QoS1 retained), then subscribe devices/<id>/ota QoS1
//   reconnect  1, 2, 4, ... 30 s backoff
//
// The publish functions never block: they queue the message for the MQTT task.
#pragma once

#include <stdbool.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

// Largest manifest we accept on devices/<id>/ota; bigger ones are dropped.
#define MQTT_LINK_MAX_OTA_BYTES 2048

typedef void (*mqtt_link_ota_cb_t)(const char *json, int len);

// Start connecting (needs the network up, or it keeps retrying until it is).
esp_err_t mqtt_link_start(void);

bool mqtt_link_is_connected(void);

// Status JSON (contract section 7), QoS1 retained. reason / update_id may be NULL
// (sent as null); metrics_json is a JSON object as text, or NULL.
esp_err_t mqtt_link_publish_status(const char *state, const char *reason,
                                   const char *update_id, const char *metrics_json);

// Telemetry JSON (contract section 6), QoS0 not retained. Increments seq.
esp_err_t mqtt_link_publish_telemetry(float temp_c);

// Called with a whole manifest (reassembled if it came in fragments,
// NUL-terminated, len excludes the NUL). Runs in the MQTT task: keep it short
// and hand real work to another task (M3).
void mqtt_link_on_ota(mqtt_link_ota_cb_t cb);

// Wait until every queued message has been sent (QoS1: acked), at most
// timeout_ms. ESP_OK if the outbox is empty, else ESP_ERR_TIMEOUT.
esp_err_t mqtt_link_flush(int timeout_ms);

// Clean disconnect, no reconnect (before esp_restart). A clean disconnect does
// not fire the last will, so the retained status stays what we sent last.
void mqtt_link_stop(void);

#ifdef __cplusplus
}
#endif
