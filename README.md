# Viktor's Umbrel App Store

A personal community app store for [umbrelOS](https://umbrel.com). It packages self-hosted apps that are not (yet) in the official Umbrel App Store. The Umbrel team does not review it.

## Apps

| App | Version | Port | Upstream |
| --- | --- | --- | --- |
| BookOrbit | 3.11.0 | 2666 | [bookorbit/bookorbit](https://github.com/bookorbit/bookorbit) |
| Split | 1.6.0 | 2668 | This repo (`viktor-split/hooks/web`) |

## Add this store to your Umbrel

1. Open the App Store on your Umbrel.
2. Open the menu (three dots, top right) and choose **Community App Stores**.
3. Paste `https://github.com/Viktor-Fury/umbrel-app-store` and click **Add**.
4. Open **Viktor App Store** and install BookOrbit.

## BookOrbit

### First run

1. Open BookOrbit from the Umbrel home screen.
2. Umbrel shows a password for the app. Paste it into BookOrbit's **Setup token** field. It is used once.
3. Create your own admin account and password.

### Where things live

| What | Inside BookOrbit | On the Umbrel |
| --- | --- | --- |
| Books library | `/books` | `app-data/viktor-bookorbit/data/books` by default; change it under the app's **Settings → Books library** to use a Home folder or drive |
| App data (covers, cache, config) | `/data` | `app-data/viktor-bookorbit/data/app` |
| Database (Postgres + pgvector) | — | `app-data/viktor-bookorbit/data/postgres` |

After install, add `/books` as a library folder in BookOrbit.

### Settings you may want to change

- **APP_URL**: defaults to `http://umbrel.local:2666`. If you open BookOrbit at another address (Tailscale, an IP address or HTTPS), set it in the app's settings so Kobo links, emails and live updates use that address.
- **TZ**: defaults to `Europe/Copenhagen`.

### Security notes

- The Umbrel login protects the web UI. Paths under `/api/` skip the Umbrel login so Kobo, KOReader, OPDS readers and the BookOrbit iPhone app can connect; BookOrbit checks its own credentials on those routes.
- All secrets (database password, JWT secret, encryption keys) are derived per install by Umbrel and are never stored in this repository.
- The app container runs with a read-only filesystem, all Linux capabilities dropped except the five the entrypoint needs to fix `/data` ownership, and `no-new-privileges`, mirroring upstream's compose file.

### Not included

- Upstream's optional text-to-speech (Kokoro) and read-aloud worker sidecars.
- A Downloads mount for book requests from download clients.

### Updating

Bump the image tag in `viktor-bookorbit/docker-compose.yml` and `version` in `viktor-bookorbit/umbrel-app.yml`, then push. Umbrel offers the update in the App Store. Check the [BookOrbit releases](https://github.com/bookorbit/bookorbit/releases) for breaking changes first.

## Split

Shared expenses in EUR, DKK, GBP and USD (live ECB rates) for two or more people: log what you paid, add notes, choose who it was for (slider for two, shares for more), see who owes whom.

- The app is a single stdlib Python script and one HTML file in `viktor-split/hooks/web`, run on the stock `python:3.13-alpine` image (pinned by digest).
- Data is one JSON file at `app-data/viktor-split/data/split.json`.
- The Umbrel login is **off** for this app so a partner without an Umbrel account can use it. Only open it over your LAN or Tailscale.
- The code lives under `hooks/` because Umbrel only copies `docker-compose.yml`, `umbrel-app.yml`, templates and `hooks/` into app-data on an update.
- To update, edit the files in `viktor-split/hooks/web`, bump `version` in `viktor-split/umbrel-app.yml`, then push.

## License

The packaging files in this repository are provided as-is. BookOrbit is licensed under the GNU Affero General Public License v3.0 only, with [additional terms](https://github.com/bookorbit/bookorbit/blob/main/ADDITIONAL_TERMS.md). This store runs the unmodified upstream image.

> [Powered by BookOrbit](https://github.com/bookorbit/bookorbit)
> Copyright (C) 2025-2026 neon.
> Additional copyright is held by the respective BookOrbit contributors.
> Original project: https://github.com/bookorbit/bookorbit
