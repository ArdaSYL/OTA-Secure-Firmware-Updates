// certs: the PEM files of firmware/certs/<device id>/, embedded at build time
// (EMBED_TXTFILES, so each one is NUL-terminated). Lengths include the NUL,
// which is what mbedTLS / esp-tls expect for PEM input.
//
// NOTE: device.key is our private key, stored unencrypted in flash. Protecting
// it needs flash encryption, which this project does not enable.
#pragma once

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

const char *certs_ca(size_t *len);           // broker CA (verifies the broker's cert)
const char *certs_device_crt(size_t *len);   // our client certificate, CN = device id
const char *certs_device_key(size_t *len);   // our private key
const char *certs_signing_pub(size_t *len);  // manifest signing public key (M3)

#ifdef __cplusplus
}
#endif
