# tests/attacks/ (M8, later)

Attack scenarios against the running system, for example: rogue device
(`rogue01`) without a valid cert, revoked cert, tampered manifest, tampered
firmware, downgrade, wrong target, oversized download. Each test asserts the
expected rejection reason from `docs/contract.md`.
