idf_component_register(SRCS "app_main.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES devinfo net sensor mqtt_link ota_agent nvs_flash esp_netif esp_event esp_timer)
