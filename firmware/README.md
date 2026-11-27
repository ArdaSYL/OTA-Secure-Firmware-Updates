# firmware/ (M5, M6 - Person A, later)

ESP32-S3 firmware built with PlatformIO + ESP-IDF.

- Connects to Wi-Fi and to the broker on port 8883 with its device cert (CN = device id).
- Publishes telemetry and status as defined in `docs/contract.md`.
- Handles OTA manifests: verify signature and fields, download over HTTPS (8443),
  check size + SHA-256, install, reboot, self-test, roll back on failure.

Device certs and keys go in `firmware/certs/` (gitignored).
Use `docs/test-vectors/` to unit-test the manifest checks in C.
