// mqtt_link: mutual-TLS MQTT, see include/mqtt_link.h.
#include "mqtt_link.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_tls.h"
#include "mbedtls/x509_crt.h"
#include "mqtt_client.h"

#include "certs.h"
#include "devinfo.h"

#define KEEPALIVE_S      15
#define BACKOFF_FIRST_MS 1000
#define BACKOFF_MAX_MS   30000

static const char *TAG = "mqtt";

static esp_mqtt_client_handle_t s_client;
static volatile bool s_connected;
static volatile bool s_stopping;
static esp_timer_handle_t s_retry_timer;
static uint32_t s_backoff_ms = BACKOFF_FIRST_MS;
static uint32_t s_seq;
static mqtt_link_ota_cb_t s_ota_cb;

static char s_uri[96];
static char s_topic_status[48];
static char s_topic_telemetry[48];
static char s_topic_ota[48];
static char s_will[64];

// Reassembly of a fragmented message on the ota topic (MQTT task only).
static char *s_rx_buf;
static int s_rx_total;
static bool s_rx_skip;   // true while dropping the rest of an unwanted message

static int64_t uptime_ms(void) { return esp_timer_get_time() / 1000; }

// ------------------------------------------------------------------ JSON

static char *status_json(const char *state, const char *reason, const char *update_id,
                         const char *metrics_json)
{
    cJSON *o = cJSON_CreateObject();
    if (o == NULL) {
        return NULL;
    }
    cJSON_AddStringToObject(o, "id", devinfo_device_id());
    cJSON_AddNumberToObject(o, "fw_version", devinfo_fw_version());
    cJSON_AddStringToObject(o, "state", state);
    cJSON_AddItemToObject(o, "reason", reason ? cJSON_CreateString(reason) : cJSON_CreateNull());
    cJSON_AddItemToObject(o, "update_id", update_id ? cJSON_CreateString(update_id) : cJSON_CreateNull());
    cJSON_AddNumberToObject(o, "uptime_ms", (double)uptime_ms());
    cJSON *metrics = metrics_json ? cJSON_Parse(metrics_json) : NULL;
    if (metrics_json && (metrics == NULL || !cJSON_IsObject(metrics))) {
        ESP_LOGW(TAG, "metrics is not a JSON object, sending null");
        cJSON_Delete(metrics);
        metrics = NULL;
    }
    cJSON_AddItemToObject(o, "metrics", metrics ? metrics : cJSON_CreateNull());
    char *txt = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    return txt;
}

// ------------------------------------------------------------------ public API

bool mqtt_link_is_connected(void) { return s_connected; }

void mqtt_link_on_ota(mqtt_link_ota_cb_t cb) { s_ota_cb = cb; }

esp_err_t mqtt_link_flush(int timeout_ms)
{
    if (s_client == NULL) {
        return ESP_ERR_INVALID_STATE;
    }
    for (int waited = 0; waited < timeout_ms; waited += 50) {
        if (s_connected && esp_mqtt_client_get_outbox_size(s_client) == 0) {
            return ESP_OK;
        }
        vTaskDelay(pdMS_TO_TICKS(50));
    }
    ESP_LOGW(TAG, "flush: %d bytes still queued after %d ms",
             esp_mqtt_client_get_outbox_size(s_client), timeout_ms);
    return ESP_ERR_TIMEOUT;
}

void mqtt_link_stop(void)
{
    if (s_client == NULL) {
        return;
    }
    s_stopping = true;
    esp_timer_stop(s_retry_timer);
    esp_mqtt_client_disconnect(s_client);
    esp_mqtt_client_stop(s_client);
    s_connected = false;
    ESP_LOGI(TAG, "stopped (clean disconnect)");
}

esp_err_t mqtt_link_publish_status(const char *state, const char *reason,
                                   const char *update_id, const char *metrics_json)
{
    if (s_client == NULL || state == NULL) {
        return ESP_ERR_INVALID_STATE;
    }
    char *txt = status_json(state, reason, update_id, metrics_json);
    if (txt == NULL) {
        return ESP_ERR_NO_MEM;
    }
    // enqueue = never blocks; QoS1 stays in the outbox until the broker acks it.
    int id = esp_mqtt_client_enqueue(s_client, s_topic_status, txt, 0, 1, 1, true);
    ESP_LOGI(TAG, "status %s%s%s", state, reason ? " / " : "", reason ? reason : "");
    cJSON_free(txt);
    return id < 0 ? ESP_FAIL : ESP_OK;
}

esp_err_t mqtt_link_publish_telemetry(float temp_c)
{
    if (!s_connected) {
        return ESP_ERR_INVALID_STATE;
    }
    cJSON *o = cJSON_CreateObject();
    if (o == NULL) {
        return ESP_ERR_NO_MEM;
    }
    uint32_t seq = s_seq + 1;
    cJSON_AddStringToObject(o, "id", devinfo_device_id());
    cJSON_AddNumberToObject(o, "seq", seq);
    cJSON_AddNumberToObject(o, "uptime_ms", (double)uptime_ms());
    cJSON_AddNumberToObject(o, "temp_c", round(temp_c * 100.0) / 100.0);
    cJSON_AddNumberToObject(o, "fw_version", devinfo_fw_version());
    char *txt = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    if (txt == NULL) {
        return ESP_ERR_NO_MEM;
    }
    // QoS0, not retained. store=true is needed for enqueue to keep a QoS0 message.
    int id = esp_mqtt_client_enqueue(s_client, s_topic_telemetry, txt, 0, 0, 0, true);
    cJSON_free(txt);
    if (id < 0) {
        return ESP_FAIL;
    }
    s_seq = seq;
    return ESP_OK;
}

// ------------------------------------------------------------------ errors

static void log_error(const esp_mqtt_error_codes_t *e)
{
    if (e == NULL) {
        return;
    }
    if (e->error_type == MQTT_ERROR_TYPE_TCP_TRANSPORT) {
        if (e->esp_tls_cert_verify_flags) {
            char info[160];
            mbedtls_x509_crt_verify_info(info, sizeof(info), "", (uint32_t)e->esp_tls_cert_verify_flags);
            for (char *p = info; *p; p++) {   // one log line
                if (*p == '\n') {
                    *p = ' ';
                }
            }
            ESP_LOGE(TAG, "TLS: broker certificate verify failed (flags 0x%x): %s",
                     e->esp_tls_cert_verify_flags, info);
        } else if (e->esp_tls_last_esp_err == ESP_ERR_MBEDTLS_SSL_HANDSHAKE_FAILED) {
            // esp-tls keeps the mbedTLS code without its minus sign.
            int code = abs(e->esp_tls_stack_err);
            if (code == 0x7780) {   // MBEDTLS_ERR_SSL_FATAL_ALERT_MESSAGE
                ESP_LOGE(TAG, "TLS: handshake failed, the broker sent a fatal alert (mbedtls -0x7780): "
                         "it rejected our certificate (revoked, expired or not from its CA)");
            } else {
                ESP_LOGE(TAG, "TLS: handshake failed (mbedtls -0x%04x)", code);
            }
        } else if (e->esp_tls_last_esp_err) {
            ESP_LOGE(TAG, "TLS/transport error %s (mbedtls -0x%04x, errno %d)",
                     esp_err_to_name(e->esp_tls_last_esp_err), abs(e->esp_tls_stack_err),
                     e->esp_transport_sock_errno);
        } else if (e->esp_transport_sock_errno) {
            ESP_LOGE(TAG, "socket error: %s (errno %d)", strerror(e->esp_transport_sock_errno),
                     e->esp_transport_sock_errno);
        }
    } else if (e->error_type == MQTT_ERROR_TYPE_CONNECTION_REFUSED) {
        ESP_LOGE(TAG, "broker refused the connection (CONNACK code %d)", e->connect_return_code);
    } else {
        ESP_LOGE(TAG, "MQTT error type %d", e->error_type);
    }
}

// ------------------------------------------------------------------ reconnect with backoff

static void retry_cb(void *arg)
{
    ESP_LOGI(TAG, "reconnecting to %s", s_uri);
    esp_mqtt_client_reconnect(s_client);
}

static void schedule_retry(void)
{
    if (esp_timer_is_active(s_retry_timer)) {
        return;
    }
    ESP_LOGW(TAG, "retrying in %" PRIu32 " s", s_backoff_ms / 1000);
    esp_timer_start_once(s_retry_timer, (uint64_t)s_backoff_ms * 1000);
    s_backoff_ms = s_backoff_ms * 2 > BACKOFF_MAX_MS ? BACKOFF_MAX_MS : s_backoff_ms * 2;
}

// ------------------------------------------------------------------ incoming ota messages

static void rx_reset(void)
{
    free(s_rx_buf);
    s_rx_buf = NULL;
    s_rx_total = 0;
    s_rx_skip = false;
}

static void on_data(const esp_mqtt_event_t *ev)
{
    if (ev->current_data_offset == 0) {
        // First (or only) fragment: it carries the topic and the total length.
        rx_reset();
        bool is_ota = ev->topic_len == (int)strlen(s_topic_ota) &&
                      memcmp(ev->topic, s_topic_ota, ev->topic_len) == 0;
        if (!is_ota) {
            ESP_LOGW(TAG, "ignoring message on %.*s", ev->topic_len, ev->topic);
            s_rx_skip = true;
        } else if (ev->total_data_len > MQTT_LINK_MAX_OTA_BYTES) {
            ESP_LOGW(TAG, "dropping %d-byte ota message (limit %d)", ev->total_data_len,
                     MQTT_LINK_MAX_OTA_BYTES);
            s_rx_skip = true;
        } else {
            s_rx_total = ev->total_data_len;
            s_rx_buf = malloc(s_rx_total + 1);
            if (s_rx_buf == NULL) {
                ESP_LOGE(TAG, "no memory for ota message");
                s_rx_skip = true;
            }
        }
    }
    if (s_rx_skip || s_rx_buf == NULL) {
        if (ev->current_data_offset + ev->data_len >= ev->total_data_len) {
            rx_reset();
        }
        return;
    }
    if (ev->current_data_offset + ev->data_len > s_rx_total) {   // cannot happen, be safe
        ESP_LOGE(TAG, "ota fragment out of range");
        rx_reset();
        return;
    }
    memcpy(s_rx_buf + ev->current_data_offset, ev->data, ev->data_len);
    if (ev->current_data_offset + ev->data_len == s_rx_total) {
        s_rx_buf[s_rx_total] = '\0';
        ESP_LOGI(TAG, "ota message, %d bytes", s_rx_total);
        if (s_ota_cb) {
            s_ota_cb(s_rx_buf, s_rx_total);
        }
        rx_reset();
    }
}

// ------------------------------------------------------------------ events (MQTT task)

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    esp_mqtt_event_handle_t ev = data;
    switch ((esp_mqtt_event_id_t)id) {
    case MQTT_EVENT_BEFORE_CONNECT:
        ESP_LOGI(TAG, "connecting to %s as %s", s_uri, devinfo_device_id());
        break;
    case MQTT_EVENT_CONNECTED: {
        s_connected = true;
        s_backoff_ms = BACKOFF_FIRST_MS;
        ESP_LOGI(TAG, "connected (mutual TLS)");
        // Contract: "online" first (retained, replaces the last-will's "offline"), then subscribe.
        char *txt = status_json("online", NULL, NULL, NULL);
        if (txt) {
            esp_mqtt_client_publish(s_client, s_topic_status, txt, 0, 1, 1);
            cJSON_free(txt);
        }
        esp_mqtt_client_subscribe(s_client, s_topic_ota, 1);
        break;
    }
    case MQTT_EVENT_SUBSCRIBED:
        ESP_LOGI(TAG, "subscribed to %s", s_topic_ota);
        break;
    case MQTT_EVENT_DISCONNECTED:
        if (s_connected) {
            ESP_LOGW(TAG, "disconnected");
        }
        s_connected = false;
        rx_reset();
        if (!s_stopping) {
            schedule_retry();
        }
        break;
    case MQTT_EVENT_ERROR:
        log_error(ev->error_handle);
        break;
    case MQTT_EVENT_DATA:
        on_data(ev);
        break;
    default:
        break;
    }
}

// ------------------------------------------------------------------ start

esp_err_t mqtt_link_start(void)
{
    if (s_client) {
        return ESP_ERR_INVALID_STATE;
    }
    const char *id = devinfo_device_id();
    snprintf(s_uri, sizeof(s_uri), "mqtts://%s:%d", devinfo_broker_host(), devinfo_broker_port());
    snprintf(s_topic_status, sizeof(s_topic_status), "devices/%s/status", id);
    snprintf(s_topic_telemetry, sizeof(s_topic_telemetry), "devices/%s/telemetry", id);
    snprintf(s_topic_ota, sizeof(s_topic_ota), "devices/%s/ota", id);
    snprintf(s_will, sizeof(s_will), "{\"id\":\"%s\",\"state\":\"offline\"}", id);

    size_t ca_len, crt_len, key_len;
    const char *ca = certs_ca(&ca_len);
    const char *crt = certs_device_crt(&crt_len);
    const char *key = certs_device_key(&key_len);

    const esp_mqtt_client_config_t cfg = {
        .broker = {
            .address.uri = s_uri,
            // Broker cert must chain to our CA and its SAN must match the host
            // (IP addresses included). No skip_cert_common_name_check.
            .verification = {.certificate = ca, .certificate_len = ca_len},
        },
        .credentials = {
            .client_id = id,
            .authentication = {
                .certificate = crt, .certificate_len = crt_len,
                .key = key, .key_len = key_len,
            },
        },
        .session = {
            .keepalive = KEEPALIVE_S,
            .last_will = {.topic = s_topic_status, .msg = s_will, .qos = 1, .retain = 1},
        },
        // We reconnect ourselves with a growing delay (retry_cb).
        .network = {.disable_auto_reconnect = true},
    };

    const esp_timer_create_args_t targs = {.callback = retry_cb, .name = "mqtt_retry"};
    ESP_ERROR_CHECK(esp_timer_create(&targs, &s_retry_timer));

    s_client = esp_mqtt_client_init(&cfg);
    if (s_client == NULL) {
        ESP_LOGE(TAG, "esp_mqtt_client_init failed");
        return ESP_FAIL;
    }
    esp_mqtt_client_register_event(s_client, ESP_EVENT_ANY_ID, on_event, NULL);
    return esp_mqtt_client_start(s_client);
}
