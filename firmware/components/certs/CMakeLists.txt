# Embeds firmware/certs/<device id>/ (written by tools/provision.sh) into the app.
#
# The device id is the Kconfig value, unless tools/build_overrides.py set
# OTA_OVR_DEVICE_ID (env var or secrets.ini); that script also forces CMake to
# re-run when the id changes, so the certificates always match the id.

set(fw_dir "${CMAKE_CURRENT_LIST_DIR}/../..")
include("${CMAKE_CURRENT_LIST_DIR}/../devinfo/generated/ota_overrides.cmake" OPTIONAL)
if(OTA_OVR_DEVICE_ID)
    set(dev_id "${OTA_OVR_DEVICE_ID}")
else()
    set(dev_id "${CONFIG_OTA_DEVICE_ID}")
endif()
set(cert_dir "${fw_dir}/certs/${dev_id}")
set(cert_files "${cert_dir}/ca.crt" "${cert_dir}/device.crt" "${cert_dir}/device.key" "${cert_dir}/signing_pub.pem")

# CONFIG_* values only exist in the second (real) pass, not in early expansion.
if(NOT CMAKE_BUILD_EARLY_EXPANSION)
    foreach(f ${cert_files})
        if(NOT EXISTS "${f}")
            message(FATAL_ERROR "Missing ${f}\nRun: firmware/tools/provision.sh ${dev_id}")
        endif()
    endforeach()
    message(STATUS "certs: embedding firmware/certs/${dev_id}/")   # shown by idf.py; PlatformIO hides it
endif()

idf_component_register(SRCS "certs.c"
                       INCLUDE_DIRS "include"
                       EMBED_TXTFILES ${cert_files})
