# joanpi-home: notes for agents

This repo is the JoanPi homepage (`site/`), Pi Docs (`site/docs/`), Pi Chart (`pichart/`) and the Pi's ops scripts (`ops/`), including the release and deploy system every Pi app uses. The human-facing version of the section below is `site/docs/deploy.html` (Pi Docs → Deploys). Keep the two in step when the system changes.

## Releases and deploys

**The rule:** a push to `main` deploys nothing. A new `v*` tag deploys. Exception: apps in dev mode (below).

### Apps

| Deploy name | Repo | Folder on the Pi | Notes |
|---|---|---|---|
| `telex` | vronizor/telex | `~/telex` | `data-template/` changes go to the data repo first (see its CLAUDE.md) |
| `velo` | vronizor/velotheque | `~/velotheque` | releases touching `src/velotheque/migrations/versions/` are **held** |
| `babydash` | vronizor/baby-dash | `~/baby-dash` | |
| `kiosk` | vronizor/inkbook-digest | `~/inkbook-digest` | |
| `cine` | vronizor/double-feature | `~/double-feature` | tags are `v10.x.y` |
| `econ` | vronizor/regularity-conditions | `~/regularity-conditions` | |
| `lux` | vronizor/lux-archive | `~/lux-archive` | |
| `relevo` | vronizor/relevo | `~/relevo` | was in dev mode (Dec 2026) |

The authoritative list is `/etc/joanpi/deploy.toml` on the Pi; `ops/deploy.toml.example` is its template.

### Releasing an app

- Release only when the owner asks. Never write the marker in a commit message otherwise.
- Put `[release]`, `[release minor]` or `[release major]` in the message of a commit pushed to `main`. When there is nothing to change: `git commit --allow-empty -m "Release [release]"`.
- Bumps: `[release]` bumps the last number (`v1.4` → `v1.5`, `v1.4.1` → `v1.4.2`), `minor` the second, `major` the first. With no tag yet the first is `v0.1.0`. Only tags of `v` plus digits and dots count; never move or reuse one.
- How it runs: the app's `.github/workflows/release.yml` calls `.github/workflows/release.yml` in this repo (`@main`). That plans the version with `ops/lib/joanpi_release.py`, runs the app's `test-command`, then makes a GitHub release and tag on the newest pushed commit. If the tests fail, there is no tag.
- If the app's release workflow or tests changed recently, check the latest dry run first: `gh run list -R vronizor/<repo> -w release -L 3`. To start one: `gh workflow run release.yml -R vronizor/<repo> -f bump=release` (it runs the tests and tags nothing).
- Check the result: `gh run list -R vronizor/<repo> -w release -L 1`, then `gh api repos/vronizor/<repo>/releases/latest -q .tag_name`. GraphQL is blocked from Claude sessions, so `gh release list` fails; use `gh api` (REST).
- A tag made by hand (`git tag v1.4 && git push origin v1.4`) counts the same as one from the marker.

### What happens on the Pi

The `joanpi-deploy` timer checks each app's tags every 5 minutes (`git ls-remote`). When there's a newer tag, it checks out that tag (detached HEAD), runs `docker compose up -d --build`, checks the containers and port, and rolls back if they fail. Results: `ok`, `rolled-back`, `down`, `held` (a `hold` path changed: the owner runs `deploy <app>`), `blocked` (a new key in `.env.example` that `.env` lacks, or edits made by hand in the checkout).

Agents can't see the Pi. The owner checks with `deploy status`, Pi Chart → Jobs, and Pi Chart → Waiting for a tag. Never tell him to `git pull` in an app checkout. The manual commands are `deploy <app>` (newest tag now), `deploy <app> <tag|main>` and `deploy <app> -v` (verbose).

When a release adds a `.env.example` key or a migration, tell the owner before it reaches the Pi, with the exact commands to run (`site/docs/deploy.html` → "When it doesn't deploy").

### Dev mode

`deploy <app> --track main` makes every push to `main` deploy (the app runs as `main@abc1234`), until `deploy <app> --track tags`. It can also be set permanently with `track = "main"` in `deploy.toml`. While an app is in dev mode, a push to its `main` goes live for everyone who uses it, so treat pushes there as deploys. Pi Chart shows dev-mode apps as a "Dev" row, not under Waiting for a tag. `deploy status` and the job summary (`dev mode: relevo (main)`) list them too.

### This repo is not deployed by tags

- `site/` (homepage, Pi Docs) and Tally (vronizor/gym) follow `main` every 15 minutes (`joanpi-home-pull`, `joanpi-gym-pull`). A push to `main` here is live soon after.
- Pi Chart (`pichart/`): the owner runs `cd ~/joanpi-home && git pull && docker compose up -d --build pichart`.
- `ops/` (deployer, backups, job scripts) runs from copies in `/usr/local/lib/joanpi`: the owner runs `cd ~/joanpi-home && git pull && sudo ops/install.sh`. Re-running it is safe; it keeps the existing files in `/etc/joanpi`.
- Tests: `cd ops/tests && python3 -m unittest test_release test_deploy` (CI runs these), and `cd pichart && python3 -m unittest discover -s tests`.

### Adding an app to the system

1. Copy another app's `.github/workflows/release.yml` and set `test-command` (plus `node-version` for Node apps).
2. The owner adds a `[repos.<name>]` block (`dir`, `port`, optional `hold`/`track`) to `/etc/joanpi/deploy.toml`. Add it to `ops/deploy.toml.example` and the table above too. The first check records what's running and deploys nothing.
3. Give the app's CLAUDE.md the short deploy paragraph the other apps use, pointing here.

Deployer state, per app: `/var/lib/joanpi/deploy/state.json` (`ref`, `sha`, `last`, `untagged`, `following`). Pi Chart reads it.
