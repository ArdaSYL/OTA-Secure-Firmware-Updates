// manifest_verify: contract section 9 rules 1-6, see include/manifest_verify.h.
//
// Matches the Python reference (otacommon/models.py, check.py, signing.py):
//   - JSON must be valid UTF-8, one object, nothing after it
//   - all nine keys; unknown keys ignored; for a duplicated key the LAST value
//     counts (as in Python's json module)
//   - v / version / size are JSON integers: "3", not 3.0, 3e0, "3" or true.
//     cJSON keeps only a double, so the raw number text is checked as well.
//     Integers that do not fit in 64 bits are treated as malformed.
//   - text fields non-empty strings without "\n"; url starts with https://;
//     sha256 is 64 lowercase hex; sig is a string
//   - sig must be strict base64 (Python uses validate=True; mbedTLS would skip
//     whitespace), else bad_signature
#include "manifest_verify.h"

#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "mbedtls/base64.h"
#include "mbedtls/pk.h"
#include "psa/crypto.h"

#define SIGNING_PREFIX "ota-manifest-v1"
#define MAX_SIG_DER    160   // a DER ECDSA P-256 signature is at most 72 bytes

// ------------------------------------------------------------------ reasons

static const char *const REASONS[] = {
    [OTA_OK] = NULL,
    [OTA_R_MALFORMED] = "malformed",
    [OTA_R_BAD_SIGNATURE] = "bad_signature",
    [OTA_R_BAD_MODEL] = "bad_model",
    [OTA_R_WRONG_TARGET] = "wrong_target",
    [OTA_R_DOWNGRADE] = "downgrade",
    [OTA_R_SIZE_MISMATCH] = "size_mismatch",
    [OTA_R_HASH_MISMATCH] = "hash_mismatch",
    [OTA_R_DOWNLOAD_FAILED] = "download_failed",
    [OTA_R_SELFTEST_FAILED] = "selftest_failed",
};

const char *ota_reason_str(ota_reason_t r)
{
    if ((unsigned)r >= sizeof(REASONS) / sizeof(REASONS[0])) {
        return "malformed";
    }
    return REASONS[r];
}

// ------------------------------------------------------------------ raw JSON helpers

static bool utf8_valid(const unsigned char *s, size_t len)
{
    size_t i = 0;
    while (i < len) {
        unsigned char c = s[i];
        int n;
        uint32_t cp;
        if (c < 0x80) { i++; continue; }
        else if ((c & 0xE0) == 0xC0) { n = 1; cp = c & 0x1F; }
        else if ((c & 0xF0) == 0xE0) { n = 2; cp = c & 0x0F; }
        else if ((c & 0xF8) == 0xF0) { n = 3; cp = c & 0x07; }
        else { return false; }
        if (i + n >= len) {   // continuation bytes missing
            return false;
        }
        for (int k = 1; k <= n; k++) {
            if ((s[i + k] & 0xC0) != 0x80) {
                return false;
            }
            cp = (cp << 6) | (s[i + k] & 0x3F);
        }
        // reject overlong forms, surrogates and values past U+10FFFF
        if ((n == 1 && cp < 0x80) || (n == 2 && cp < 0x800) || (n == 3 && cp < 0x10000) ||
            (cp >= 0xD800 && cp <= 0xDFFF) || cp > 0x10FFFF) {
            return false;
        }
        i += n + 1;
    }
    return true;
}

static const char *skip_ws(const char *p, const char *end)
{
    while (p < end && (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r')) {
        p++;
    }
    return p;
}

// p points at '"'; returns the position after the closing quote, or NULL.
static const char *skip_string(const char *p, const char *end)
{
    for (p++; p < end; p++) {
        if (*p == '\\') {
            p++;
        } else if (*p == '"') {
            return p + 1;
        }
    }
    return NULL;
}

// Skips one JSON value; returns the position after it, or NULL.
static const char *skip_value(const char *p, const char *end)
{
    if (p >= end) {
        return NULL;
    }
    if (*p == '"') {
        return skip_string(p, end);
    }
    if (*p == '{' || *p == '[') {
        int depth = 0;
        while (p < end) {
            if (*p == '"') {
                p = skip_string(p, end);
                if (p == NULL) {
                    return NULL;
                }
                continue;
            }
            if (*p == '{' || *p == '[') {
                depth++;
            } else if (*p == '}' || *p == ']') {
                if (--depth == 0) {
                    return p + 1;
                }
            }
            p++;
        }
        return NULL;
    }
    while (p < end && *p != ',' && *p != '}' && *p != ']' && *p != ' ' && *p != '\t' &&
           *p != '\n' && *p != '\r') {
        p++;
    }
    return p;
}

// A JSON integer literal: -?(0|[1-9][0-9]*), nothing else.
static bool is_int_token(const char *s, size_t n)
{
    size_t i = 0;
    if (i < n && s[i] == '-') {
        i++;
    }
    if (i >= n) {
        return false;
    }
    if (s[i] == '0') {
        return i + 1 == n;
    }
    for (; i < n; i++) {
        if (s[i] < '0' || s[i] > '9') {
            return false;
        }
    }
    return true;
}

typedef struct {
    const char *v, *version, *size;   // raw token of the LAST occurrence
    size_t v_len, version_len, size_len;
} raw_ints_t;

// Finds the raw number text of the top-level keys v, version and size.
static bool scan_top_level(const char *json, size_t len, raw_ints_t *out)
{
    const char *p = json, *end = json + len;
    memset(out, 0, sizeof(*out));
    p = skip_ws(p, end);
    if (p >= end || *p != '{') {
        return false;
    }
    p = skip_ws(p + 1, end);
    if (p < end && *p == '}') {
        return true;
    }
    while (p < end) {
        if (*p != '"') {
            return false;
        }
        const char *ks = p;
        const char *ke = skip_string(p, end);
        if (ke == NULL) {
            return false;
        }
        // Decode the key the way cJSON does (escapes like v = "v").
        cJSON *key = cJSON_ParseWithLength(ks, (size_t)(ke - ks));
        const char *k = cJSON_IsString(key) ? key->valuestring : "";
        p = skip_ws(ke, end);
        if (p >= end || *p != ':') {
            cJSON_Delete(key);
            return false;
        }
        p = skip_ws(p + 1, end);
        const char *vs = p;
        const char *ve = skip_value(p, end);
        if (ve == NULL) {
            cJSON_Delete(key);
            return false;
        }
        if (strcmp(k, "v") == 0) { out->v = vs; out->v_len = (size_t)(ve - vs); }
        else if (strcmp(k, "version") == 0) { out->version = vs; out->version_len = (size_t)(ve - vs); }
        else if (strcmp(k, "size") == 0) { out->size = vs; out->size_len = (size_t)(ve - vs); }
        cJSON_Delete(key);
        p = skip_ws(ve, end);
        if (p < end && *p == ',') {
            p = skip_ws(p + 1, end);
            continue;
        }
        return p < end && *p == '}';
    }
    return false;
}

static bool raw_to_int64(const char *s, size_t n, int64_t *out)
{
    if (s == NULL || !is_int_token(s, n) || n > 24) {
        return false;
    }
    char tmp[25];
    memcpy(tmp, s, n);
    tmp[n] = '\0';
    errno = 0;
    long long v = strtoll(tmp, NULL, 10);
    if (errno == ERANGE) {
        return false;   // does not fit in 64 bits
    }
    *out = v;
    return true;
}

// Last child of obj with this exact key (Python keeps the last duplicate).
static cJSON *get_last(const cJSON *obj, const char *key)
{
    cJSON *found = NULL;
    for (cJSON *c = obj->child; c; c = c->next) {
        if (c->string && strcmp(c->string, key) == 0) {
            found = c;
        }
    }
    return found;
}

// Non-empty string without "\n" (contract rule 1); returns a heap copy or NULL.
static char *text_field(const cJSON *obj, const char *key)
{
    const cJSON *it = get_last(obj, key);
    if (!cJSON_IsString(it) || it->valuestring == NULL || it->valuestring[0] == '\0' ||
        strchr(it->valuestring, '\n') != NULL) {
        return NULL;
    }
    return strdup(it->valuestring);
}

static bool is_lower_hex64(const char *s)
{
    if (strlen(s) != 64) {
        return false;
    }
    for (const char *p = s; *p; p++) {
        if (!((*p >= '0' && *p <= '9') || (*p >= 'a' && *p <= 'f'))) {
            return false;
        }
    }
    return true;
}

// ------------------------------------------------------------------ parse

void ota_manifest_free(ota_manifest_t *m)
{
    if (m == NULL) {
        return;
    }
    free(m->update_id);
    free(m->device_model);
    free(m->target);
    free(m->url);
    free(m->sha256);
    free(m->sig);
    memset(m, 0, sizeof(*m));
}

ota_reason_t ota_manifest_parse(const char *json, size_t len, ota_manifest_t *m)
{
    memset(m, 0, sizeof(*m));
    if (json == NULL || len == 0 || !utf8_valid((const unsigned char *)json, len)) {
        return OTA_R_MALFORMED;
    }
    raw_ints_t raw;
    if (!scan_top_level(json, len, &raw)) {
        return OTA_R_MALFORMED;
    }
    const char *parse_end = NULL;
    cJSON *root = cJSON_ParseWithLengthOpts(json, len, &parse_end, false);
    if (root == NULL || !cJSON_IsObject(root)) {
        cJSON_Delete(root);
        return OTA_R_MALFORMED;
    }
    if (skip_ws(parse_end, json + len) != json + len) {   // trailing data
        cJSON_Delete(root);
        return OTA_R_MALFORMED;
    }

    ota_reason_t r = OTA_R_MALFORMED;
    // integers: present, JSON number, raw text is an integer literal
    const cJSON *jv = get_last(root, "v"), *jver = get_last(root, "version"), *jsize = get_last(root, "size");
    const cJSON *jsig = get_last(root, "sig");
    if (!cJSON_IsNumber(jv) || !cJSON_IsNumber(jver) || !cJSON_IsNumber(jsize) ||
        !raw_to_int64(raw.v, raw.v_len, &m->v) ||
        !raw_to_int64(raw.version, raw.version_len, &m->version) ||
        !raw_to_int64(raw.size, raw.size_len, &m->size)) {
        goto out;
    }
    m->update_id = text_field(root, "update_id");
    m->device_model = text_field(root, "device_model");
    m->target = text_field(root, "target");
    m->url = text_field(root, "url");
    m->sha256 = text_field(root, "sha256");
    if (!m->update_id || !m->device_model || !m->target || !m->url || !m->sha256) {
        goto out;
    }
    if (!cJSON_IsString(jsig) || jsig->valuestring == NULL) {   // may be empty: then bad_signature
        goto out;
    }
    m->sig = strdup(jsig->valuestring);
    if (m->sig == NULL || m->version < 0 || m->size <= 0 ||
        strncmp(m->url, "https://", 8) != 0 || !is_lower_hex64(m->sha256) || m->v != 1) {
        goto out;
    }
    r = OTA_OK;
out:
    cJSON_Delete(root);
    if (r != OTA_OK) {
        ota_manifest_free(m);
    }
    return r;
}

bool ota_peek_update_id(const char *json, size_t len, char *out, size_t outlen)
{
    if (outlen) {
        out[0] = '\0';
    }
    cJSON *root = cJSON_ParseWithLength(json, len);
    const cJSON *it = cJSON_IsObject(root) ? get_last(root, "update_id") : NULL;
    bool ok = cJSON_IsString(it) && it->valuestring && it->valuestring[0] &&
              !strchr(it->valuestring, '\n') && strlen(it->valuestring) < outlen;
    if (ok) {
        strcpy(out, it->valuestring);
    }
    cJSON_Delete(root);
    return ok;
}

// ------------------------------------------------------------------ signing string

int ota_signing_string(const ota_manifest_t *m, char *buf, size_t buflen)
{
    int n = snprintf(buf, buflen, SIGNING_PREFIX "\n%s\n%s\n%s\n%" PRId64 "\n%s\n%" PRId64 "\n%s",
                     m->update_id, m->device_model, m->target, m->version, m->url, m->size, m->sha256);
    if (n < 0 || (size_t)n >= buflen) {
        return -1;
    }
    return n;
}

// ------------------------------------------------------------------ signature

static bool strict_base64(const char *s)
{
    size_t n = strlen(s);
    if (n == 0 || n % 4 != 0) {
        return false;
    }
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        bool alpha = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') ||
                     c == '+' || c == '/';
        bool pad = c == '=' && i >= n - 2 && (i == n - 1 || s[n - 1] == '=');
        if (!alpha && !pad) {
            return false;
        }
    }
    return true;
}

ota_reason_t ota_verify_signature(const ota_manifest_t *m, const char *pubkey_pem)
{
    if (m == NULL || m->sig == NULL || pubkey_pem == NULL || !strict_base64(m->sig)) {
        return OTA_R_BAD_SIGNATURE;
    }
    unsigned char der[MAX_SIG_DER];
    size_t der_len = 0;
    if (mbedtls_base64_decode(der, sizeof(der), &der_len, (const unsigned char *)m->sig,
                              strlen(m->sig)) != 0 || der_len == 0) {
        return OTA_R_BAD_SIGNATURE;
    }

    size_t cap = strlen(m->update_id) + strlen(m->device_model) + strlen(m->target) +
                 strlen(m->url) + 64 + 2 * 21 + sizeof(SIGNING_PREFIX) + 8;
    char *text = malloc(cap);
    if (text == NULL) {
        return OTA_R_BAD_SIGNATURE;
    }
    int text_len = ota_signing_string(m, text, cap);
    uint8_t hash[32];
    size_t hash_len = 0;
    bool ok = text_len > 0 && psa_crypto_init() == PSA_SUCCESS &&
              psa_hash_compute(PSA_ALG_SHA_256, (const uint8_t *)text, (size_t)text_len,
                               hash, sizeof(hash), &hash_len) == PSA_SUCCESS;
    free(text);
    if (!ok) {
        return OTA_R_BAD_SIGNATURE;
    }

    mbedtls_pk_context pk;
    mbedtls_pk_init(&pk);
    int rc = mbedtls_pk_parse_public_key(&pk, (const unsigned char *)pubkey_pem, strlen(pubkey_pem) + 1);
    if (rc == 0) {
        rc = mbedtls_pk_verify(&pk, MBEDTLS_MD_SHA256, hash, hash_len, der, der_len);
    }
    mbedtls_pk_free(&pk);
    return rc == 0 ? OTA_OK : OTA_R_BAD_SIGNATURE;
}

// ------------------------------------------------------------------ all rules

ota_reason_t ota_check_manifest(const char *json, size_t len, const char *pubkey_pem,
                                const char *device_id, const char *model,
                                int64_t running_version, ota_manifest_t *out)
{
    ota_manifest_t m;
    ota_reason_t r = ota_manifest_parse(json, len, &m);   // 1 + 2
    if (r != OTA_OK) {
        return r;
    }
    r = ota_verify_signature(&m, pubkey_pem);             // 3
    if (r == OTA_OK && strcmp(m.device_model, model) != 0) {
        r = OTA_R_BAD_MODEL;                              // 4
    }
    if (r == OTA_OK && strcmp(m.target, "*") != 0 && strcmp(m.target, device_id) != 0) {
        r = OTA_R_WRONG_TARGET;                           // 5
    }
    if (r == OTA_OK && m.version <= running_version) {
        r = OTA_R_DOWNGRADE;                              // 6
    }
    if (r == OTA_OK && out != NULL) {
        *out = m;
    } else {
        ota_manifest_free(&m);
    }
    return r;
}

bool ota_sha256_hex(const uint8_t *data, size_t len, char hex[65])
{
    uint8_t h[32];
    size_t hl = 0;
    if (psa_crypto_init() != PSA_SUCCESS ||
        psa_hash_compute(PSA_ALG_SHA_256, data, len, h, sizeof(h), &hl) != PSA_SUCCESS || hl != 32) {
        return false;
    }
    for (int i = 0; i < 32; i++) {
        sprintf(hex + 2 * i, "%02x", h[i]);
    }
    hex[64] = '\0';
    return true;
}
