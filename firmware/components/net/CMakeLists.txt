idf_component_register(SRCS "net.c"
                       INCLUDE_DIRS "include"
                       REQUIRES esp_netif esp_event
                       PRIV_REQUIRES devinfo esp_eth esp_wifi)
