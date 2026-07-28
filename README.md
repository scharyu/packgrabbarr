# packgrabbarr

![Build](https://github.com/scharyu/packgrabbarr/actions/workflows/docker-publish.yml/badge.svg)
![Release](https://img.shields.io/github/v/release/scharyu/packgrabbarr)
![License](https://img.shields.io/badge/license-GPL--3.0-blue)
![Python](https://img.shields.io/badge/python-3.12-blue)

Force-grabs Sonarr-rejected season packs for missing/upgrade episodes, then
hands off to [episodeskiparr](https://github.com/scharyu/episodeskiparr) to
trim them down.

Sonarr won't auto-grab a season pack unless it's a quality upgrade for
*every* episode the pack contains ([Sonarr/Sonarr#6378](https://github.com/Sonarr/Sonarr/issues/6378)).
That means a pack sits there ungrabbed even if it would fill in your
genuinely missing episodes. packgrabbarr polls Sonarr, finds packs that
cover missing or upgrade-eligible episodes, force-grabs the best candidate
via the Sonarr API, and tells episodeskiparr exactly which episodes to keep
so the rest of the pack gets discarded.

> **Note:** Sonarr's own season-pack handling is being reworked upstream
> ([Sonarr/Sonarr#7975](https://github.com/Sonarr/Sonarr/pull/7975)). Once
> that ships in Sonarr v5, packgrabbarr's core workaround may no longer be
> necessary.

## How it fits in the pipeline

packgrabbarr **requires a running
[episodeskiparr](https://github.com/scharyu/episodeskiparr)** instance
reachable at `EPISODESKIPARR_URL`.

```
packgrabbarr ─▶ Sonarr (force-grab via API) ─▶ episodeskiparr ─▶ qBittorrent
                                                                 │
                                                                 ▼
                                                                 Sonarr import ─▶ Decluttarr
```

[Decluttarr](https://github.com/ManiMatter/decluttarr) isn't called
directly by packgrabbarr — it's just the next independent service in a
typical Sonarr/qBittorrent pipeline, cleaning up the torrent after import.

## Features

- Polls Sonarr for episodes that are missing or below the quality-profile
  cutoff
- Works around Sonarr's pack-rejection behavior
  ([Sonarr/Sonarr#6378](https://github.com/Sonarr/Sonarr/issues/6378))
- Configurable allowlist of "safe" rejection reasons to force-grab past
- Quality-rank checks so upgrade-only grabs never loop
- Hands off to episodeskiparr with the exact episode list to keep
- Zero third-party dependencies — pure standard library
- Heartbeat-file healthcheck for Docker

## Requirements

- Docker / Docker Compose
- A running Sonarr instance with an API key
- A reachable episodeskiparr instance

## Configuration

All configuration is via environment variables:

| Variable | Default | Notes |
|---|---|---|
| `SONARR_URL` | `http://sonarr:8989` | Sonarr base URL |
| `SONARR_API_KEY` | *(required)* | Sonarr API key |
| `EPISODESKIPARR_URL` | *(empty = disabled)* | e.g. `http://episodeskiparr:8088/api/skip` |
| `INTERVAL` | `900` | Seconds between polling passes |
| `SEARCH_DELAY` | `5` | Seconds between indexer searches |
| `DRY_RUN` | `false` | `true` = log candidate grabs, never grab |
| `RUN_ONCE` | `false` | `true` = one pass then exit |
| `MAX_AGE_DAYS` | `0` | Ignore episodes aired more than N days ago; `0` = no limit |
| `SAFE_REJECTIONS` | `existing file,custom format,upgrade` | Comma list; force-grab only if every rejection reason matches one of these substrings |
| `HEARTBEAT_FILE` | `/tmp/heartbeat` | Heartbeat file path |
| `HEARTBEAT_MAX_AGE` | `120` | Seconds before the healthcheck considers the beat stale |

## Usage

```yaml
services:
  packgrabbarr:
    image: ghcr.io/scharyu/packgrabbarr:latest
    container_name: packgrabbarr
    restart: unless-stopped
    depends_on:
      episodeskiparr:
        condition: service_healthy
    environment:
      SONARR_URL: http://sonarr:8989
      SONARR_API_KEY: ${SONARR_API_KEY}
      EPISODESKIPARR_URL: http://episodeskiparr:8088/api/skip
      INTERVAL: 900
```

Copy `.env.example` to `.env` and fill in your real values — `.env` is
git-ignored. On first run, try `DRY_RUN=true` and `RUN_ONCE=true` to see
what packgrabbarr *would* grab before enabling it for real.

Prebuilt images are published to GHCR for `linux/amd64` and `linux/arm64`
on every push to `main` (`:latest`) and on version tags (`:X.Y.Z`, `:X.Y`).
To build from source instead, replace `image:` with `build: .`.

## Operational notes

packgrabbarr has no HTTP API. Health is reported via `HEARTBEAT_FILE`, which
the process touches at the top of every pass; Docker's `HEALTHCHECK` reads
it via `healthcheck.py`. Keep `HEARTBEAT_MAX_AGE` at roughly 2× `INTERVAL`.

## License

[GPL-3.0](LICENSE)

## Related projects

- [episodeskiparr](https://github.com/scharyu/episodeskiparr) — sibling
  project, required; trims grabbed packs down to the needed episodes
- [Sonarr](https://github.com/Sonarr/Sonarr)
- [qBittorrent](https://github.com/qbittorrent/qBittorrent)
- [Decluttarr](https://github.com/ManiMatter/decluttarr)
