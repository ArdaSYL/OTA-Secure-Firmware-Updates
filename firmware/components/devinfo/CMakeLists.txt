set(priv_inc "")
# generated/ota_overrides.h is written by tools/build_overrides.py (gitignored).
if(EXISTS "${CMAKE_CURRENT_LIST_DIR}/generated")
    list(APPEND priv_inc "generated")
endif()

idf_component_register(SRCS "devinfo.c"
                       INCLUDE_DIRS "include"
                       PRIV_INCLUDE_DIRS ${priv_inc}
                       PRIV_REQUIRES app_update esp_partition spi_flash esp_hw_support)
