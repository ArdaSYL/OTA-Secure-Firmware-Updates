# The files of docs/test-vectors/, embedded here and not in main/: PlatformIO
# builds main/ as project source and only embeds files for components.
# "firmware.bin" would clash with PlatformIO's own output file of that name,
# so the two images are embedded from renamed copies in generated/
# (gitignored; PlatformIO only embeds files from inside the project).
set(tv "../../../../docs/test-vectors")
foreach(f firmware firmware_tampered)
    configure_file("${CMAKE_CURRENT_LIST_DIR}/${tv}/${f}.bin"
                   "${CMAKE_CURRENT_LIST_DIR}/generated/tv_${f}.bin" COPYONLY)
endforeach()
idf_component_register(SRCS "test_vectors.c"
                       EMBED_TXTFILES "${tv}/expected.json"
                                      "${tv}/test_signing_pub.pem"
                                      "${tv}/signing_string_valid.txt"
                                      "${tv}/manifest_valid.json"
                                      "${tv}/manifest_bad_sig.json"
                                      "${tv}/manifest_tampered_field.json"
                                      "${tv}/manifest_wrong_model.json"
                                      "${tv}/manifest_wrong_target.json"
                                      "${tv}/manifest_downgrade.json"
                       EMBED_FILES "generated/tv_firmware.bin" "generated/tv_firmware_tampered.bin")
