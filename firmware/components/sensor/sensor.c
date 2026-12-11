// sensor: see include/sensor.h.
#include "sensor.h"

#include "sdkconfig.h"
#include "soc/soc_caps.h"
#include "esp_log.h"
#include "esp_random.h"

// Use the real sensor only when it is wanted and the chip has one.
#if !CONFIG_OTA_SENSOR_SIMULATED && SOC_TEMP_SENSOR_SUPPORTED
#define USE_REAL_SENSOR 1
#include "driver/temperature_sensor.h"
static temperature_sensor_handle_t s_tsens;
#else
#define USE_REAL_SENSOR 0
#endif

static const char *TAG = "sensor";

bool sensor_is_simulated(void) { return !USE_REAL_SENSOR; }

esp_err_t sensor_init(void)
{
#if USE_REAL_SENSOR
    // -10..80 C is the range with the best accuracy for room/board temperature.
    temperature_sensor_config_t cfg = TEMPERATURE_SENSOR_CONFIG_DEFAULT(-10, 80);
    esp_err_t err = temperature_sensor_install(&cfg, &s_tsens);
    if (err == ESP_OK) {
        err = temperature_sensor_enable(s_tsens);
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "temperature sensor init failed: %s", esp_err_to_name(err));
        return err;
    }
    ESP_LOGI(TAG, "internal temperature sensor ready");
#else
    ESP_LOGI(TAG, "simulated temperature sensor (22.0 C +/- 0.5)");
#endif
    return ESP_OK;
}

esp_err_t sensor_read_celsius(float *out)
{
#if USE_REAL_SENSOR
    return temperature_sensor_get_celsius(s_tsens, out);
#else
    // 22.0 C plus a uniform variation in [-0.5, +0.5]
    *out = 22.0f + ((int)(esp_random() % 1001) - 500) / 1000.0f;
    return ESP_OK;
#endif
}
