# tools/

- `gen_test_vectors.py` - writes the TEST-ONLY key pair, fake firmware and
  manifest variants into `docs/test-vectors/`. Run from the repo root:
  `python tools/gen_test_vectors.py`.
- `write_env.sh` - writes `.env` with your UID/GID (used by `docker-compose.yml`
  so the broker runs as you) and creates `broker/data/`. Run once: `tools/write_env.sh`.
