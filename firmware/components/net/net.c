// net: Wi-Fi station (real board) or emulated open_eth Ethernet (QEMU). See include/net.h.
#include "net.h"

#include <stdio.h>
#include <string.h>
#include "sdkconfig.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "devinfo.h"

#if CONFIG_OTA_NET_OPENETH
#include "esp_eth.h"
#include "esp_eth_mac_openeth.h"
#else
#include "esp_wifi.h"
#endif

#define NET_ATTEMPTS 2
#define GOT_IP_BIT BIT0

// Return the error code from the calling function if x fails.
#define TRY(x) do { esp_err_t err_ = (x); if (err_ != ESP_OK) return err_; } while (0)

static const char *TAG = "net";
static EventGroupHandle_t s_events;
static esp_netif_t *s_netif;

static void on_got_ip(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    ip_event_got_ip_t *ev = (ip_event_got_ip_t *)data;
    ESP_LOGI(TAG, "got IP " IPSTR " (gateway " IPSTR ")",
             IP2STR(&ev->ip_info.ip), IP2STR(&ev->ip_info.gw));
    xEventGroupSetBits(s_events, GOT_IP_BIT);
}

#if CONFIG_OTA_NET_OPENETH

static esp_eth_handle_t s_eth;

static void on_eth_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == ETHERNET_EVENT_CONNECTED) {
        ESP_LOGI(TAG, "ethernet link up");
    } else if (id == ETHERNET_EVENT_DISCONNECTED) {
        ESP_LOGW(TAG, "ethernet link down");
        xEventGroupClearBits(s_events, GOT_IP_BIT);
    }
}

static esp_err_t start_interface(void)
{
    eth_mac_config_t mac_cfg = ETH_MAC_DEFAULT_CONFIG();
    eth_phy_config_t phy_cfg = ETH_PHY_DEFAULT_CONFIG();
    phy_cfg.autonego_timeout_ms = 100;   // emulated PHY answers at once
    phy_cfg.reset_gpio_num = -1;         // no reset pin in QEMU

    esp_eth_mac_t *mac = esp_eth_mac_new_openeth(&mac_cfg);
    esp_eth_phy_t *phy = esp_eth_phy_new_generic(&phy_cfg);
    if (mac == NULL || phy == NULL) {
        ESP_LOGE(TAG, "open_eth driver not available (running on real hardware?)");
        return ESP_FAIL;
    }
    esp_eth_config_t cfg = ETH_DEFAULT_CONFIG(mac, phy);
    TRY(esp_eth_driver_install(&cfg, &s_eth));

    esp_netif_config_t netif_cfg = ESP_NETIF_DEFAULT_ETH();
    s_netif = esp_netif_new(&netif_cfg);
    TRY(esp_netif_attach(s_netif, esp_eth_new_netif_glue(s_eth)));

    TRY(esp_event_handler_register(ETH_EVENT, ESP_EVENT_ANY_ID, on_eth_event, NULL));
    TRY(esp_event_handler_register(IP_EVENT, IP_EVENT_ETH_GOT_IP, on_got_ip, NULL));
    ESP_LOGI(TAG, "starting emulated ethernet (open_eth)");
    return esp_eth_start(s_eth);
}

static void restart_interface(void)
{
    esp_eth_stop(s_eth);
    esp_eth_start(s_eth);
}

const char *net_kind(void) { return "ethernet (open_eth)"; }

#else // Wi-Fi station

static void on_wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (id == WIFI_EVENT_STA_DISCONNECTED) {
        wifi_event_sta_disconnected_t *ev = (wifi_event_sta_disconnected_t *)data;
        xEventGroupClearBits(s_events, GOT_IP_BIT);
        ESP_LOGW(TAG, "wi-fi disconnected (reason %d), reconnecting", ev->reason);
        vTaskDelay(pdMS_TO_TICKS(1000));   // do not hammer the access point
        esp_wifi_connect();
    }
}

static esp_err_t start_interface(void)
{
    const char *ssid = devinfo_wifi_ssid();
    const char *pass = devinfo_wifi_pass();
    if (ssid[0] == '\0') {
        ESP_LOGE(TAG, "no Wi-Fi SSID: set it in firmware/secrets.ini (see firmware/README.md)");
        return ESP_ERR_INVALID_STATE;
    }

    s_netif = esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    TRY(esp_wifi_init(&init));
    TRY(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, on_wifi_event, NULL));
    TRY(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_got_ip, NULL));

    wifi_config_t cfg = {0};
    strlcpy((char *)cfg.sta.ssid, ssid, sizeof(cfg.sta.ssid));
    strlcpy((char *)cfg.sta.password, pass, sizeof(cfg.sta.password));
    cfg.sta.threshold.authmode = pass[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    TRY(esp_wifi_set_mode(WIFI_MODE_STA));
    TRY(esp_wifi_set_config(WIFI_IF_STA, &cfg));
    ESP_LOGI(TAG, "connecting to Wi-Fi \"%s\"", ssid);   // never log the password
    return esp_wifi_start();
}

static void restart_interface(void)
{
    esp_wifi_disconnect();   // the disconnect handler reconnects
}

const char *net_kind(void) { return "wifi"; }

#endif

esp_err_t net_connect(void)
{
    if (s_events == NULL) {
        s_events = xEventGroupCreate();
    }
    esp_err_t err = start_interface();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "network start failed: %s", esp_err_to_name(err));
        return err;
    }
    for (int attempt = 1; attempt <= NET_ATTEMPTS; attempt++) {
        EventBits_t bits = xEventGroupWaitBits(s_events, GOT_IP_BIT, pdFALSE, pdTRUE,
                                               pdMS_TO_TICKS(CONFIG_OTA_NET_TIMEOUT_S * 1000));
        if (bits & GOT_IP_BIT) {
            return ESP_OK;
        }
        ESP_LOGW(TAG, "no IP after %d s (attempt %d/%d)", CONFIG_OTA_NET_TIMEOUT_S, attempt, NET_ATTEMPTS);
        if (attempt < NET_ATTEMPTS) {
            restart_interface();
        }
    }
    ESP_LOGW(TAG, "continuing without network; still trying in the background");
    return ESP_ERR_TIMEOUT;
}

bool net_is_up(void)
{
    return s_events && (xEventGroupGetBits(s_events) & GOT_IP_BIT);
}

void net_ip_str(char *buf, size_t len)
{
    esp_netif_ip_info_t ip = {0};
    if (s_netif) {
        esp_netif_get_ip_info(s_netif, &ip);
    }
    snprintf(buf, len, IPSTR, IP2STR(&ip.ip));
}
