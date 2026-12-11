# Secure OTA agent (M3). manifest_verify.c is pure logic and is also built on
# its own by the unit tests in firmware/test/.
idf_component_register(SRCS "manifest_verify.c" "ota_agent.c" "ota_state.c" "selftest.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES certs devinfo mqtt_link net sensor
                                     app_update esp_http_client esp_partition esp_timer
                                     mbedtls nvs_flash)
