idf_component_register(SRCS "sensor.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES esp_driver_tsens esp_hw_support log)
