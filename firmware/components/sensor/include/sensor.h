// sensor: chip temperature.
//   real board: the ESP32-S3 internal temperature sensor (temperature_sensor driver)
//   QEMU (CONFIG_OTA_SENSOR_SIMULATED): QEMU has no temperature sensor, so this
//   returns 22.0 C plus a small random variation.
#pragma once

#include <stdbool.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t sensor_init(void);
esp_err_t sensor_read_celsius(float *out);
bool sensor_is_simulated(void);

#ifdef __cplusplus
}
#endif
