// Unity tests for manifest_verify.c against docs/test-vectors/ (contract
// section 9). Device under test, from expected.json: dev01, esp32s3-sensor,
// running version 2, key test_signing_pub.pem.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "unity.h"
#include "manifest_verify.h"

// ------------------------------------------------------------------ embedded vectors

#define TXT(sym)                                                     \
    extern const char sym##_start[] asm("_binary_" #sym "_start");   \
    extern const char sym##_end[] asm("_binary_" #sym "_end");
#define BIN(sym)                                                        \
    extern const uint8_t sym##_start[] asm("_binary_" #sym "_start");   \
    extern const uint8_t sym##_end[] asm("_binary_" #sym "_end");

TXT(expected_json)
TXT(test_signing_pub_pem)
TXT(signing_string_valid_txt)
TXT(manifest_valid_json)
TXT(manifest_bad_sig_json)
TXT(manifest_tampered_field_json)
TXT(manifest_wrong_model_json)
TXT(manifest_wrong_target_json)
TXT(manifest_downgrade_json)
BIN(tv_firmware_bin)
BIN(tv_firmware_tampered_bin)

typedef struct {
    const char *name;
    const char *start, *end;   // EMBED_TXTFILES adds a NUL: end - start - 1 = file length
} vec_t;

static const vec_t VECS[] = {
    {"manifest_valid.json", manifest_valid_json_start, manifest_valid_json_end},
    {"manifest_bad_sig.json", manifest_bad_sig_json_start, manifest_bad_sig_json_end},
    {"manifest_tampered_field.json", manifest_tampered_field_json_start, manifest_tampered_field_json_end},
    {"manifest_wrong_model.json", manifest_wrong_model_json_start, manifest_wrong_model_json_end},
    {"manifest_wrong_target.json", manifest_wrong_target_json_start, manifest_wrong_target_json_end},
    {"manifest_downgrade.json", manifest_downgrade_json_start, manifest_downgrade_json_end},
};

static const vec_t *vec(const char *name)
{
    for (size_t i = 0; i < sizeof(VECS) / sizeof(VECS[0]); i++) {
        if (strcmp(VECS[i].name, name) == 0) {
            return &VECS[i];
        }
    }
    return NULL;
}

static const char *PUB;
static const char *DEV_ID, *MODEL;
static int RUNNING;
static cJSON *EXPECTED;

static ota_reason_t check(const char *json, size_t len)
{
    return ota_check_manifest(json, len, PUB, DEV_ID, MODEL, RUNNING, NULL);
}

static ota_reason_t check_str(const char *json) { return check(json, strlen(json)); }

static const char *result_name(ota_reason_t r) { return r == OTA_OK ? "accept" : ota_reason_str(r); }

// ------------------------------------------------------------------ expected.json

static void test_expected_manifest_cases(void)
{
    int n = 0;
    for (cJSON *c = EXPECTED->child; c; c = c->next) {
        if (c->string[0] == '_' || strncmp(c->string, "manifest_", 9) != 0) {
            continue;
        }
        const vec_t *v = vec(c->string);
        TEST_ASSERT_NOT_NULL_MESSAGE(v, c->string);
        const char *res = cJSON_GetObjectItem(c, "result")->valuestring;
        const cJSON *reason = cJSON_GetObjectItem(c, "reason");
        const char *want = strcmp(res, "accept") == 0 ? "accept" : reason->valuestring;
        const char *got = result_name(check(v->start, (size_t)(v->end - v->start - 1)));
        printf("  %-30s expected %-14s got %s\n", c->string, want, got);
        TEST_ASSERT_EQUAL_STRING_MESSAGE(want, got, c->string);
        n++;
    }
    TEST_ASSERT_EQUAL_INT(6, n);
}

static void test_signing_string_bytes(void)
{
    const vec_t *v = vec("manifest_valid.json");
    ota_manifest_t m;
    TEST_ASSERT_EQUAL(OTA_OK, ota_manifest_parse(v->start, v->end - v->start - 1, &m));
    char buf[512];
    int n = ota_signing_string(&m, buf, sizeof(buf));
    size_t want_len = (size_t)(signing_string_valid_txt_end - signing_string_valid_txt_start - 1);
    printf("  signing string: %d bytes (file %u bytes)\n", n, (unsigned)want_len);
    TEST_ASSERT_EQUAL_size_t(want_len, (size_t)n);
    TEST_ASSERT_EQUAL_MEMORY(signing_string_valid_txt_start, buf, want_len);
    TEST_ASSERT_NOT_EQUAL('\n', buf[n - 1]);   // no trailing newline
    TEST_ASSERT_EQUAL(-1, ota_signing_string(&m, buf, 10));   // too small
    ota_manifest_free(&m);
}

static void check_firmware(const char *name, const uint8_t *start, const uint8_t *end)
{
    const cJSON *c = cJSON_GetObjectItem(EXPECTED, name);
    TEST_ASSERT_NOT_NULL(c);
    const vec_t *v = vec(cJSON_GetObjectItem(c, "manifest")->valuestring);
    ota_manifest_t m;
    TEST_ASSERT_EQUAL(OTA_OK, ota_check_manifest(v->start, v->end - v->start - 1, PUB, DEV_ID, MODEL,
                                                 RUNNING, &m));
    // same rules 7-8 as the agent: size first, then hash
    size_t len = (size_t)(end - start);
    char hex[65];
    TEST_ASSERT_TRUE(ota_sha256_hex(start, len, hex));
    ota_reason_t r = OTA_OK;
    if ((int64_t)len != m.size) {
        r = OTA_R_SIZE_MISMATCH;
    } else if (strcmp(hex, m.sha256) != 0) {
        r = OTA_R_HASH_MISMATCH;
    }
    const cJSON *reason = cJSON_GetObjectItem(c, "reason");
    const char *want = strcmp(cJSON_GetObjectItem(c, "result")->valuestring, "accept") == 0
                           ? "accept" : reason->valuestring;
    printf("  %-22s %u bytes sha256 %.16s... expected %s got %s\n", name, (unsigned)len, hex, want,
           result_name(r));
    TEST_ASSERT_EQUAL_STRING(want, result_name(r));
    ota_manifest_free(&m);
}

static void test_firmware_hashes(void)
{
    check_firmware("firmware.bin", tv_firmware_bin_start, tv_firmware_bin_end);
    check_firmware("firmware_tampered.bin", tv_firmware_tampered_bin_start, tv_firmware_tampered_bin_end);
}

// ------------------------------------------------------------------ rule 1 details

// The valid manifest with one key replaced by raw JSON text (NULL = removed).
static char *mutate(const char *key, const char *raw)
{
    const vec_t *v = vec("manifest_valid.json");
    cJSON *o = cJSON_ParseWithLength(v->start, v->end - v->start - 1);
    cJSON_DeleteItemFromObject(o, key);
    if (raw) {
        cJSON_AddStringToObject(o, key, "@@RAW@@");
    }
    char *txt = cJSON_PrintUnformatted(o);
    cJSON_Delete(o);
    if (raw) {
        char *at = strstr(txt, "\"@@RAW@@\"");
        char *out = malloc(strlen(txt) + strlen(raw) + 1);
        sprintf(out, "%.*s%s%s", (int)(at - txt), txt, raw, at + 9);
        free(txt);
        return out;
    }
    return txt;
}

static void expect_mut(const char *key, const char *raw, ota_reason_t want)
{
    char *j = mutate(key, raw);
    ota_reason_t got = check_str(j);
    if (got != want) {
        printf("  %s=%s: expected %s got %s\n", key, raw ? raw : "(missing)", result_name(want),
               result_name(got));
    }
    TEST_ASSERT_EQUAL_STRING(result_name(want), result_name(got));
    free(j);
}

static void test_rule1_fields_and_types(void)
{
    static const char *keys[] = {"v", "update_id", "device_model", "target", "version", "url",
                                 "size", "sha256", "sig"};
    for (size_t i = 0; i < 9; i++) {
        expect_mut(keys[i], NULL, OTA_R_MALFORMED);   // every key is required
    }
    // integers: JSON integers only
    expect_mut("v", "2", OTA_R_MALFORMED);
    expect_mut("v", "1.0", OTA_R_MALFORMED);
    expect_mut("v", "\"1\"", OTA_R_MALFORMED);
    expect_mut("v", "true", OTA_R_MALFORMED);
    expect_mut("version", "3.0", OTA_R_MALFORMED);
    expect_mut("version", "3e0", OTA_R_MALFORMED);
    expect_mut("version", "-1", OTA_R_MALFORMED);
    expect_mut("version", "null", OTA_R_MALFORMED);
    expect_mut("size", "0", OTA_R_MALFORMED);
    expect_mut("size", "\"4096\"", OTA_R_MALFORMED);
    expect_mut("size", "99999999999999999999999", OTA_R_MALFORMED);
    // strings
    expect_mut("update_id", "\"\"", OTA_R_MALFORMED);
    expect_mut("update_id", "5", OTA_R_MALFORMED);
    expect_mut("target", "\"dev01\\nx\"", OTA_R_MALFORMED);
    expect_mut("url", "\"http://10.0.2.2/fw.bin\"", OTA_R_MALFORMED);
    expect_mut("sha256", "\"ABCDEF0123456789abcdef0123456789abcdef0123456789abcdef0123456789\"", OTA_R_MALFORMED);
    expect_mut("sha256", "\"abc\"", OTA_R_MALFORMED);
    expect_mut("sig", "null", OTA_R_MALFORMED);
    // sig is a string but not a valid signature: bad_signature
    expect_mut("sig", "\"\"", OTA_R_BAD_SIGNATURE);
    expect_mut("sig", "\"not base64!\"", OTA_R_BAD_SIGNATURE);
    expect_mut("sig", "\"AAAA\"", OTA_R_BAD_SIGNATURE);
}

static void test_rule1_json_shape(void)
{
    const vec_t *v = vec("manifest_valid.json");
    size_t len = v->end - v->start - 1;
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check_str(""));
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check_str("[]"));
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check_str("\"x\""));
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check_str("{"));
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check(v->start, len - 3));   // truncated
    // trailing data after the object
    char *j = malloc(len + 8);
    sprintf(j, "%.*s xyz", (int)len, v->start);
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check_str(j));
    // whitespace around it is fine
    sprintf(j, " \n%.*s\n ", (int)len, v->start);
    TEST_ASSERT_EQUAL(OTA_OK, check_str(j));
    free(j);
    // unknown keys are ignored
    char *k = mutate("extra", "{\"a\":[1,2,{\"b\":\"}\"}]}");
    TEST_ASSERT_EQUAL(OTA_OK, check_str(k));
    free(k);
    // invalid UTF-8
    char *u = mutate("extra", "\"\xff\"");
    TEST_ASSERT_EQUAL(OTA_R_MALFORMED, check_str(u));
    free(u);
}

static void test_rule_order_and_targets(void)
{
    // a re-signed manifest is not possible here (no private key on the device),
    // so order is shown with the vectors: a wrong model with a bad signature
    // must say bad_signature, because the signature is checked first.
    char *j = mutate("device_model", "\"other-model\"");
    TEST_ASSERT_EQUAL(OTA_R_BAD_SIGNATURE, check_str(j));
    free(j);
    // the downgrade vector is accepted by a device still on version 0
    const vec_t *v = vec("manifest_downgrade.json");
    TEST_ASSERT_EQUAL(OTA_OK, ota_check_manifest(v->start, v->end - v->start - 1, PUB, DEV_ID,
                                                 MODEL, 0, NULL));
    // the wrong_target vector (target dev02) is accepted by dev02 itself
    v = vec("manifest_wrong_target.json");
    TEST_ASSERT_EQUAL(OTA_OK, ota_check_manifest(v->start, v->end - v->start - 1, PUB, "dev02",
                                                 MODEL, RUNNING, NULL));
    // and the valid one (target dev01) is not for dev99
    v = vec("manifest_valid.json");
    TEST_ASSERT_EQUAL(OTA_R_WRONG_TARGET, ota_check_manifest(v->start, v->end - v->start - 1, PUB,
                                                             "dev99", MODEL, RUNNING, NULL));
    // a wrong public key is a bad signature
    TEST_ASSERT_EQUAL(OTA_R_BAD_SIGNATURE, ota_check_manifest(v->start, v->end - v->start - 1,
                                                              "garbage", DEV_ID, MODEL, RUNNING, NULL));
}

static void test_reason_table_and_peek(void)
{
    static const char *want[] = {NULL, "malformed", "bad_signature", "bad_model", "wrong_target",
                                 "downgrade", "size_mismatch", "hash_mismatch", "download_failed",
                                 "selftest_failed"};
    TEST_ASSERT_NULL(ota_reason_str(OTA_OK));
    for (int r = 1; r <= OTA_R_SELFTEST_FAILED; r++) {
        TEST_ASSERT_EQUAL_STRING(want[r], ota_reason_str((ota_reason_t)r));
    }
    char id[64];
    TEST_ASSERT_TRUE(ota_peek_update_id("{\"update_id\":\"abc\",\"v\":7}", 25, id, sizeof(id)));
    TEST_ASSERT_EQUAL_STRING("abc", id);
    TEST_ASSERT_FALSE(ota_peek_update_id("{\"update_id\":5}", 15, id, sizeof(id)));
    TEST_ASSERT_EQUAL_STRING("", id);
    TEST_ASSERT_FALSE(ota_peek_update_id("not json", 8, id, sizeof(id)));
}

// ------------------------------------------------------------------ main

void setUp(void) {}
void tearDown(void) {}

void test_vectors_linked(void);

void app_main(void)
{
    test_vectors_linked();   // pulls in the component that holds the vectors
    EXPECTED = cJSON_Parse(expected_json_start);
    const cJSON *d = cJSON_GetObjectItem(EXPECTED, "_device");
    DEV_ID = cJSON_GetObjectItem(d, "id")->valuestring;
    MODEL = cJSON_GetObjectItem(d, "model")->valuestring;
    RUNNING = cJSON_GetObjectItem(d, "running_version")->valueint;
    PUB = test_signing_pub_pem_start;
    printf("\n== manifest_verify tests: device %s, model %s, running version %d\n", DEV_ID, MODEL,
           RUNNING);

    UNITY_BEGIN();
    RUN_TEST(test_expected_manifest_cases);
    RUN_TEST(test_signing_string_bytes);
    RUN_TEST(test_firmware_hashes);
    RUN_TEST(test_rule1_fields_and_types);
    RUN_TEST(test_rule1_json_shape);
    RUN_TEST(test_rule_order_and_targets);
    RUN_TEST(test_reason_table_and_peek);
    int failures = UNITY_END();
    printf("== UNIT TESTS DONE: %s\n", failures == 0 ? "PASS" : "FAIL");
}
