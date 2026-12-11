// certs: linker symbols of the embedded PEM files, see include/certs.h.
#include "certs.h"

extern const char ca_crt_start[] asm("_binary_ca_crt_start");
extern const char ca_crt_end[] asm("_binary_ca_crt_end");
extern const char device_crt_start[] asm("_binary_device_crt_start");
extern const char device_crt_end[] asm("_binary_device_crt_end");
extern const char device_key_start[] asm("_binary_device_key_start");
extern const char device_key_end[] asm("_binary_device_key_end");
extern const char signing_pub_start[] asm("_binary_signing_pub_pem_start");
extern const char signing_pub_end[] asm("_binary_signing_pub_pem_end");

static const char *pick(const char *start, const char *end, size_t *len)
{
    if (len) {
        *len = (size_t)(end - start);   // includes the terminating NUL
    }
    return start;
}

const char *certs_ca(size_t *len) { return pick(ca_crt_start, ca_crt_end, len); }
const char *certs_device_crt(size_t *len) { return pick(device_crt_start, device_crt_end, len); }
const char *certs_device_key(size_t *len) { return pick(device_key_start, device_key_end, len); }
const char *certs_signing_pub(size_t *len) { return pick(signing_pub_start, signing_pub_end, len); }
