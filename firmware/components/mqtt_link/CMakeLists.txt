# esp-mqtt and cJSON come from idf_component.yml (component registry).
idf_component_register(SRCS "mqtt_link.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES certs devinfo esp_timer mbedtls esp-tls)
