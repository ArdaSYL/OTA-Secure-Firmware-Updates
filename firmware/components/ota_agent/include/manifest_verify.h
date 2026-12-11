// manifest_verify: OTA manifest rules 1-6 of docs/contract.md section 9.
// Pure logic (cJSON + mbedTLS/PSA, no networking, no FreeRTOS), so it is
// unit-tested on its own against docs/test-vectors/ (firmware/test/).
// Mirrors otacommon/check.py + otacommon/models.py exactly.
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Reasons, in contract order. OTA_OK means "accepted".
typedef enum {
    OTA_OK = 0,
    OTA_R_MALFORMED,
    OTA_R_BAD_SIGNATURE,
    OTA_R_BAD_MODEL,
    OTA_R_WRONG_TARGET,
    OTA_R_DOWNGRADE,
    OTA_R_SIZE_MISMATCH,
    OTA_R_HASH_MISMATCH,
    OTA_R_DOWNLOAD_FAILED,
    OTA_R_SELFTEST_FAILED,
} ota_reason_t;

// Contract string of a reason ("malformed", ...); NULL for OTA_OK.
const char *ota_reason_str(ota_reason_t r);

// A parsed manifest. Strings are heap copies: release with ota_manifest_free().
typedef struct {
    int64_t v;
    char *update_id;
    char *device_model;
    char *target;
    int64_t version;
    char *url;
    int64_t size;
    char *sha256;   // 64 lowercase hex characters
    char *sig;      // base64 of a DER ECDSA P-256 signature (checked later)
} ota_manifest_t;

// Rules 1-2: JSON object, all nine keys, right types, v == 1.
// OTA_OK or OTA_R_MALFORMED. On failure m is left empty (nothing to free).
ota_reason_t ota_manifest_parse(const char *json, size_t len, ota_manifest_t *m);

void ota_manifest_free(ota_manifest_t *m);

// Best effort update_id of a manifest that may be malformed, so a
// "rejected / malformed" status can still name the push (like the simulator).
// Writes "" if there is none. Returns true if one was found.
bool ota_peek_update_id(const char *json, size_t len, char *out, size_t outlen);

// Contract 8.1: "ota-manifest-v1\n<update_id>\n...\n<sha256>", no trailing
// newline. Returns the length written (without the NUL), or -1 if buflen is
// too small.
int ota_signing_string(const ota_manifest_t *m, char *buf, size_t buflen);

// Rule 3: sig is base64 (standard alphabet, padded) of a DER ECDSA P-256
// signature over SHA-256 of the signing string. pubkey_pem is NUL-terminated
// PEM. OTA_OK or OTA_R_BAD_SIGNATURE (also for a bad key or bad base64).
ota_reason_t ota_verify_signature(const ota_manifest_t *m, const char *pubkey_pem);

// Rules 1-6 in contract order: malformed, bad_signature, bad_model,
// wrong_target, downgrade. If out is not NULL and the result is OTA_OK, the
// parsed manifest is returned in *out (caller frees it).
ota_reason_t ota_check_manifest(const char *json, size_t len, const char *pubkey_pem,
                                const char *device_id, const char *model,
                                int64_t running_version, ota_manifest_t *out);

// SHA-256 of a buffer as 64 lowercase hex characters + NUL (hex must hold 65).
bool ota_sha256_hex(const uint8_t *data, size_t len, char hex[65]);

#ifdef __cplusplus
}
#endif
