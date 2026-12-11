# The code under test is compiled straight from the firmware component; the
# vectors come from components/test_vectors (docs/test-vectors/, not copied).
idf_component_register(SRCS "test_main.c" "../../components/ota_agent/manifest_verify.c"
                       INCLUDE_DIRS "." "../../components/ota_agent/include"
                       PRIV_REQUIRES unity mbedtls test_vectors)
