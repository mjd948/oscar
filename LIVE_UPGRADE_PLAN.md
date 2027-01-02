# Live node upgrade: OSCAR 3.5.0 → 3.11 (our `ornl-3.11-rollin` build)

Drafted 2026-11-17, rehearsed and **executed the same day** (see "Cutover results" at the end).
The live node is now OSCAR 3.11 at `/opt/oscar/oscar-3.11.0`; 3.5 is stopped and kept for rollback.

## Where we start

| | live node today |
|---|---|
| install | `/opt/oscar/oscar-3.5.0`, native Java (`oscar.service` → `launch-all.sh`), not Docker Compose |
| database | separate container `oscar-postgis-container` (PostgreSQL 16.4 / PostGIS), bind-mounted `pgdata` = **22 GB**, 18.4 M observations from 2026-07-12 onward (older history was lost in the July purge incident) |
| files | `osh-node-oscar/files` = 5 GB (clips, daily files, OCR crops, reports, adjudication uploads, site map) |
| access | plain HTTP on `:8282` (no TLS), MQTT 1883 and 8083 exposed, Cloudflare tunnel (token-managed, target set in the Cloudflare dashboard), anonymous user enabled |
| lanes | Marshall, AFM Gate, Selfridge, Memorial Ave (Rapiscan + one RTSP camera each, OCR on) and Patrol 1 (RS-350 mobile); all point at the site simulator 10.235.20.94 |
| host | 8 GB RAM (live JVM `-Xmx6g`, swap fully used), **20 GB free disk** of 98 GB, UTC, LAN 10.235.20.56, hostname `OSCAR-3-3-6.anthracitered.com` |
| also on the host | the 3.11 **scratch stack** (`/opt/oscar-scratch`), which owns the Compose project name `oscar`, the volumes `oscar_oscar_state`/`oscar_postgres_data` and ports 443/80. ORNL hard-codes all of those, so **one 3.11 deployment per host**: the scratch stack must be removed before the live one is created |

## What ORNL supports, and what that means here

- `oscar.sh upgrade` only upgrades an existing **Docker Compose** 3.x deployment. The live node is
  not one, so there is no supported in-place path.
- Even for Docker deployments, ORNL's guidance for 3.11 is: **initialize production with a fresh
  3.11 database and configuration** (new tiered Parquet archive, data checksums, new write path),
  keep pre-3.11 history read-only behind a verified backup, and design any history migration
  separately (DEPLOYMENT.md "3.11.0 storage migration boundary").

So this is a **rebuild with configuration carried over**, not an upgrade:
fresh `oscar.sh init` from our release zip, the lanes/cameras/settings re-created from the live
`config.json`, and the 3.5 data kept as a verified dump (and in place until sign-off) rather than
imported.

## Decisions needed before scheduling

1. **History.** The 3.5 observations (sim data since 12 July) will not be visible in 3.11. Options:
   **(a)** keep a verified `pg_dump` + the 3.5 directory, nothing browsable *(recommended)*;
   (b) additionally keep 3.5 startable on demand for look-ups (only with 3.11 stopped: two JVMs do
   not fit in 8 GB); (c) a custom history import, which ORNL explicitly does not provide (days of work).
2. **Address.** 3.11 serves only HTTPS (443, with 80 → HTTPS) through its gateway with a
   self-signed certificate (or an imported one). Pick the hostname clients will use
   (`OSCAR-3-3-6.anthracitered.com`? `oscar.local`?), whether to import a real certificate, and
   confirm 443 instead of `:8282` is acceptable. **Port 443 is required in practice:** ORNL's
   gateway drops non-443 ports from redirects (found on the scratch run).
3. **Cloudflare tunnel.** Its target lives in the Cloudflare dashboard. At cutover it must change
   from (probably) `http://localhost:8282` to `https://localhost:443` with *No TLS Verify* (or the
   origin server name set to the certificate's hostname). Only you can make that change.
4. **MQTT/WebSocket ports 1883/8083.** 3.11 does not publish them; MQTT reaches the viewer through
   the gateway only. No connections were open when checked; confirm nothing external subscribes.
5. **Accounts.** 3.11 has no anonymous access: everyone signs in (session login). `init` sets a new
   admin password; decide which operator accounts to create afterwards (live has only `admin`).
6. **Video retention.** Live keeps full clips 7 days, then decimates to 5 frames.
   3.11 defaults to `timeToRetention: 0` (5 JPEG frames retained as soon as the event closes, plus
   storage-pressure deletion at 85 % disk). Keep 7 days or take ORNL's default?
7. **OCR.** 3.11 adds `alarmsOnly` (default `true`). Live reads every occupancy. Keep reading all, or
   alarms only?
8. **Backups.** `--backup-mode single` needs a backup directory with room for a full snapshot; on
   this one disk that protects against software faults only. Choose `single` to a separate disk/share,
   or `disabled`.
9. **Window.** About 45 minutes of downtime for the cutover itself; more if the rehearsal finds
   anything.

## Phase 1: preparation (no downtime)

1. **Freeze a release.** Tag the parent `ornl-3.11-rollin` (e.g. `v3.11.0-mjd948.1`) after the last
   merge, `npm run build` the viewer, `./gradlew build -x test -x osgi`, keep the zip
   (`build/distributions/oscar-3.11.0.zip`) and its SHA-256.
2. **Config migration script** (`tools/live-upgrade/migrate-config.py`, unit tests alongside). It
   reads the live `config.json` and writes only lane and service settings into a **fresh 3.11
   `config.json`**:
   - lanes keep `name`, `uniqueID` (NSDD1–4, PATROL1, so system UIDs stay the same), `location`,
     `laneOptionsConfig` (RPM host/port, EML), `ocrConfig` (drops `plateAutofillConfidence`, sets
     `alarmsOnly` per decision 7); `subsystems` are left empty so LaneSystem rebuilds its members;
   - **cameras converted**: `remoteHost: "10.235.20.94"` + `streamPath: ":9001/cam1"` →
     `remoteHost: "10.235.20.94:9001"` + `streamPath: "/cam1"` (all four live cameras use the 3.5
     form, which 3.11 turns into `rtsp://10.235.20.94/:9001/cam1` and never connects);
   - asserts lane names are 12 characters or fewer (3.11 refuses longer ones; all five pass);
   - Patrol 1 stays a `MobileDetectorConfig`; the `MobileDetectorConfigForm` admin form is already in
     our standard config;
   - OSCAR service: `webIdApiRoot`, `statsFrequencyMinutes`, video retention per decision 6. Nothing
     else from the 3.5 module list is copied (3.11's database, journal, bucket and MQTT modules
     replace them).
3. **Rehearse on the scratch stack.** Re-init the scratch stack from the frozen zip, apply the
   migrated config with the RPM and RTSP hosts rewritten to the local mocks (never the site
   simulator, which the live node is connected to), and run every check in
   `tools/scratch-verification` plus ORNL's Step-3 live-deployment checks. Time each step.
4. **Viewer layouts.** Anyone with custom pages or layouts in the current viewer exports them
   (Import / Export → Export all pages). 3.11 runs on a new origin (HTTPS) and ORNL clears old
   persisted state once anyway; the export imports into 3.11 (schema v3 converts old seeded pages
   into custom pages).
5. **Disk.** The dump needs room: free space now is 20 GB. Remove the scratch stack's volumes and
   images after the rehearsal (step 3.1 below does this anyway), and the 3.5 `.bak` jars and stale
   config backups can go.

## Phase 2: backup (live keeps running)

1. `docker exec oscar-postgis-container pg_dump -U postgres -Fc -d gis > /srv/oscar-3.5-archive/gis-<date>.dump`
   (consistent online snapshot), then `pg_restore --list` it to verify it is readable, and record its
   size and SHA-256.
2. `tar` the 3.5 `osh-node-oscar` directory without `files/videos` (config, keystores, daily files,
   OCR crops, reports, adjudication uploads, site map) to the same place. Clips stay in place until
   sign-off.
3. Note the current state for the acceptance comparison: lanes online, last occupancy per lane,
   cameras streaming.

## Phase 3: cutover (downtime starts)

1. **Remove the rehearsal stack** (now at `/opt/oscar-rehearsal`): `oscar.sh stop`, then
   `docker compose -p oscar --env-file .env -f compose.yaml down --remove-orphans`,
   `docker volume rm oscar_oscar_state oscar_postgres_data`, stop the simulators
   (`tools/scratch-verification/mockctl.sh stop …`), delete the directory, and remove its `/etc/hosts`
   line. 7 s in rehearsal.
2. **Stop 3.5**: `systemctl stop oscar && systemctl disable oscar`, then `docker stop oscar-postgis-container`.
   Nothing is deleted: `pgdata`, the container and `/opt/oscar/oscar-3.5.0` stay for rollback.
3. **Install 3.11**: unzip the frozen release to `/opt/oscar/oscar-3.11.0`, then run
   `OSCAR_SETUP_ADMIN_PASSWORD=… bash oscar.sh init --non-interactive --hostname <decision 2> --port 443 --timezone UTC --tls-san 10.235.20.56 --skip-hosts-entry --skip-start --backup-mode <decision 8> …`
   (add `--certificate/--private-key` if importing a real certificate). In `.env`, set
   `OSCAR_JAVA_OPTS` to about `-Xms1g -Xmx4g`: 6 GB plus PostgreSQL's 512 MB of shared buffers and the
   gateway does not fit this 8 GB host.
4. `bash oscar.sh start` once so 3.11 writes its standard config. Copy it out with
   `docker cp oscar-oscar-1:/var/lib/oscar/config.json fresh.json`, then run
   `migrate-config.py --live <3.5 config.json> --fresh fresh.json --out config.json` (no host
   rewrites on the real cutover). Stop the oscar container, copy `config.json` into the
   `oscar_oscar_state` volume with a one-shot container (`--user 10001:10001`, mode 600; stage the
   file in a directory Docker can read), and start it again. Wait for `healthy`. If it sticks at
   `starting`, check for ORNL's bucket-service race ("Could not find this OSH node's Bucket
   Service"); one restart clears it.
5. Smoke check from the host: `/healthz`, sign in, all five lanes under Sensors in the admin UI.
   No admin-UI Save is needed: the lanes are in `config.json` already, and a restart reloads them
   (rehearsed).

## Phase 4: acceptance (on the live node)

`tools/live-upgrade/acceptance.mjs` automates the read-only part (lanes and cameras online, no
portal faults on the walker, every camera plays, the walker moves, no page errors):
`OSCAR_BASE=https://<host> PW_FILE=… node acceptance.mjs`.

- ORNL's Step-3 checks against the live hostname: TLS gateway, 401 for anonymous, ConSys systems
  and datastreams, all eight viewer routes, admin UI (`tools/scratch-verification` README).
- Dashboard: five lane cards online. Patrol 1 shows no portal-fault icons. Occupancies arrive from
  the site simulator, and the alarm table and sound work.
- Each of the four cameras plays in Lane View. OCR results appear on new events.
- Map: Patrol 1's walker marker moves. Its unadjudicated alarms show, and one test adjudication
  clears its marker. **Use Code 9 (test)**: adjudications are permanent.
- `oscar.sh archive status` / `archive verify`; `oscar.sh backup` + `backup-verify` if enabled.
- Restart the oscar container once and confirm all five lanes come back (the config persisted).

## Phase 5: repoint access

- Cloudflare tunnel target (decision 3), bookmarks/kiosks to the new HTTPS URL, and the TLS
  certificate (`tls/server.crt`) installed on every client workstation unless a real certificate
  was imported.
- Create operator accounts (decision 5).
- Import exported viewer pages (Phase 1.4).

## Phase 6: retire 3.5 (after a sign-off period, e.g. 7 days)

- Keep the verified dump and tarball (decision 1); then delete `/opt/oscar/oscar-3.5.0/pgdata`
  (+22 GB), `files/videos`, the `oscar-postgis-container` container and the `oscar-postgis:latest`
  image, and the `oscar.service` unit.
- Update memory/docs: the live node is a Compose deployment at `/opt/oscar/oscar-3.11.0`;
  `deploy-oscar-viewer` no longer applies (the viewer is inside the `oscar:3.11.0` image; updates
  are new releases through `oscar.sh upgrade`).

## Rollback (any time before Phase 6)

`bash /opt/oscar/oscar-3.11.0/oscar.sh stop` → `docker start oscar-postgis-container` →
`systemctl enable --now oscar`. 3.5 comes back on `:8282` with its database exactly as it was at
cutover; 3.11's ports (443/80) and volumes do not collide with it. Revert the Cloudflare target.
Data recorded by 3.11 in the meantime stays in its volumes and is not visible to 3.5.

## Known 3.11 behaviours to expect (from the scratch run)

- RS-350 WebID can fail to attach at startup (ORNL race); a restart of that lane re-attaches it.
- Portal RPMs no longer give up after about 2 minutes offline (our lane recovery supervisor), and
  the D5 driver now reconnects too.
- Live video retries on its own after a camera drop.
- Mobile GPS (`location`) is not in ORNL's Parquet allowlist, so it stays in hot PostGIS. That is
  fine at this scale.

## Rehearsal results (2026-11-17, on this host, live node running alongside)

Release: parent `4b65507`, modules `3fe11ea8`, viewer `44ee7b1`; `oscar-3.11.0.zip` SHA-256
`c7ead736d5181956…`. Installed at `/opt/oscar-rehearsal/oscar-3.11.0` as `oscar-rehearsal.local:443`,
`-Xmx4g`, backups disabled. Input was a copy of the **live** `config.json`; RPM endpoints were rewritten to
local simulators on the live ports (10100–10103, 10110); cameras stayed on the shared RTSP box.

| step | result | time |
|---|---|---|
| 3.1 remove the previous 3.11 stack | done; live node unaffected (HTTP 200 throughout) | 7 s |
| 3.3 unzip + `init` | done (Docker build layers cached; a cold image build takes several minutes more) | 5 s + 26 s |
| 3.4 first start | healthy | 46 s |
| 3.4 migrate config | 5 lanes, 4 cameras converted, OCR `plateAutofillConfidence` dropped, service settings + 7-day retention carried | <1 s |
| 3.4 apply + start | healthy; only warning is ORNL's RS-350 WebID startup race | 27 s |
| 4 ORNL Step-3 checks | pass (TLS gateway, 401 anonymous, ConSys, 8 viewer routes, admin) | ~1 min |
| 4 `acceptance.mjs` | pass: 4 portal lanes and cameras online, every camera plays in Lane View, Patrol 1 online with no portal faults and moving on the map, no page errors | ~2 min |
| 4 data | occupancies on all four portal lanes; OCR results on each, including non-alarm vehicles (all-occupancies setting works) | after ~6 min |
| 4 archive status / verify | pass | |
| 4 restart persistence | `oscar.sh restart` → healthy in 54 s, five lanes in `config.json`, acceptance passes again | 54 s |

**Measured machine time for Phase 3 is under 3 minutes**; a 30-minute window leaves room for the human
steps (Cloudflare, certificates, sign-off). With both JVMs running (3.5 at 6 GB, 3.11 at 4 GB) the
host held up for the rehearsal, but run them together only briefly.

Not rehearsed: the `pg_dump` of the live database (Phase 2 reads the live node; size and duration
unknown, expect a few GB compressed from the 22 GB cluster); the Cloudflare change; importing a real
certificate; `--backup-mode single`; a cold Docker image build; Patrol 1 alarm occupancies (the
simulated walker had not reached a hotspot; covered earlier on the scratch stack).


## Cutover results (2026-11-17, executed)

Decisions taken (plan defaults): **1** (a) verified dump + 3.5 directory kept, no history import;
**2** `https://oscar-3-3-6.anthracitered.com` on 443, self-signed, SANs `10.235.20.56` and
`OSCAR-3-3-6`; **4** no MQTT clients were connected to 1883/8083, so they were dropped;
**5** `admin` only (password in `/root/oscar-3.11-admin-password.txt`, mode 600); **6** 7-day
video retention; **7** OCR on every occupancy; **8** backups disabled (single disk).
**3 (Cloudflare) is still to do**, along with Phase 5 client steps.

| step | result | time (UTC) |
|---|---|---|
| 1.1 release | parent tag `v3.11.0-mjd948.1` (81caa36), zip SHA-256 `c7ead736…` | |
| 3.1 rehearsal stack removed | done before the backup, to free disk | 12:14 |
| 2 backup | `/srv/oscar-3.5-archive/`: `gis-2026-11-17.dump` 642 MB in 2 min 31 s (`pg_restore --list` reads 16 tables incl. `obs`), node tarball 568 MB, `config-3.5.json`, `SHA256SUMS` | 12:15–12:18 |
| 3.3 unzip + init | done while 3.5 still ran (init binds no ports); heap `-Xmx4g` with ORNL's other JVM flags kept | 14 s |
| 3.4 first start | healthy, standard config | 53 s |
| 3.4 migrate | 5 lanes, 4 cameras converted, 7-day retention, OCR all occupancies | <1 s |
| **downtime start** | `oscar` disabled and stopped, `oscar-postgis-container` stopped (restart policy set to `no`) | 12:19:59 |
| 3.4 apply + start | the first copy failed (staging dir not readable by uid 10001), redone with a 10001-owned dir | |
| 3.4 health | **unhealthy**: see the readiness defect below. The gateway served throughout (401 for anonymous) | 12:23 |
| hotfix | modules `a3325cfd`, overlay image (`overlay/Dockerfile`, base tagged `oscar:3.11.0-mjd948.1`), `oscar.sh restart` → healthy, ready marker present | 12:30:43 |
| 4 `acceptance.mjs` (portal lanes) | pass: 4 RPMs and cameras online, video plays in every Lane View, no page errors | |
| 4 ORNL Step-3 checks | pass (308 redirect, TLS `/healthz` and headers, 401 anonymous, ConSys systems and datastreams, 8 viewer routes, admin UI) | |
| 4 data | occupancies and `vehicleOcr` results on all four portal lanes within minutes | |
| 4 archive status / verify | pass (empty archive, as expected on a fresh deployment) | |

**Downtime:** about 10 minutes of a usable but unhealthy node (12:20–12:30), all of it the
readiness defect; under 1 minute otherwise.

**Readiness defect found at cutover.** The site simulator's RS-350 (10.235.20.94:10110) and D5
(10111) were not listening. Our RPM recovery supervisor restarts the failed RS-350, and each
attempt holds it in `STARTING` for the driver's whole connection loop (about 100 s); ORNL's
`ApplicationReadiness` read that as a start in flight and withdrew `/tmp/oscar-ready`, so one
unreachable detector kept the node unhealthy and `oscar.sh start` failed. Fixed in modules
`b5547e82` (merged as `a3325cfd`): the supervisor reports recovery, `LaneSystem` exposes it through
`IAutoStartDispatchStatus.isMemberUnderRecovery`, and readiness treats such a member as settled.
Tests: `RpmRecoverySupervisorTest` (7), `ApplicationReadinessTest` (11). The rehearsal missed it
because every simulator was up; the next release zip must include it (the live image is the
`.1` image plus this overlay).

**After cutover (same day):** the viewer's Video Stream widget showed ORNL's fixed 500 px player
inside a shorter frame (black, scroll to see the picture). Fixed in viewer `0d7ab80` (merged as
`90e6182`): opt-in `fillHeight` on `VideoMedia`/`HLSVideoComponent`, set by the widget; Lane View
keeps 500 px. Deployed in the same overlay image (the viewer `web/` replaced, ORNL's
`video-guides` kept); `check-video-fit.mjs` passes on the live node.

**Still open:** Patrol 1 is offline until the site's RS-350 simulator is back (it will reconnect
by itself); Cloudflare tunnel target (decision 3); client certificate trust and bookmarks; viewer
page imports; Phase 6 retirement after sign-off.

## Update to 3.11.10 (ORNL merge): plan and rehearsal (2026-11-23)

The live node is now a Compose deployment, so this is ORNL's supported **clean sibling-directory
upgrade** (`oscar.sh upgrade`), not a rebuild: same volumes, data and accounts kept.

### Rehearsal

Release: parent `50a83b1` (modules `92f519f6`, viewer `bd8581d`), `oscar-3.11.10.zip` SHA-256
`fff276c4b41fbc1d…`. ORNL's compose hard-codes the project name, external volume names and port 80,
so a second stack cannot share the live Docker daemon: the rehearsal ran in a privileged
Docker-in-Docker container (`docker:27-dind`, capped at 3.5 GB, 172.17.0.2 as
`oscar-rehearsal.local`) with ORNL's scripts unmodified. It started from an exact copy of live:
the `v3.11.0-mjd948.1` zip (`c7ead736…`) plus the live overlay image, and the live `config.json`
(accounts included) with only the five RPM endpoints pointed at local simulators.

| step | result | time |
|---|---|---|
| baseline on the live copy | acceptance passes (5 lanes, cameras, video, Patrol 1 moving), occupancies recorded | |
| extract 3.11.10 beside, copy `.env`/`secrets/`/`tls/`, add `OSCAR_GUI_UPDATE=disabled` | volumes already labelled; no adoption needed | <1 min |
| `oscar.sh upgrade` | images built, containers recreated from the new dir, healthy | **81 s** |
| first run of ORNL's endpoint sync on the old config | 5 lanes intact; sync markers persisted | |
| `acceptance.mjs` | pass, incl. Patrol 1 | |
| ORNL 3.11.10 Step-3 checks | pass | |
| `check-custom-pages`, `check-video-fit` | pass | |
| history | all pre-upgrade occupancies present, new ones arriving | |
| archive status / verify | pass | |
| `oscar.sh restart` | healthy | 53 s |
| System Update page | `guiUpdateEnabled: false`, version 3.11.10, no host agent installed | |
| **rollback**: `stop` in 3.11.10, `start` in 3.11.0 | healthy on the migrated volumes, acceptance passes, data intact | 5 s + 48 s |
| upgrade again (idempotent) | healthy, acceptance passes | 58 s |

Harness fix: 3.11.10's login page adds "Sign in with a passkey", so the sign-in button locator is
now exact.

### Found during the rehearsal: live disk pressure (action needed)

ORNL's storage-pressure retention deletes media when the disk passes **85%** until it is back at
80%. The live disk crossed 85% on **2026-11-20**; since then the live node has run 1,813 cleanups,
deleting **OCR evidence crops only** (1,200 at first, then each new crop shortly after it was
written). No clips or events were deleted ("inspecting 0 media sets" throughout). The rehearsal
pushed the disk to 94%; pruning Docker build caches and the dropped packaging's builder images
(Wine/Electron, InnoSetup, RockyLinux; re-downloadable) brought it to 79%, under the threshold.
The lasting fix is Phase 6: the retired 3.5 data is 22 GB `pgdata` + 5 GB `files` (the verified
dump and tarball in `/srv/oscar-3.5-archive` stay).

### Live procedure

1. Disk well under 85% (Phase 6 retirement of 3.5 data recommended first).
2. `unzip oscar-3.11.10.zip -d /opt/oscar/`; copy `.env`, `secrets/`, `tls/` from `oscar-3.11.0`;
   append `OSCAR_GUI_UPDATE=disabled` (keeps ORNL's GitHub updater from replacing this fork build).
3. `cd /opt/oscar/oscar-3.11.10 && bash oscar.sh upgrade`; the image build happens before the stop,
   so downtime is about a minute, plus up to ~100 s if a detector is offline (readiness waits out
   its first connection loop).
4. `acceptance.mjs`, ORNL Step-3 checks, `check-video-fit.mjs` against the live hostname.
5. Rollback: `bash oscar.sh stop` in `oscar-3.11.10`, `bash oscar.sh start` in `oscar-3.11.0`
   (rehearsed). Keep `oscar-3.11.0` until sign-off.

### Executed on the live node (2026-11-23)

1. **3.5 retired (Phase 6):** `oscar-postgis-container`, the `oscar-postgis:latest` image, the
   `oscar.service` unit and `/opt/oscar/oscar-3.5.0` (22 GB `pgdata`, 5 GB files) deleted; the
   verified dump, tarball and config in `/srv/oscar-3.5-archive` re-checked against `SHA256SUMS`
   first and kept. Disk 79% → **44%**.
2. **Upgrade:** `/opt/oscar/oscar-3.11.10` from `oscar-3.11.10.zip` (`fff276c4…`), `.env` identical
   to 3.11.0 plus `OSCAR_GUI_UPDATE=disabled`; `oscar.sh upgrade` 23:11:51–23:15:24 UTC (3 min 33 s,
   image build while 3.11.0 served; downtime about 2.5 min, longer than rehearsed because readiness
   waited out Patrol 1's unreachable RS-350 at the site simulator).
3. **Checks (no sign-in):** `/healthz` ok, 308 to HTTPS, anonymous API 401, login page 200, tunnel
   host header 200; all containers from the new directory (`oscar:3.11.10`, `oscar-postgis:3.11.10`,
   nginx 1.30.7); all four portal lanes, RPMs and cameras started; archive verify passes, 2,880,279
   archived observations in 930 objects unchanged; hot rows 3,685 → 5,004 (new data arriving); OCR
   completed on a new occupancy; no storage-pressure activity.
4. **Signed-in checks (run afterwards):** `acceptance.mjs` (four portal lanes and cameras online,
   video plays in every Lane View, no page errors; Patrol 1 skipped, its detector is down at the
   site), `check-video-fit.mjs` and ORNL's 3.11.10 Step-3 checks all pass. The admin password is
   unchanged (`/root/oscar-3.11-admin-password.txt`); one API probe returned 401 before the upgrade,
   but form and basic sign-in both work with it.

Rollback until sign-off: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.10`, then
`bash oscar.sh start` in `/opt/oscar/oscar-3.11.0` (rehearsed; its `oscar:3.11.0` overlay image is
kept). 3.5 is no longer a rollback target.

## Widgets for every ORNL view: live deployment (2026-11-24)

Viewer `f3bb4d9` (parent `v3.11.10-mjd948.2`), backend modules unchanged; zip SHA-256 `c56e150c…`.
Same-version update, so the release went to a uniquely named sibling directory
`/opt/oscar/oscar-3.11.10-mjd948.2` (`.env`, `secrets/`, `tls/` copied; `.env` identical), and the
images it replaces were tagged first as `oscar:3.11.10-mjd948.1` / `oscar-postgis:3.11.10-mjd948.1`.
`oscar.sh upgrade` 00:14:12–00:17:34 UTC, downtime about 2.5 min (Patrol 1's RS-350 still offline
at the site, so readiness waits out its first connection loop).

Checks on live: `check-view-widgets.mjs` (`RS350_LANE=""`, Patrol 1 offline; spectra verified in
the rehearsal against the simulator), `check-custom-pages`, `check-video-fit`, `acceptance.mjs`
and ORNL Step-3, all pass. The Event Details widget showed a live Memorial Ave alarm with chart,
video, occupancy overview and daily file. Its OCR crop (2026-11-23) returned 404: crops from
2026-11-20 to the 2026-11-23 disk fix were removed by storage-pressure cleanup (none left for
20–22 Nov, 69 for 23 Nov); crops since the fix are kept.

Rollback: `bash oscar.sh stop` in `oscar-3.11.10-mjd948.2`, `docker tag oscar:3.11.10-mjd948.1
oscar:3.11.10 && docker tag oscar-postgis:3.11.10-mjd948.1 oscar-postgis:3.11.10`, then
`bash oscar.sh start` in `/opt/oscar/oscar-3.11.10`.

## Editable main pages: live deployment (2026-11-24)

ORNL's main sidebar pages (Dashboard, Events, State of Health, Map, National, Report Generator,
Alarm Transfer, and Lane View, which has an RS-350 variant) now open built-in editable widget pages.
A sidebar switch "Editable main pages" (per browser, default on) goes back to ORNL's originals.
Viewer `8aef021`, parent tag `v3.11.10-mjd948.3`, zip SHA-256 `fda91160…`. Release dir
`/opt/oscar/oscar-3.11.10-mjd948.3`; the replaced images were tagged `oscar:3.11.10-mjd948.2` /
`oscar-postgis:3.11.10-mjd948.2` first. `oscar.sh upgrade` 01:20:02–01:23:33 UTC (downtime about
2.5 min; Patrol 1 offline at the site).

Rehearsed in dind with the live config and simulators: `check-main-pages` (all sidebar entries,
typed ORNL addresses, lane click, RS-350 swap with Patrol 1 spectra, edits survive reload, Reset,
no Delete, switch off and on), `check-view-widgets`, `check-custom-pages`, `check-column-prefs`,
`check-video-fit`, `acceptance`: all pass, after fixing a real bug the rehearsal found (Reset
dropped a main page's marker). On live, the same checks pass (`RS350_LANE=""`).

Rollback: `bash oscar.sh stop` in `oscar-3.11.10-mjd948.3`, re-tag `oscar:3.11.10-mjd948.2` and
`oscar-postgis:3.11.10-mjd948.2` as `:3.11.10`, `bash oscar.sh start` in
`/opt/oscar/oscar-3.11.10-mjd948.2`. Without a rollback, the switch alone restores ORNL's pages for
anyone who wants them.

## One sidebar list of widget dashboards: live deployment (2026-11-24)

The sidebar has two sections: every widget dashboard (the built-in ones first, the user's after,
Add last) and the fixed settings pages. Built-in dashboards can be renamed and deleted (with a
confirmation); the "Editable main pages" switch is gone. Dashboards open at
`/dashboard/?name=<slug>`; old `/custom-page/?id=` links redirect. A deleted built-in's ORNL route
(a lane click, an alarm notification) opens ORNL's original page until a dashboard made from the
same layout takes it back; home falls back to the first dashboard. Saved layouts migrate to schema 4.

Viewer `068bddc`, parent tag `v3.11.10-mjd948.4` (`26e855a`), zip `oscar-3.11.10-mjd948.4.zip`
SHA-256 `2244c971…`. Release dir `/opt/oscar/oscar-3.11.10-mjd948.4` (`.env` identical, `secrets/`
and `tls/` copied); the replaced images were tagged `oscar:3.11.10-mjd948.3` /
`oscar-postgis:3.11.10-mjd948.3` first. `oscar.sh upgrade` 13:57:58–14:01:36 UTC.

No dind rehearsal: the change is viewer-only, so the build was checked before deploying through
`tools/scratch-verification/verify-proxy.mjs` (the new export served locally, everything else
passed to the live gateway). `check-main-pages`, `check-custom-pages` and `check-view-widgets` all
pass, and a real schema-3 saved state from the deployed build (a user page, switch set to ORNL)
migrated with the page kept and the switch dropped. On live after the upgrade: the served
`/dashboard/` bundle matches the verified build; `check-main-pages`, `check-custom-pages` and
`acceptance.mjs` (4 portal lanes online, live video) pass.

Opened by raw IP (`https://127.0.0.1`), the sign-in page logs one console 400. That is ORNL's
passkey options call (`/login/webauthn/options`), which refuses IP addresses; by hostname it is
clean. Not related to this release.

Rollback: `bash oscar.sh stop` in `oscar-3.11.10-mjd948.4`, re-tag `oscar:3.11.10-mjd948.3` and
`oscar-postgis:3.11.10-mjd948.3` as `:3.11.10`, `bash oscar.sh start` in
`/opt/oscar/oscar-3.11.10-mjd948.3`. The older viewer keeps dashboards saved by this release, but
brings back deleted built-ins, restores their original names and lists them under ORNL's menu again.

## Update to 3.11.11 (ORNL merge): live deployment (2026-11-24)

ORNL 3.11.11 merged into the rollin branches (parent `bde0652`, osh-core `c7e43068`, modules
`97611077`, viewer `38219716`, osh-addons `06cb2813`; details in `ROLL_IN_TRIAGE.md`). It adds the
Event Log visited-page cache and backward prefetch, `phenomenonTime`-bounded live alarm lookups,
the PostGIS boolean alarm prefilter and `FederatedObsStore` offset pushdown. No schema or storage
script changes, so 3.11.10 stays a safe rollback target. Parent tag `v3.11.11-mjd948.1`, zip
`oscar-3.11.11-mjd948.1.zip` SHA-256 `43ebe9d47267b358…` (viewer chunks and the PostGIS, core and
service jars checked against the merged build).

**Rehearsal** (dind, `docker:27-dind` capped at 3.5 GB, 172.17.0.2 as `oscar-rehearsal.local`):
the live `v3.11.10-mjd948.4` zip with the live `config.json`, its 11 RPM endpoints pointed at
host simulators 10100–10103/10110 (cameras left on the site simulator).

| step | result | time |
|---|---|---|
| baseline `acceptance.mjs` | pass, incl. Patrol 1 (simulated RS-350) | |
| copy `.env`/`secrets/`/`tls/` into the 3.11.11 dir, `oscar.sh upgrade` | `oscar:3.11.11` from the new dir, `OSCAR_VERSION` set from the release, GUI updater still disabled | 81 s (`/healthz` down ~25 s) |
| `acceptance.mjs`, history | pass; observations 2,040 → 4,566 | |
| `check-event-log-paging` (new), `check-main-pages`, `check-view-widgets` (Patrol 1 spectra), `check-custom-pages`, `check-video-fit`, `check-column-prefs` | all pass | |
| Step-3 checks (308 to HTTPS, anonymous 401, ConSys 200, all viewer routes, admin), `archive verify` | pass | |
| **rollback**: `stop` in 3.11.11, `start` in 3.11.10 | healthy, acceptance passes, data intact | 6 s + 48 s |
| upgrade again | healthy, acceptance passes | 56 s |

Rehearsal container, its volume, the rehearsal dir (live accounts), the hosts entry and the
simulators were removed afterwards.

**Live:** `/opt/oscar/oscar-3.11.11-mjd948.1` (`.env`, `secrets/`, `tls/` copied, identical);
`oscar.sh upgrade` 14:58:52–15:02:37 UTC, `/healthz` down 14:59:43–15:02:04 (about 2 min 20 s;
readiness waits out Patrol 1's RS-350, still down at the site). The images are new tags
(`oscar:3.11.11`, `oscar-postgis:3.11.11`), so nothing was re-tagged. Checks on live: 308, 401
anonymous, ConSys 200, `/login` 200 for the tunnel hosts, all viewer routes 200;
`acceptance.mjs` (four portal lanes, cameras and video; `MOBILE=""`), `check-event-log-paging`
(back to a visited page in 93 ms, no 5xx), `check-main-pages`, `check-custom-pages`,
`check-video-fit`, `check-view-widgets` (`RS350_LANE=""`) all pass; `archive verify` passes;
occupancies from before the upgrade (14:30–14:58), the previous day and after it are all
queryable for all four portal lanes (the 14:30 hot partition rolled into the archive at 15:00 as
usual); OCR running; no storage-pressure activity. Disk 72% after the build (ORNL deletes media at
85%).

Startup log noise, all from Patrol 1's offline RS-350: the comm-provider retries, the RPM recovery
supervisor restarting it, and one `WebIdHelper` NullPointerException ("Failed to create
WebId/Occupancy subscription", `DefaultSystemRegistry.getDatabase` with a null UID) because the
lane's occupancy subsystem never initialised. Not from this release (3.11.11 changes no lane code).

Rollback: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.11-mjd948.1`, then `bash oscar.sh start`
in `/opt/oscar/oscar-3.11.10-mjd948.4` (its `oscar:3.11.10` images are untouched; rehearsed).

## New users can sign in: live deployment (2026-11-24)

New accounts could not get in: every QR invite the Users page showed returned 410 ("invalid,
expired, or already used"), the temporary password from Reset password never worked, and sign-in
was case-sensitive (`mike` for `Mike`). Cause: osh-core's mutable `HandlerCollection` passed every
request to every handler, and the viewer's root file server wraps its context in a security
handler that sees every path, so `BasicSessionAuthenticator` ran each `/sensorhub/session` call
twice. The second pass minted another invite (revoking the one returned) and reset the password
again (replacing the one shown). Account creation itself was safe (its second pass fails with
"already exists"). Fixes: osh-core `03286d8f` (stop dispatching once a handler answers), modules
`d32712bf` (answer each request once; any-case usernames; case-only duplicates refused), viewer
`9fefaef` (the banner's QR follows the newest invite). Parent `c0c3166`, tag `v3.11.11-mjd948.2`,
zip `oscar-3.11.11-mjd948.2.zip` SHA-256 `100ffe483f085c0c…`. New read-only/self-cleaning checks:
`check-user-onboarding.py`, `check-gateway-routes.sh`.

**Rehearsal** (dind, `docker:27-dind` capped at 3.5 GB, 172.17.0.2 as `oscar-rehearsal.local`):
the live `v3.11.11-mjd948.1` zip, `.env`/`secrets/`/`tls/` copied from live, the live `config.json`
seeded into fresh labelled volumes (ORNL's upgrade migration needs an existing `config.json`), its 11
RPM endpoints pointed at host simulators 10100–10103/10110.

| step | result | time |
|---|---|---|
| baseline `acceptance.mjs` | pass, incl. Patrol 1 (simulated RS-350) | |
| baseline `check-user-onboarding.py` (control) | reproduces live: row invite 410, reset password 401 in any case, case-only duplicate created | |
| tag `:3.11.11-mjd948.1`, new sibling dir, `oscar.sh upgrade` | new `oscar:3.11.11` from the new dir; PostGIS image byte-identical | 74 s (`/healthz` down ~22 s) |
| `check-user-onboarding.py` | 13/13 pass | |
| `check-gateway-routes.sh` (308, 401, ConSys Basic + cookie, session API both paths, admin console, all 19 viewer routes) | pass | |
| `acceptance`, `check-main-pages`, `check-view-widgets` (Patrol 1 spectra), `check-custom-pages`, `check-video-fit`, `check-event-log-paging`, `check-column-prefs` | all pass | |
| node log | only the usual startup warnings | |
| **rollback**: `stop` in `-mjd948.2`, re-tag `-mjd948.1` images as `:3.11.11`, `start` in `-mjd948.1` | healthy on the old image, acceptance passes | 5 s + 48 s |

The second re-upgrade was skipped (the disk was at 81% with the rehearsal's 6.4 GB; ORNL deletes
media at 85%). Rehearsal container, volume, dir (live accounts), hosts entry and simulators were
removed before the live upgrade (disk back to 73%).

**Live:** `/opt/oscar/oscar-3.11.11-mjd948.2` (`.env`, `secrets/`, `tls/` copied, identical); the
replaced images were tagged `oscar:3.11.11-mjd948.1` / `oscar-postgis:3.11.11-mjd948.1` first.
Before it, the admin had deleted the broken Mike and Test accounts (16:05), so only `admin` was
left and `config.json` was current. `oscar.sh upgrade` 16:14:13–16:17:45 UTC, `/healthz` down
16:14:51–16:17:12 (about 2 min 20 s; readiness waits out Patrol 1's RS-350, still down at the
site). On live the PostGIS image was rebuilt with a new ID (same sources). Checks on live:
`check-user-onboarding.py` 13/13 (probe account removed), `check-gateway-routes.sh` all pass,
`/login` 200 for both tunnel hosts, `acceptance.mjs` (four portal lanes, cameras and video;
`MOBILE=""`), `check-event-log-paging`, `check-main-pages`, `check-custom-pages`,
`check-video-fit`, `check-view-widgets` (`RS350_LANE=""`) all pass; `archive verify` passes; every
lane module started; log errors only from Patrol 1's offline RS-350 (as in 3.11.11); no
storage-pressure activity. Disk 78%.

Rollback: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.11-mjd948.2`, `docker tag
oscar:3.11.11-mjd948.1 oscar:3.11.11 && docker tag oscar-postgis:3.11.11-mjd948.1
oscar-postgis:3.11.11`, then `bash oscar.sh start` in `/opt/oscar/oscar-3.11.11-mjd948.1`
(rehearsed). The older release brings the double-run bug back.

## A late detector no longer strands its lane: live deployment (2026-11-24)

The node restarted at 16:15 (the sign-in deploy) while Patrol 1's RS-350 was down. SensorSystem
gives each auto-start member 10 s, so "Cannot start subsystem 'Patrol 1 - Occupancy'". At 17:07
the RPM recovery supervisor brought the detector back, and LaneSystem re-ran the occupancy
process's `init()` but nothing started it. Patrol 1 recorded nothing and `/tmp/oscar-ready` stayed
withdrawn (container unhealthy) until a manual `oscar.sh restart` at 18:47. The 16:15 notes above
("every lane module started") missed it. Fix: modules `b1ec3cdb` (`OccupancyProcessStarter`
starts the process once the lane's auto-start pass is over), parent `b17ab8d`, tag
`v3.11.11-mjd948.3`, zip `oscar-3.11.11-mjd948.3.zip` SHA-256 `34de8e962e43c801…` (viewer
byte-identical to `-mjd948.2`).

**Disk first:** 82% before the build. With the user's OK, deleted the superseded installs
(`oscar-3.11.0`, `oscar-3.11.10`, `-3.11.10-mjd948.2/.3`), their images (`oscar:3.11.0*`,
`oscar:3.11.10-mjd948.1/2/3` and the PostGIS tags), and old zips (3.11.0, 3.11.10-mjd948.1/2,
3.5.0, 3.6.0-rc.1). That brought the disk to 71%.

**Rehearsal** (dind, `docker:27-dind` capped at 3.5 GB, 172.17.0.2). The live `config.json` was
seeded into fresh labelled volumes, its 11 RPM endpoints and 6 sync markers pointed at host
simulators 10100–10103/10110, with `OSCAR_ARCHIVE_DIR` and `-Xmx1600m` set for the rehearsal.

| step | result |
|---|---|
| baseline `-mjd948.2`, all simulators up | healthy; Patrol 1 occupancy started, dailyFile at 1 Hz |
| **control**: RS-350 simulator off → `oscar.sh restart` → "Cannot start subsystem 'Patrol 1 - Occupancy'" → simulator on | supervisor recovered the RPM in 5 s; occupancy process **initialized, never started**, dailyFile stale, ready marker **absent** (reproduces live) |
| tag `:3.11.11-mjd948.2`, `oscar.sh upgrade` in `-mjd948.3` | 67 s, healthy, fix class in the running jar |
| **fix**: same late-detector run | "Starting occupancy process Patrol 1 - Occupancy after its detector came up" 1 ms after init; dailyFile fresh; ready marker present; no "already started" warnings on a normal boot |
| **rollback**: `stop` in `-mjd948.3`, re-tag `-mjd948.2` images, `start` in `-mjd948.2` | 6 s + 49 s, healthy on the old image |

Rehearsal container, volume, dir (live accounts) and simulators were removed before the live upgrade.

**Live:** `/opt/oscar/oscar-3.11.11-mjd948.3` (`.env`, `secrets/`, `tls/` copied, identical). The
replaced images were tagged `oscar:3.11.11-mjd948.2` / `oscar-postgis:3.11.11-mjd948.2` first.
`oscar.sh upgrade` ran 20:05:36–20:07:18 UTC, with `/healthz` down 20:06:11–20:06:45 (34 s; the
RS-350 was up). Checks on live:
- fix class in the running jar; every lane module started, including `Patrol 1 - Occupancy`;
  Patrol 1 dailyFile fresh; ready marker present; 0 ERROR lines since the upgrade;
- `acceptance.mjs` with `MOBILE="Patrol 1"`: four portal lanes, cameras and video, Patrol 1
  online, walker moving;
- ORNL's Step-7 route/heading loop; `check-event-log-paging`; `check-gateway-routes.sh` 29/29;
  `archive verify`. Disk 76%.

Known gap (pre-existing, not this fix): `WebIdHelper` waits only 5 s for the occupancy process, so
after a late detector WebID analysis stays unattached for that lane until the next restart
("Failed to create WebId/Occupancy subscription").

Rollback: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.11-mjd948.3`, `docker tag
oscar:3.11.11-mjd948.2 oscar:3.11.11 && docker tag oscar-postgis:3.11.11-mjd948.2
oscar-postgis:3.11.11`, then `bash oscar.sh start` in `/opt/oscar/oscar-3.11.11-mjd948.2`
(rehearsed).

## WebID and OCR re-attach after a late detector: live deployment (2026-11-24)

LaneSystem's occupancy helpers bind to the occupancy producer at lane start. `WebIdHelper` waits 5 s
and `OcrHelper` 10 s for it to reach STARTED, and both give up at once when it is in error
(`waitForState` rethrows the module's error). So after a detector that was offline at boot came
back, the RS-350 lane ran without WebID ("Failed to create WebId/Occupancy subscription") and a
portal lane without vehicle OCR ("OCR inactive on lane") until the next restart. Fix: modules
`61cbdf00`. Each helper reports whether it attached; when the occupancy producer reaches STARTED
after the lane's auto-start pass, the lane re-creates the helpers that gave up. EML is re-attached
on portal lanes only, since on RS-350 lanes it never subscribed before. Parent `d138abc`, tag
`v3.11.11-mjd948.4`, zip SHA-256 `6dab6031382152ed…`.

**Rehearsal** (dind, as for -mjd948.3), RS-350 (Patrol 1) **and** Rapiscan 10100 (Marshall)
simulators off at boot, then back:

| run | result |
|---|---|
| control on `-mjd948.3` | Marshall "OCR inactive" and Patrol 1 "Failed to create WebId" stay so after both RPMs recover |
| first `-mjd948.4` build, normal boot | all helpers attach, but a spurious "Re-attached EML" on Patrol 1 → EML re-attach limited to portal lanes, rebuilt |
| final `-mjd948.4`, normal boot | no re-attach lines |
| final `-mjd948.4`, late detectors | "Re-attached WebID … Patrol 1" + both WebID subscriptions; "Re-attached vehicle OCR … Marshall" + OCR subscription; readiness present |
| rollback to `-mjd948.3` | 5 s + 53 s, healthy |

**Live:** `/opt/oscar/oscar-3.11.11-mjd948.4`; replaced images tagged `:3.11.11-mjd948.3` first;
`oscar.sh upgrade` ran 20:48:35–20:50:23 UTC, with `/healthz` down 20:49:18–20:49:52 (34 s). Checks:
- WebID subscribed on Patrol 1, OCR subscribed on all four portal lanes, nothing re-attached (normal
  boot), every lane module started, 0 ERROR lines;
- `acceptance.mjs` (Patrol 1 included), Step-7 routes, `check-event-log-paging`,
  `check-gateway-routes.sh` 29/29, `archive verify`.

The disk reached 81% after the build; `docker builder prune -f` (21.9 GB of unused build cache)
brought it to 59%.

Rollback: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.11-mjd948.4`, `docker tag
oscar:3.11.11-mjd948.3 oscar:3.11.11 && docker tag oscar-postgis:3.11.11-mjd948.3
oscar-postgis:3.11.11`, then `bash oscar.sh start` in `/opt/oscar/oscar-3.11.11-mjd948.3`.

## Archive query slots leaked by WebID lookups: live deployment (2026-11-25)

Symptom: the dashboard Alarm Table showed "Events could not be loaded" from 00:39 UTC; every
history query failed with `DuckDB session capacity is busy for operation cold-query after 30
seconds`. The node allows 2 DuckDB sessions (`duckDbMaximumConcurrentSessions`), and a session is
returned only when the store's result stream is closed. `WebIdHelper` looked up observation keys
with `selectKeys(filter).findFirst().get()` and never closed the stream, so each empty WebID match on
Patrol 1 that reached the cold tier kept a session (leaks at 23:29:57 and 00:39:25, visible as
leftover `cold-query-<uuid>` dirs in `/var/lib/oscar/duckdb-tmp`). The mjd948.4 re-attach made the
helper active on Patrol 1. Not related to the second cameras added to each lane the same evening.

Fix: modules `4d4710f2` (try-with-resources, missing match logged as a warning), parent `c6e8ff0`,
tag `v3.11.11-mjd948.5`, zip SHA-256 `f1d78f4538da2894…`. No dind rehearsal: a module-only change
of two lookups; rollback is unchanged.

**Live:** `/opt/oscar/oscar-3.11.11-mjd948.5`; replaced images tagged `:3.11.11-mjd948.4` first;
`oscar.sh upgrade` ran 00:58:53–01:00:42 UTC. Checks: fix class in the running jar, no leftover
DuckDB session dirs, the alarm-table query returns 200 with all 48 unadjudicated alarms, a 7-day
per-datastream query returns 200 in 0.09 s, WebID subscribed on Patrol 1, 0 ERROR lines. Disk 69%.

Rollback: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.11-mjd948.5`, `docker tag
oscar:3.11.11-mjd948.4 oscar:3.11.11 && docker tag oscar-postgis:3.11.11-mjd948.4
oscar-postgis:3.11.11`, then `bash oscar.sh start` in `/opt/oscar/oscar-3.11.11-mjd948.4`.

## Update to 3.11.15 (ORNL merge): live deployment (2026-11-25)

ORNL 3.11.12–3.11.15 merged into the rollin branches (parent `1ce8503`, modules `fce581ea`,
osh-core `618d8389`, viewer `c21dab2`, osh-addons `c206a0a1`, video-guides `36fec49d`). They bring
Event Log paging/filter fixes, the DuckDB interactive-session reservation, lazy cold-tier streams,
and ORNL's versions of our upstreamed fixes (sign-in, lane recovery, RS-350 watchdog, liveness, HLS
retry, WebID slot leak). Conflicts took ORNL's side except where our unmerged Mobile Detector work
lives: `LaneSystem` keeps the reused occupancy-process member (plus ORNL's "detector already up"
start for a new process), and `RS350Sensor` keeps `LocationOutput`. The first build lost
`LocationOutput` (taken from ORNL's side) and the rehearsal caught it: walkers stopped reporting
GPS, so Patrol 1 went offline and the map froze. Fixed in modules `fce581ea`. Parent tag
`v3.11.15-mjd948.1`, zip SHA-256 `7a1706dfb8baa8a4…`.

Checks before the build: viewer lint/tsc, 359/359 component tests, `npm run build`; modules lane
(70), RS-350, D5, session (19) and i18n tests; osh-core registry and HTTP tests.

**Rehearsal** (dind, live config with RPMs on host simulators):

| step | result |
|---|---|
| baseline `-mjd948.5` | acceptance passes |
| upgrade to first 3.11.15 build | Patrol 1 offline, walker frozen (missing `LocationOutput`) → fixed, rebuilt |
| rollback `stop` 3.11.15, `start` 3.11.11 | 7 s + 58 s, acceptance passes |
| upgrade to final build | 71 s; acceptance passes incl. Patrol 1 GPS; `check-event-log-paging` passes (one cold-start miss, then 2/2), gateway routes, `archive verify`; OCR on all 4 portal lanes, WebID on Patrol 1 |

Known, not new: one `OccupancyProcessInterface` null-datablock NPE after start (also on live
3.11.11 at 01:01:11).

**Live:** `/opt/oscar/oscar-3.11.15-mjd948.1`; images tagged `:3.11.11-mjd948.5` first;
`oscar.sh upgrade` ran 12:29:26–12:32:53 UTC, `/healthz` down 12:30:09–12:32:21 (the site's
RS-350 at 10.235.20.94:10110 was refusing connections). Checks: four portal lanes online with
video, `check-event-log-paging` passes, `check-gateway-routes.sh` 29/29, `archive verify`, OCR
subscribed on all portal lanes. Patrol 1 has been offline since its site simulator stopped at
01:02:55 UTC (before this upgrade); the lane keeps retrying, and its WebID helper is re-attached
when the detector comes back.

Rollback: `bash oscar.sh stop` in `/opt/oscar/oscar-3.11.15-mjd948.1`, then `bash oscar.sh start`
in `/opt/oscar/oscar-3.11.11-mjd948.5` (images `oscar:3.11.11` / `oscar-postgis:3.11.11`, also
tagged `:3.11.11-mjd948.5`). Older fallback: `/opt/oscar/oscar-3.11.11-mjd948.4`.

## Update to 3.12.2 (re-sync to ORNL): plan and rehearsal (2026-11-28)

ORNL 3.12.0–3.12.2 rebuilt our mobile-detector and widget-dashboard work its own way (our PRs
modules#57, viewer#49/#50 and oscar#76 were closed, credited as co-authored), so the nightly job
stopped on 3.12.1 with 108 conflicts. Every one of our fixes was already in ORNL, so the
rollin branches were **re-synced to ORNL**: all conflicts take ORNL's side and our dashboard layer
is dropped (user decision: ORNL's `/dashboards`, start fresh).
- **Pins:** parent `0d7dc0b`+, osh-core `9369a4af` (tree = ORNL `3cbb901a`), osh-addons
  `80c37a08`, modules `9d734ef1` (ORNL `cfdff1e7` + one D5 test), viewer `afad809` (ORNL
  `8019a830` + one lane-health test + the fork-first fix `fix/rs350-summary-card-counts`),
  video-guides `b3b2d145`.
- **Release:** `oscar-3.12.2-mjd948.1.zip`, SHA-256 `714299c8aaa56bf3…`.
- **Checks before the build:**
  - viewer: tsc, 353/353 component tests, build;
  - release metadata;
  - gradle: lane, RS-350, D5, session, webui, OSCAR service, bucket, journal and OCR (680);
  - osh-core (37);
  - PostGIS 273 against a 3.12.2 test DB, failing only the 8 known ones plus one knock-on that
    passes alone;
  - RAD utils, consys, hivemq, aspect, ffmpeg, rapiscan.

**Rollback is a one-way door from 3.12 on.** 3.12 marks the RS-350 `alarm`/`location` streams
archive-only in PostgreSQL; 3.11.15 started on those volumes reports **healthy** but fails every
write batch ("Datastream 8 cannot change between mutable and immutable storage classes") and
records nothing on any lane. Rollback = stop, restore the cold snapshot taken just before the
upgrade (`tools/live-upgrade/state-snapshot.sh`), start the old dir.

**Rehearsal** (dind, live `config.json` with RPMs on host simulators; the RS-350 simulator now
walks our site loop via `site-loop.json`):

| step | result | time |
|---|---|---|
| baseline 3.11.15-mjd948.1 | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| capture the old viewer's saved dashboards | 10 pages incl. a user-made one | |
| prepare 3.12.2 dir (`merge-env.py`: version + G1 flags, heap kept), pre-build | baseline untouched | 28 s |
| stop, snapshot, `oscar.sh upgrade` | healthy on 3.12.2 | 6 s + 0 s (132 MB) + 55 s |
| acceptance | pass, incl. Patrol 1 GPS and moving walker | |
| `check-event-log-paging`, `archive verify`, `check-gateway-routes` | pass (29/29) | |
| `check-dashboards` with the old saved state | `/dashboards` renders, home is ORNL's Dashboard, no page errors | |
| Patrol 1 mobile card | Gamma 1,230 Counts, Neutron 1 Counts (the fork-first fix) | |
| server log | 0 ERROR; pre-existing "Could not attach WebID Analysis to RS350" warning, same as baseline | |
| occupancy history | all pre-upgrade occupancies present on all 4 portal lanes, new ones arriving | |
| **control:** start 3.11.15 on the upgraded volumes without restore | healthy, but 164 storage errors in 2 min and **0 occupancies recorded** | |
| **rollback:** stop, `state-snapshot.sh restore`, start 3.11.15 | healthy, 0 errors, history intact, occupancies recorded again | 6 s + 0 s + 58 s |

Harness changes found by the rehearsal: since 3.12.2 a Basic request within 30 s of an earlier
one is served from ORNL's credential cache without a new session cookie, so
`check-gateway-routes.sh` now signs in through the login form.

**Live (2026-11-28, user's go):** `/opt/oscar/oscar-3.12.2-mjd948.1` from the zip (SHA-256 checked),
`.env`/`secrets/`/`tls/` copied, `merge-env.py` (3.12.2, G1 flags, `-Xmx4g` kept), images pre-built
beside live (50 s), `config.json` copied to `/opt/oscar/snapshots/config.json.pre-3.12.2-mjd948.1`.
Outage 14:52:06–14:55:04 UTC (178 s): `oscar.sh stop` 6 s, snapshot
`/opt/oscar/snapshots/pre-3.12.2` 11 s (1.8 GB), `oscar.sh upgrade` 161 s (the site's RS-350 at
10110 is still off, which slows the start). The upgrade re-pointed the usb-backup and sandbox agents
itself.

Health gate: all three containers healthy, 0 restarts; acceptance passes (4 portal lanes online with
video); `check-event-log-paging`, `check-gateway-routes` 29/29, `check-dashboards` and `archive
verify` pass; 0 "mutable and immutable" errors. The only ERROR lines are Patrol 1's RPM retrying its
offline site simulator every 30 s, the same as on 3.11.15 since 2026-11-25. Occupancy history intact
(hundreds per portal lane since Nov 27) and new occupancies arriving after the upgrade.

**Rollback** (only together with the snapshot; anything recorded on 3.12.2 since 14:55 is lost):
```bash
cd /opt/oscar/oscar-3.12.2-mjd948.1 && bash oscar.sh stop
bash /root/osh-oakridge-buildnode/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-3.12.2 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-3.11.15-mjd948.1 && bash oscar.sh start
```
Then point the usb-backup / sandbox agent units back at the 3.11.15 dir. Never start the 3.11.15 dir
without the restore: it reports healthy but records nothing.

## Fresh start on 4.0.0 (ORNL clean-start release): live deployment (2026-11-29)
ORNL 4.0.0 refuses in-place upgrades from 3.x (`oscar-setup.sh`: "Pre-4.0 pilot installations must
perform a fresh OSCAR 4.0.0 install"), and `init` refuses while old `oscar_*` volumes exist. This is a
test server, so the user chose a completely fresh start with no old data kept, re-applying lanes and users.

- **Code:** parent `e214699` merges v4.0.0 (`.gitignore` conflict: kept both sides). Submodules merge
  cleanly: osh-core `917926e40`, modules `52edb9ca`, viewer `f032aea` (still carries
  `fix/rs350-summary-card-counts`, rebased onto ORNL 4.0 main as `adce6f8`). Tooling `4468738`.
- **Tests:** viewer 363/363 + build; gradle on JDK 25 (`openjdk-25-jdk-headless` installed on the host):
  the allowlisted root-only DuckDB/Parquet failures, plus `readSessionPoolReusesHealthyConnections…`
  (new in 4.0, passes alone, same knock-on as `backgroundOperationDoesNotConsume…`).
  `FileTestH264.testStreamProcessingDecodeVideo` needs an X11 display (headless host), not in the runbook set.
- **Saved first:** `/opt/oscar/carryover-4.0/` (root-only): old `config.json`, `.moduledata` tar, `.env`,
  `secrets/`, `tls/`, and the merged config.
- **Cutover (12:48:32 to 12:49:35 UTC, about 1 min down):**
  1. `.env` = 4.0 `.env.example` + `OSCAR_HOSTNAME=oscar-3-3-6.anthracitered.com`, `-Xmx4g`,
     `OSCAR_GUI_UPDATE=disabled`; old `tls/` copied (same certificate); images pre-built while 3.12.2 served.
  2. `oscar.sh stop` + `compose down` in 3.12.2, `docker volume rm oscar_oscar_state oscar_postgres_data`,
     old archive moved to `/opt/oscar/oscar-storage/archive.3x-old`.
  3. `OSCAR_SETUP_ADMIN_PASSWORD=<old admin pw> bash oscar.sh init --non-interactive --hostname
     oscar-3-3-6.anthracitered.com --timezone UTC`. It also repointed the sandbox and USB-backup systemd units.
  4. `migrate-config.py --live old --fresh <4.0 config> --carry-users --video-retention-days ornl
     --ocr-all-occupancies`, then stop, copy in as uid 10001 / 0600 (the fresh init config was kept as
     `config.json.fresh-init` in the volume), and start.
- **Checks:** healthz 200; admin signs in with the unchanged password; 4 lanes + Patrol 1 reload across
  `oscar restart`; `check-gateway-routes.sh` 29/29; `acceptance.mjs`: 4 portal lanes have RPM, camera and
  live video. The only failures are Patrol 1 (site sim 10.235.20.94:10110 closed, silent since 2026-11-25;
  the lane keeps retrying).
- **Note:** each start adds a version of `urn:ornl:oscar:system:default`, so `/systems` lists it once per
  start (same id). This is cosmetic.
- **Rollback:** none to 3.x data (wiped on purpose). If 4.0 had failed: remove the 4.0 volumes, then
  `oscar.sh init` in a fresh copy of the 3.12.2 release with the saved config.

## Update to 4.0.2 (ORNL merge, nightly job): live deployment (2026-12-01)
The live build before this was `/opt/oscar/oscar-4.0.0-mjd948.2` (the phone-detector build from
`feat/phone-detector-4.0` 9f237f1, deployed 2026-11-29 20:44 UTC; no tag, recorded in memory only).
Rollin already held it, and since the morning it also held the hand-resolved modules merge of ORNL 4.0.2
(`BucketHandler`: our per-bucket permissions plus ORNL's admin-only create/delete) and the custom-role
re-hash fix (`84749773`: 4.0.2's sign-in password re-hash no longer widens the phone's `mobile-ingest`
role). The two earlier 4.0.2 nightly runs stopped on exactly those.

- **Pins:** parent `nightly/v4.0.2` (merge of `v4.0.2`; only the submodule pointers conflicted), osh-core
  `da4f1881e` (merge of ORNL `e982a452b`, no code of ours), modules `84749773` (unchanged), viewer
  `ad73685` (merge of ORNL `8236849`, clean), osh-addons `11d63413`, video-guides `d1d4f2f`.
- **Release:** `oscar-4.0.2-mjd948.1.zip`, SHA-256 `b59a049e2d1a716e…`.
- **Checks before the build:** viewer tsc, 381/381 component tests, build; phone contract check OK;
  release metadata + 2 node tests; gradle modules/osh-core 661 passed (incl. `CustomRoleRehashTest`,
  `BucketPermissionScopeTest`, phone driver 18); PostGIS 164 with only the 7 root-only failures plus the
  2 knock-ons that pass alone; PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.0.0-mjd948.2 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving); phone1 403 everywhere except `mobile/PHONE1` | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.0.2 | 6 s + 0 s (111 MB) + 62 s |
| acceptance, `check-event-log-paging` | pass | |
| phone mock (live readings + one alarm event as phone1) | 75/75 live, 1 event linked to an occupancy | |
| phone1 permissions after its sign-in re-hash (SHA1 → SHA256) | unchanged: 403 on bucket list, reports, adjudication, CS API; 200 on `mobile/PHONE1` | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts | |
| rollback: stop, restore, start 4.0.0 | healthy, new occupancies, phone1 still limited | 6 s + 0 s + 53 s |

The only acceptance "failure" in the rehearsal is `POST /login/webauthn/options` → 400 because dind is
reached by IP (passkey RP ID is the hostname); same on baseline and 4.0.2.

**Live:** `/opt/oscar/oscar-4.0.2-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). Images pre-built beside live (the first try failed on an Ubuntu
mirror timeout; the retry built). `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.0.2-mjd948.1`.
Outage 13:13:02–13:15:53 UTC (171 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.0.2-mjd948.1`
2 s (270 MB), `oscar.sh upgrade` 164 s (Patrol 1's RS-350 is still off, which slows the start). The upgrade
re-pointed the sandbox and usb-backup units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after); `check-event-log-paging`,
`check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; phone1 permissions
identical to 4.0.0. The only ERROR lines are Patrol 1's RPM retrying its offline site simulator (plus its
WebID subscription failing for the same reason). New occupancies arriving after the upgrade.

**Rollback** (only together with the snapshot; anything recorded on 4.0.2 since 13:15 is lost):
```bash
cd /opt/oscar/oscar-4.0.2-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.0.2-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.0.0-mjd948.2 && bash oscar.sh start
```
Then point the usb-backup / sandbox agent units back at the 4.0.0-mjd948.2 dir and `systemctl daemon-reload`.

## Update to 4.0.3 (ORNL merge, nightly job): live deployment (2026-12-02)
The live build before this was `/opt/oscar/oscar-4.0.2-mjd948.1` (tag `v4.0.2-mjd948.1`); rollin already
contained it in every repo. ORNL 4.0.3 (Beignet) upgrades 4.0.0–4.0.2 in place. Its main change is the
sparse, deduplicated cold-archive catalog (`oscar_archive_stream_set`, `oscar_archive_stream_catalog`,
osh-addons#32 / oscar#116), plus the `/sensorhub/admin` 256m upload limit, sandbox `:8444` TLS,
community fixes #117–#120 and viewer `cross-spawn` 7.1.0.

- **Pins:** parent `nightly/v4.0.3` (merge of `v4.0.3`; only the submodule pointers conflicted), osh-core
  `da4f1881e` (unchanged: ORNL kept `e982a452b`), modules `b326479f` (merge of ORNL `7a5e3e81`, clean),
  viewer `650cdc5` (merge of ORNL `d98ea89d`, clean), osh-addons `51501f8b`, video-guides `d1d4f2f`.
  Our diff from ORNL is identical before and after the merge in all three merged repos (no silent loss).
- **Release:** `oscar-4.0.3-mjd948.1.zip`, SHA-256 `551a825f1a81bade…`.
- **Checks before the build:** viewer tsc, 381/381 component tests, build; phone contract check OK;
  release metadata + 2 node tests; gradle modules/osh-core 661 passed; PostGIS 164 with the 7 root-only
  failures plus the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone and fail
  identically on a clean ORNL v4.0.3 checkout; PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.0.2-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.0.3 | 6 s + 0 s (106 MB) + 57 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.0.2 | healthy, new occupancies, 0 ERROR | 5 s + 1 s + 53 s |

As before, the only acceptance "failure" is `POST /login/webauthn/options` → 400 because dind is reached by IP.
The `phone1` permission probe was skipped: the saved `/root/oscar-phone1-password.txt` no longer matches the
`phone1` password in live's config (401 on the baseline too).

**Live:** `/opt/oscar/oscar-4.0.3-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). Images pre-built beside live. `config.json` saved to
`/opt/oscar/snapshots/config.json.pre-v4.0.3-mjd948.1`.
Outage 08:24:30–08:27:22 UTC (172 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.0.3-mjd948.1`
2 s (381 MB), `oscar.sh upgrade` 164 s (Patrol 1's RS-350 is still off, which slows the start). The upgrade
re-pointed the sandbox and usb-backup units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after); `check-event-log-paging`,
`check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable". The only ERROR lines are
Patrol 1's RPM retrying its offline site simulator (plus its WebID subscription failing for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.0.3 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.0.3-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.0.3-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.0.2-mjd948.1 && bash oscar.sh start
```
Then point the usb-backup agent/status and sandbox agent units back at the 4.0.2-mjd948.1 dir and `systemctl daemon-reload`.

## Sign-out page for accounts with no web access: live deployment (2026-12-02)
The live build before this was `/opt/oscar/oscar-4.0.3-mjd948.1` (tag `v4.0.3-mjd948.1`, deployed by the
nightly job at 08:27 UTC). The only change is the modules merge of mjd948/osh-oakridge-modules#6
(`04d79019`). In `BasicSessionAuthenticator`, a signed-in browser user whose roles grant no `fileserver[...]`
permission (for example `phone1`, role `mobile-ingest`) now gets a small 403 page, "No web access for this
account", with a "Sign out and switch user" button linking to `/logout`. Before, they got osh-addons' bare
Jetty "HTTP ERROR 403 You do not have access to this resource" with no way out. Only HTML GETs outside
`/sensorhub` are affected. Phone uploads under `/sensorhub` are unchanged, and no roles or permissions changed.

- **Pins:** parent `abfe8a5` (rollin `bba7de6` + the modules pointer), modules `04d79019`. osh-core
  `da4f1881e`, viewer `650cdc5`, osh-addons `51501f8b` and video-guides `d1d4f2f` are unchanged.
- **Release:** `oscar-4.0.3-mjd948.2.zip`, SHA-256 `a19377816cfd5832…`. Compared with mjd948.1, only
  `sensorhub-security-basic-session-1.0.1.jar` changed in content. Other jars differ by a byte or two
  (build timestamps), and the viewer files are identical.
- **Checks before the build:** gradle `:sensorhub-security-basic-session:test` (34, incl. `NoWebAccessPageTest`
  4/4), `:sensorhub-service-bucket:test` (53), `:sensorhub-driver-phone:test` (18) and
  `:sensorhub-service-oscar:test` (288, 14 skipped): 0 failures.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks; same version, so the baseline images were tagged
`:4.0.3-mjd948.1` before the pre-build, as on live). `phone1`'s password was reset in the throwaway rehearsal
copy only, so the account could be signed in as itself, with its real role and lane:

| step | result | time |
|---|---|---|
| baseline 4.0.3-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving); phone1 GET `/` (HTML) → bare Jetty 403 | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.0.3-mjd948.2 | 5 s + 0 s (103 MB) + 62 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | pass (routes 29/29) | |
| phone1 form sign-in, GET `/` with `Accept: text/html` | 403 `text/html; charset=utf-8`, title "No web access for this account", one `href="/logout"`, no Jetty text; `/index.html` the same | |
| phone1 GET `/logout`, then `/` | 302 → `/login`; then 302 → `/login?continue=%2F` | |
| phone1 lane and limits (Basic) | `mobile/PHONE1` 200; phone mock 25/25 live samples (lane `connected: true`); bucket list, reports, adjudication, sitemap, CS API all 403 as before | |
| admin form sign-in, GET `/` | 200, OSCAR Viewer | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, re-tag `:4.0.3-mjd948.1` → `:4.0.3`, start mjd948.1 | healthy, new occupancies, 0 ERROR; phone1 back to the bare 403 | 6 s + 0 s + 54 s |

As before, the only acceptance and paging "failure" is `POST /login/webauthn/options` → 400 because dind is
reached by IP.

**Live:** `/opt/oscar/oscar-4.0.3-mjd948.2` from the zip (SHA-256 checked). `.env`, `.oscar-init-state`,
`secrets/` and `tls/` were copied. `merge-env.py` changed nothing, and `-Xmx4g`, backups disabled and
`OSCAR_GUI_UPDATE=disabled` were kept. Live's images were tagged `oscar:4.0.3-mjd948.1` /
`oscar-postgis:4.0.3-mjd948.1` first. Images were pre-built beside live. `config.json` was saved to
`/opt/oscar/snapshots/config.json.pre-v4.0.3-mjd948.2`.
Outage 10:51:44–10:54:35 UTC (171 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.0.3-mjd948.2`
2 s (385 MB), `oscar.sh upgrade` 163 s (Patrol 1's RS-350 is still off, which slows the start). The upgrade
re-pointed the sandbox and usb-backup units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin form sign-in and viewer 200;
the new `sensorhub-security-basic-session` jar (189034 bytes) is in the image. Acceptance is as before
(4 portal lanes online with video; Patrol 1 offline before and after). `check-event-log-paging`,
`check-gateway-routes` 29/29 and `archive verify` pass. There are 0 "mutable and immutable" lines. Gamma
readings arrive on all four portal lanes, and new occupancies arrive. The only ERROR lines are Patrol 1's
RPM retrying its offline site simulator (plus its WebID subscription failing for the same reason). The page
itself was not probed on live, because live's `phone1` password is not on file. The rehearsal covered it.

**Rollback** (only together with the snapshot; anything recorded since 10:54 is lost):
```bash
cd /opt/oscar/oscar-4.0.3-mjd948.2 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.0.3-mjd948.2 --archive-dir /opt/oscar/oscar-storage/archive
docker tag oscar:4.0.3-mjd948.1 oscar:4.0.3 && docker tag oscar-postgis:4.0.3-mjd948.1 oscar-postgis:4.0.3
cd /opt/oscar/oscar-4.0.3-mjd948.1 && bash oscar.sh start
```
Then point the usb-backup agent/status and sandbox agent units back at the 4.0.3-mjd948.1 dir and run
`systemctl daemon-reload`.

## Branch rename: `ornl-3.11-rollin` is now `main` (2026-12-02)
The working branch `ornl-3.11-rollin` was renamed to `main` in all four forks (mjd948/oscar, osh-core,
osh-oakridge-modules, oscar-viewer), and `main` is now the default branch in each. The forks' old `main`
branches, untouched copies of ORNL `main` from 2026-11-16 with none of our commits, were renamed to
`ornl-main`. osh-core's `master` (ORNL's 2025 line) is unchanged. `.gitmodules` and the nightly job now
follow `main`. The sections above and the release tags keep the old name as history. Live is unaffected:
nothing was rebuilt or restarted.

## Update to 4.0.4 (ORNL merge, nightly job): live deployment (2026-12-03)
The live build before this was `/opt/oscar/oscar-4.0.3-mjd948.2` (tag `v4.0.3-mjd948.2`); `main` already
contained it in every repo. ORNL 4.0.4 (Beignet) upgrades 4.0.0–4.0.3 in place. It is 10-year / 50-lane scale
hardening: streaming multi-year reports with keyset `CommandStatus` queries (PDF detail capped at 10,000 rows),
a monthly sharded Cargo UFF bloom index, cap/truncation banners in the viewer, batched `archive verify` hashing
and faster incremental USB backup, `--hard-dereference` on storage backups, a `desktop` autoinstall profile,
UPS monitoring (`oscar-ups.sh` SIGTTIN fix, UPS status UI), HTTPS enforcement for viewer node connections,
no WebAuthn probe on IP-literal hosts, and the viewer `/national-view` empty-cache fix.

- **Pins:** parent `nightly/v4.0.4` (merge of `v4.0.4`; only the submodule pointers conflicted), osh-core
  `da4f1881e` (unchanged: ORNL kept `e982a452b`), modules `f6cc7141` (merge of ORNL `68b9045f`, clean),
  viewer `345e99f` (merge of ORNL `e08ccd4`, clean), osh-addons `b72d3b99`, video-guides `c0c99bec`.
  Our diff from ORNL is identical before and after the merge in all merged repos (no silent loss).
- **Release:** `oscar-4.0.4-mjd948.1.zip`, SHA-256 `4ebb8cd34d1799d9…`.
- **Checks before the build:** viewer tsc, 398/398 component tests, build; phone contract check OK;
  release metadata + 2 node tests; gradle modules/osh-core 710 passed (18 skipped); PostGIS 166 with the 7
  root-only failures plus the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone and
  fail identically on a clean ORNL v4.0.4 checkout; PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.0.3-mjd948.2 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) except the known IP-access WebAuthn 400 | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.0.4 | 6 s + 0 s (102 MB) + 80 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass, now including "no page errors" (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.0.3-mjd948.2 | healthy, new occupancies, 0 ERROR | 5 s + 1 s + 53 s |

The `POST /login/webauthn/options` → 400 seen on every earlier rehearsal is gone on 4.0.4 (ORNL now skips the
passkey probe on IP-literal hosts). `oscar.sh upgrade` rebuilt the images despite the pre-build, leaving
dangling images in dind; disk briefly reached 65 % until they and the build cache were pruned.

**Live:** `/opt/oscar/oscar-4.0.4-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). New version, so no re-tagging. Images pre-built beside live. `config.json`
saved to `/opt/oscar/snapshots/config.json.pre-v4.0.4-mjd948.1`.
Outage 08:24:39–08:27:39 UTC (180 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.0.4-mjd948.1`
4 s (388 MB), `oscar.sh upgrade` 170 s (Patrol 1's RS-350 is still off, which slows the start). The upgrade
re-pointed the sandbox agent and usb-backup agent/status units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after); `check-event-log-paging`,
`check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable". Gamma/neutron readings
arrive every second; no vehicle passed in the 8 minutes watched. The only ERROR lines are Patrol 1's RPM
retrying its offline site simulator (plus its WebID subscription failing once for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.0.4 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.0.4-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.0.4-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.0.3-mjd948.2 && bash oscar.sh start
```
Then point the usb-backup agent/status and sandbox agent units back at the 4.0.3-mjd948.2 dir and run
`systemctl daemon-reload`.

## Update to 4.1.2 (ORNL merge, nightly job): live deployment (2026-12-05)
The live build before this was `/opt/oscar/oscar-4.0.4-mjd948.1` (tag `v4.0.4-mjd948.1`); `main` already
contained it in every repo. ORNL 4.1.2 (Beignet) upgrades 4.0.0–4.1.1 in place; this brings in 4.1.0, 4.1.1 and
4.1.2 together: Predictive Subsystem Health (19 built-in maintenance indicators, historical rollup backfill,
`/sensorhub/oscar/diagnostics/*`), a 4-tab `/health` console, the dashboard lane cards collapsed into an
exception strip by default, a read-only host-health agent (`oscar-host-health.timer`, installed by `upgrade`),
USB backup/restore hardening, the NMT maintenance handoff / service-receipt protocol (4.1.1), Predictive
Maintenance as runtime extension domain #8, and ISA-101 alarm-handling refinements (events-first `/lane-view`,
local-time 24-hour curve, Active Alarm banner with "Watch Live" / "Alarm Queue") (4.1.2).

- **Pins:** parent `nightly/v4.1.2` (merge of `v4.1.2`; only the submodule pointers conflicted), osh-core
  `da4f1881e` (unchanged: ORNL kept `e982a452b`), modules `178b6e49` (merge of ORNL `d2e99ac6`, one conflict),
  viewer `48591f6` (merge of ORNL `f88e658`, one conflict), osh-addons `ddbfd5e1`, video-guides `10d264f5`.
  None of our changes shrank against ORNL after the merge (no silent loss).
- **Conflicts resolved:** modules `OSCARServiceModule.java` shutdown sequence (ORNL's new "subsystem health
  manager" step and our "phone upload object handler" step at the same spot; kept both, ORNL's first);
  viewer `useGlobalAlarmStreamMonitor.tsx` (ORNL split gamma/neutron for the new Active Alarm banner; we gate
  occupancy-sounding on `alarmsOnlyThroughOccupancy` so phone lanes sound on live gamma/neutron; kept both).
- **Tool fix:** `tools/live-upgrade/acceptance.mjs` pre-sets the browser-only `oscar.dashboardWidgets.v1`
  localStorage key, because 4.1 hides the lane cards behind the exception strip.
- **Release:** `oscar-4.1.2-mjd948.1.zip`, SHA-256 `8df5f99ecf174dd2…`.
- **Checks before the build:** viewer tsc, 449/449 component tests, build; phone contract check OK;
  release metadata + 4 node tests; gradle modules/osh-core 796 passed (18 skipped); PostGIS 166 with the 7
  root-only failures plus the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone and
  fail identically on a clean ORNL v4.1.2 checkout; PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.0.4-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.1.2 | 5 s + 1 s (103 MB) + 87 s |
| acceptance (after the tool fix), `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.0.4-mjd948.1 | healthy, new occupancies, 0 ERROR | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.1.2-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). New version, so no re-tagging. Images pre-built beside live. `config.json`
saved to `/opt/oscar/snapshots/config.json.pre-v4.1.2-mjd948.1`.
Outage 08:31:03–08:34:14 UTC (191 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.1.2-mjd948.1`
5 s (532 MB), `oscar.sh upgrade` 180 s (Patrol 1's RS-350 is still off, which slows the start). The upgrade
re-pointed the sandbox agent and usb-backup agent/status units itself and added `oscar-host-health.{service,timer}`.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after); `check-event-log-paging`,
`check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; a new occupancy recorded at
08:37 UTC. The only ERROR lines are Patrol 1's RPM retrying its offline site simulator (plus its WebID
subscription failing once for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.1.2 since 08:34 is lost):
```bash
cd /opt/oscar/oscar-4.1.2-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.1.2-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.0.4-mjd948.1 && bash oscar.sh start
```
Then point the usb-backup agent/status and sandbox agent units back at the 4.0.4-mjd948.1 dir, disable
`oscar-host-health.timer` (4.0.4 has no host-health agent), and run `systemctl daemon-reload`.

## Update to 4.2.0 (ORNL merge, nightly job): live deployment (2026-12-06)
The live build before this was `/opt/oscar/oscar-4.1.2-mjd948.1` (tag `v4.1.2-mjd948.1`); `main` already
contained it in every repo. ORNL 4.2.0 (Ramen) upgrades 4.0.0–4.1.3 in place with zero PostgreSQL migrations; this
brings in 4.1.3 and 4.2.0 together: Operator Assessment & Multi-Port Oversight (monthly operator rollups,
`OPERATOR_ASSESSMENT` report, bulk-adjudication guardrails: written justification at >= 5 alarms, explicit
confirmation for neutron), multi-year Operational Analytics from hourly rollups (`/national-view?tab=analytics`,
dashboard widget, report), post-maintenance before/after verification, cross-site equipment/firmware
benchmarking, a zero-SSH host-admin bridge (`oscar-host-admin-agent.timer`, installed by `upgrade`, with
`/health?tab=infrastructure`) and a visual 20-rule diagnostics editor; the global alarm banner now moves from
"Watch Live" to Event Details once the occupancy completes.

- **Pins:** parent `nightly/v4.2.0` (merge of `v4.2.0`; only the submodule pointers conflicted), osh-core
  `da4f1881e` (unchanged: ORNL kept `e982a452b`), modules `03a976b3` (merge of ORNL `acf30d27`, clean),
  viewer `6a61fbd` (merge of ORNL `a6cb5ab`, one conflict), osh-addons `511159f1`, video-guides `83aa2ac6`.
  None of our changes shrank against ORNL after the merge (no silent loss).
- **Conflict resolved:** viewer `useGlobalAlarmStreamMonitor.tsx`. ORNL now follows occupancies on every lane
  to attach the finished event to the alarm banner (and sound); ours kept a phone lane's occupancy from sounding
  the alarm a second time. Took ORNL's version and re-applied ours as one gate: on a phone lane the occupancy
  still attaches the event, but skips `setAlarmTrigger`. Covered by `MobileDetectorSystem.cy.tsx`.
- **Release:** `oscar-4.2.0-mjd948.1.zip`, SHA-256 `a819f05873c33772…`.
- **Checks before the build:** viewer tsc, locales, 481/481 component tests, build; phone contract check OK;
  release metadata + 2 node tests; gradle modules/osh-core 846 (18 skipped) with 1 root-only failure, new in
  4.2.0 (`HostAdminBridgeAndServletTest > rejectsOversizedFilesSymlinkedRequestAndCleansUpSecretsOnWriteFailure`,
  read-only control dir); PostGIS 166 with the 7 root-only failures plus the 2 knock-ons, which pass alone. All
  10 fail identically on a clean ORNL v4.2.0 checkout. PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.1.2-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.2.0 | 6 s + 0 s (96 MB) + 82 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.1.2-mjd948.1 | healthy, new occupancies, 0 ERROR | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.2.0-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). New version, so no re-tagging. Images pre-built beside live. `config.json`
saved to `/opt/oscar/snapshots/config.json.pre-v4.2.0-mjd948.1`.
Outage 08:29:02–08:32:00 UTC (178 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.2.0-mjd948.1`
5 s (550 MB), `oscar.sh upgrade` 167 s. The upgrade re-pointed the sandbox, usb-backup and host-health units
itself and added `oscar-host-admin-agent.{service,timer}`.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; a
new occupancy recorded at 08:30 UTC. The only ERROR lines are Patrol 1's RPM retrying its offline site simulator
(plus its WebID subscription failing once for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.2.0 since 08:32 is lost):
```bash
cd /opt/oscar/oscar-4.2.0-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.2.0-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.1.2-mjd948.1 && bash oscar.sh start
```
Then point the usb-backup agent/status, sandbox agent and host-health units back at the 4.1.2-mjd948.1 dir,
disable `oscar-host-admin-agent.timer` (4.1.2 has no host-admin agent), and run `systemctl daemon-reload`.

## Update to 4.3.5 (ORNL merge, nightly job): live deployment (2026-12-08)
The live build before this was `/opt/oscar/oscar-4.2.0-mjd948.1` (tag `v4.2.0-mjd948.1`); `main` already
contained it in every repo. ORNL 4.3.5 (Ramen) upgrades 4.0.0–4.3.4 in place with zero PostgreSQL migrations; this
brings in 4.3.0–4.3.5 together: hls.js no longer runs its cold bandwidth probe on fast links (instant GOP-seeded live
video; weak cellular still starts on the low substream) plus a dual-stream ABR camera substream, in-app System
Update / Academy upgrade hardening, host OS patching runbooks, dark-mode and WCAG AA contrast fixes, per-namespace
viewer locale packs and seven more UI languages (zh, hi, ar, bn, pt, ru, ur) in the viewer and the admin settings.

- **Pins:** parent `nightly/v4.3.5` (merge of `v4.3.5`; `.github/PULL_REQUEST_TEMPLATE.md` and the submodule
  pointers conflicted), osh-core `fd50d3885` (merge of ORNL `5532f395a`, clean), modules `3114457c` (merge
  `2981f67d` of ORNL `f8872aae`, one conflict, plus a translation commit), viewer `970032c6` (merge `43e4522d` of
  ORNL `4ee14dd5`, five conflicting files, plus a test commit), osh-addons `b0f42ac1`, video-guides `ec23a3f`.
  None of our changes shrank against ORNL after the merge (MapComponent lost only our popup-rebinding block, which
  ORNL's delegated handler replaces; our 4 viewer locale keys moved into `ui.json`).
- **Conflicts resolved:**
  - parent `PULL_REQUEST_TEMPLATE.md`: our only edit (25 PARQUET_PRIMARY streams, `dailyFile` live-only) is in
    ORNL's own wording now; took ORNL's.
  - modules `LaneEndpointSyncTest.java`: both appended a test method; kept both.
  - viewer `src/locales/{en,el,es,fr}/diagnostics.json`: ORNL split `<lang>.json` into namespace packs; took
    ORNL's packs and moved our 4 phone keys (`mobilePositionAsOf`, `mobileDoseRate`, `mobileDetectorBattery`,
    `mobilePhoneBattery`) into `<lang>/ui.json`.
  - viewer `MapComponent.tsx`: ORNL moved lane popups to semantic links (`buildLanePopupHtml`, one delegated click
    handler, `/lane-view?name=<lane>`) and a marker render cache; kept that, kept our walker state/titles, and pass
    our phone readings through a new optional `readingsHtml` of `buildLanePopupHtml`. `MobileDetectorSystem.cy.tsx`
    covers it (its expected link updated to ORNL's `/lane-view?name=Phone%201`, viewer `970032c6`).
- **After the merge:** ORNL's i18n tests now require all ten languages in every admin-settings bundle; added the phone
  lane's strings (lane `PhoneRPMConfig.*`, the phone driver bundle, the forms `oscarMikePhone` label) in zh, hi, ar,
  bn, pt, ru, ur (modules `3114457c`).
- **Release:** `oscar-4.3.5-mjd948.1.zip`, SHA-256 `16dd4dd74f646e3f…`.
- **Checks before the build:** viewer tsc, locales, 558/558 component tests, build; phone contract check OK; release
  metadata + 4 node tests; gradle modules/osh-core 903 (18 skipped) with the root-only `HostAdminBridgeAndServletTest
  > rejectsOversized…OnWriteFailure`; PostGIS 167 with the 7 root-only failures plus the 2 knock-ons
  (`backgroundOperation…`, `readSessionPool…`), which pass alone. All 10 fail identically on a clean ORNL v4.3.5
  checkout. PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.2.0-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.3.5; disk peak 63 % | 5 s + 1 s (105 MB) + 96 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.2.0-mjd948.1 | healthy, new occupancies, 0 ERROR | 6 s + 0 s + 59 s |

**Live:** `/opt/oscar/oscar-4.3.5-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). New version, so no re-tagging. Images pre-built beside live. `config.json`
saved to `/opt/oscar/snapshots/config.json.pre-v4.3.5-mjd948.1`.
Outage 08:37:57–08:41:55 UTC (238 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.3.5-mjd948.1`
20 s (625 MB), `oscar.sh upgrade` 212 s (disk peak 62 %). The upgrade re-pointed the host-admin, host-health,
sandbox and usb-backup agent/status units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; a
new occupancy recorded at 08:39:58 UTC. The only ERROR lines are Patrol 1's RPM retrying its offline site simulator
(plus its WebID subscription failing once for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.3.5 since 08:42 is lost):
```bash
cd /opt/oscar/oscar-4.3.5-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.3.5-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.2.0-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.2.0-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.3.9 (ORNL merge, nightly job): live deployment (2026-12-09)
The live build before this was `/opt/oscar/oscar-4.3.5-mjd948.1` (tag `v4.3.5-mjd948.1`); `main` already
contained it in every repo. ORNL 4.3.9 (Ramen) upgrades 4.0.0–4.3.8 in place with zero database migrations. It adds
the Organization SOP extension (`/extensions?tab=sop`, Triage Playbook in Help, a customizable site training flow),
redesigns OSCAR Academy / Training Coach (primer + 4 tracks, new sandbox vehicles, seven walkthrough fixes), stops the
Academy proxy from respawning ended trainee sessions, silences the `oscar-tunnel-1` orphan warning on `oscar start`,
defers background-lane alarm subscriptions on `/lane-view`, and (osh-core) resolves ConSys `ResourceFormat.AUTO` to an
RFC 9110 Content-Type.

- **Pins:** parent `nightly/v4.3.9` (merge of `v4.3.9`; only the submodule pointers conflicted), osh-core `d7cdb910`
  (merge of ORNL `8d7bf9fd`, clean), modules `afa6a12c` (merge of ORNL `f4658a5a`, clean), viewer `fbb29e7d` (merge
  of ORNL `d4372698`, one conflict), osh-addons `b0f42ac1`, video-guides `ec23a3f` (unchanged). Our per-file diff
  from ORNL is the same before and after the merge in every repo (no shrinkage).
- **Conflict resolved:** viewer `src/app/hooks/useGlobalAlarmStreamMonitor.tsx`: ORNL moved the per-lane
  subscription body into `connectLane()` (deferring background lanes on `/lane-view`) and added sandbox/removed-lane
  alarm dismissal; took ORNL's and re-applied our phone-lane `silentOccupancy` (`isLiveAlarmMobileLane`) inside
  `connectLane()`. Covered by `MobileDetectorSystem.cy.tsx` ("does not sound the alarm a second time…").
- **Release:** `oscar-4.3.9-mjd948.1.zip`, SHA-256 `910535fd9e39b9cf…`.
- **Checks before the build:** viewer tsc, 585/585 component tests (69 specs), build; phone contract check OK;
  release metadata + 4 node tests; gradle modules/osh-core 893 (18 skipped) with the root-only
  `HostAdminBridgeAndServletTest > rejectsOversized…OnWriteFailure`; PostGIS 167 with the 7 root-only failures plus
  the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone. All 10 fail identically on a clean
  ORNL v4.3.9 checkout. PostGIS tiered 107/107.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.3.5-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.3.9; disk peak 61 % | 6 s + 1 s (102 MB) + 103 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded (one RS-350 WebID-attach WARN at start, as on 4.3.5) | |
| rollback: stop, restore, start 4.3.5-mjd948.1 | healthy, new occupancies, 0 ERROR | 5 s + 1 s + 59 s |

**Live:** `/opt/oscar/oscar-4.3.9-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled` kept). New version, so no re-tagging. Images pre-built beside live. `config.json`
saved to `/opt/oscar/snapshots/config.json.pre-v4.3.9-mjd948.1`.
Outage 08:36:55–08:40:17 UTC (202 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.3.9-mjd948.1`
24 s (644 MB), `oscar.sh upgrade` 172 s. The upgrade re-pointed the host-admin, host-health, sandbox and usb-backup
agent/status units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; lane
status records written after the start (08:37:55 UTC). The only ERROR lines are Patrol 1's RPM retrying its offline
site simulator (plus its WebID subscription failing once for the same reason, as on 4.3.5).

**Rollback** (only together with the snapshot; anything recorded on 4.3.9 since 08:40 is lost):
```bash
cd /opt/oscar/oscar-4.3.9-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.3.9-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.3.5-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.3.5-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.4.1 (ORNL merge, nightly job): live deployment (2026-12-10)
The live build before this was `/opt/oscar/oscar-4.3.9-mjd948.1` (tag `v4.3.9-mjd948.1`); `main` already
contained it in every repo. ORNL 4.4.1 (Gelato) brings 4.4.0 with it and upgrades any 4.x in place. 4.4.0 adds
`YYYY/MM/` date-sharded bucket storage (retained-media `v2`, with dual-read of the old layout), a bind-mounted host IPC
dir (`<release>/host-ipc`), post-restore `vacuumdb`, the `commandstatus_reporttime_brin_idx` BRIN index and
spill-free command-status text search, statistics seal-window isolation, 13 extra SCADA fields on `/health`, gateway
N42 buffering, and guards against HTTP 500 on deleted-datastream polls. It also adds `OSCAR_KEEP_PRIOR_RELEASES=1`.
That pruning runs only in `oscar-update.sh` (the in-app updater, disabled here), not in `oscar.sh upgrade`. 4.4.1 is
Windows/WSL only.

- **Pins:** parent `nightly/v4.4.1` (merge of `v4.4.1`; only the submodule pointers conflicted), osh-core `3c1b0ac0`
  (merge of ORNL `22e8cf36`, clean; our osh-core tree equals ORNL's), modules `7ab4cea5` (merge of ORNL `c5324995`,
  clean), viewer `318d275a` (merge of ORNL `66b0c204`, clean), osh-addons `69e0870a`, video-guides `ec23a3f`
  (unchanged). Our per-file diff from ORNL is the same before and after the merge in every repo (no shrinkage).
- **Release:** `oscar-4.4.1-mjd948.1.zip`, SHA-256 `04b3c14a14d36d54…`.
- **Checks before the build:** viewer lint/tsc, 593/593 component tests (70 specs), build; phone contract check OK;
  release metadata + 4 node tests; gradle modules/osh-core/RS-350 913 (18 skipped) with the root-only
  `HostAdminBridgeAndServletTest > rejectsOversized…OnWriteFailure`; PostGIS 170 with the 7 root-only failures plus
  the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone. All 10 fail identically on a clean
  ORNL v4.4.1 checkout. PostGIS tiered 107/107 (on `oscar-postgis:4.3.9`).
- **New `.env` key:** `OSCAR_KEEP_PRIOR_RELEASES=1` (ORNL default) carried over; nothing else changed but `OSCAR_VERSION`.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.3.9-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `oscar.sh upgrade` | healthy on 4.4.1; disk peak 62 % | 5 s + 1 s (102 MB) + 103 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded (one RS-350 WebID-attach NPE at start, as on 4.3.9) | |
| rollback: stop, restore, start 4.3.9-mjd948.1 | healthy, new occupancies, 0 ERROR | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.4.1-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (`OSCAR_VERSION` changed; `OSCAR_KEEP_PRIOR_RELEASES=1` added; `-Xmx4g`,
backups disabled, `OSCAR_GUI_UPDATE=disabled` kept). New version, so no re-tagging. Images pre-built beside live.
`config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.4.1-mjd948.1`.
Outage 08:30:51–08:34:18 UTC (207 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.4.1-mjd948.1`
27 s (797 MB), `oscar.sh upgrade` 174 s. The upgrade re-pointed the host-admin, host-health, sandbox and usb-backup
agent/status units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; lane
status records written after the start (08:31:58 UTC). The only ERROR lines are Patrol 1's RPM retrying its offline
site simulator (plus its WebID subscription failing once for the same reason, as on 4.3.9).

**Rollback** (only together with the snapshot; anything recorded on 4.4.1 since 08:34 is lost):
```bash
cd /opt/oscar/oscar-4.4.1-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.4.1-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.3.9-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.3.9-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.4.4 (ORNL merge, nightly job): live deployment (2026-12-11)
The live build before this was `/opt/oscar/oscar-4.4.1-mjd948.1` (tag `v4.4.1-mjd948.1`); `main` already
contained it in every repo. ORNL 4.4.4 (Gelato) brings 4.4.2 and 4.4.3 with it and upgrades any 4.x in place. Linux
changes: single-pass streaming backup creation/verification with the compiled `oscar-tar-validate` tar-header
validator (`#277`), allowlisted `< 15 MiB` daily-journal confirmation, and the `/lane-view` SWR chart-blanking fix
on live 1 Hz lanes (`ORNL/oscar-viewer#145`). 4.4.2/4.4.3 are mostly Windows/WSL (VHDX, cancelable compaction) plus
base-image refreshes and a dev-only `css-what` override. No `.env` keys changed except `OSCAR_VERSION`.

**New in 4.4.4's `oscar.sh upgrade`:** after a successful upgrade it now runs `oscar-update.sh prune-after-upgrade`,
which `rm -rf`s every sibling `/opt/oscar/oscar-*` release dir except the newest-by-mtime one
(`OSCAR_KEEP_PRIOR_RELEASES=1`) and deletes their `oscar*` image tags. That is stricter than this plan's
"keep live + 2 rollbacks", so both the rehearsal and the live upgrade ran with ORNL's opt-out
`OSCAR_UPDATE_SKIP_PRUNE=1` and the usual cleanup below did the pruning. Future runs need the same variable (or
`OSCAR_KEEP_PRIOR_RELEASES=2` in `.env`).

- **Pins:** parent `nightly/v4.4.4` (merge of `v4.4.4`; only the submodule pointers conflicted), osh-core `3c1b0ac0`
  (unchanged; already contains ORNL's `22e8cf36`), modules `1f7f9fe5` (merge of ORNL `f22caefb`, clean), viewer
  `2b22d025` (merge of ORNL `835f8592`, clean), osh-addons `69e0870a`, video-guides `ec23a3f` (unchanged). Every line
  our side added since the merge base is still present after the merge in every repo (no silent loss).
- **Release:** `oscar-4.4.4-mjd948.1.zip`, SHA-256 `1fe1c2c5de44e40d…`.
- **Checks before the build:** viewer lint/tsc, 598/598 component tests (70 specs), build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350 920 (18 skipped) with the root-only
  `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`; PostGIS 170 with the 7
  root-only failures plus the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone. All 10 fail
  identically on a clean ORNL v4.4.4 checkout. PostGIS tiered 107/107 (on `oscar-postgis:4.4.1`).

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.4.1-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.4.4; disk peak 64 % | 6 s + 1 s (103 MB) + 100 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded (one RS-350 WebID-attach NPE at start, as before) | |
| rollback: stop, restore, start 4.4.1-mjd948.1 | healthy, new occupancies, 0 ERROR | 6 s + 0 s + 60 s |

**Live:** `/opt/oscar/oscar-4.4.4-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built
beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.4.4-mjd948.1`.
Outage 08:28:39–08:32:51 UTC (252 s): `oscar.sh stop` 7 s, snapshot `/opt/oscar/snapshots/pre-v4.4.4-mjd948.1`
31 s (771 MB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 214 s. The upgrade re-pointed the host-admin,
host-health, sandbox and usb-backup agent/status units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; lane
status records written after the start (08:30:30 UTC). The only ERROR lines are Patrol 1's RS-350 retrying its
offline site simulator (plus its WebID subscription failing once for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.4.4 since 08:32 is lost):
```bash
cd /opt/oscar/oscar-4.4.4-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.4.4-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.4.1-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.4.1-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.4.7 (ORNL merge, nightly job): live deployment (2026-12-12)
The live build before this was `/opt/oscar/oscar-4.4.4-mjd948.1` (tag `v4.4.4-mjd948.1`); `main` already
contained it in every repo. ORNL 4.4.7 (Gelato) brings 4.4.5 and 4.4.6 with it and upgrades any 4.x in place.
Linux-relevant changes: `oscar-postgis` is now built on digest-pinned `postgres:19-trixie` + PGDG PostGIS 3.7
(multi-arch, same PG 19.0 / PostGIS 3.7.0 and `PGDATA` layout; no collation warnings on live's data),
`libva-drm2` in the OSCAR image (ARM64 FFmpeg), a wait-for-backup gate in `oscar.sh upgrade` (pauses an active
`oscar-continual-backup.timer` and waits up to 1800 s for a running backup or storage lock; backups are disabled
here, so it passed straight through), a metadata-only backup-cleanup fast path in `oscar-storage.sh`, and additive
`/health` maintenance fields plus `POST /system-update/cancel-wait`. The rest is Windows (Maintenance Utility GUI,
S4U broker, WSL guest patch/reboot) and docs/screenshots. No `.env` keys changed except `OSCAR_VERSION`.
`oscar.sh upgrade` still prunes prior releases, so it ran with `OSCAR_UPDATE_SKIP_PRUNE=1` again.

- **Pins:** parent `nightly/v4.4.7` (merge of `v4.4.7`; only the submodule pointers conflicted), osh-core `3c1b0ac0`
  (unchanged; already contains ORNL's `22e8cf36`), modules `7cc66cc8` (merge of ORNL `7fd323d6`, clean), viewer
  `8e15240f` (merge of ORNL `b0bf6b8d`, clean), osh-addons `69e0870a` (unchanged), video-guides `b650ad5c`. No fork
  diff shrank against ORNL's previous pins (no silent loss).
- **Release:** `oscar-4.4.7-mjd948.1.zip`, SHA-256 `fe23e444a0e5eaf4…`.
- **Checks before the build:** viewer lint/tsc, 600/600 component tests (70 specs), build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350 922 (18 skipped) with the root-only
  `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`; PostGIS 170 with the 7
  root-only failures plus the 2 knock-ons (`backgroundOperation…`, `readSessionPool…`), which pass alone. All 10 fail
  identically on a clean ORNL v4.4.7 checkout. PostGIS tiered 107/107 (on `oscar-postgis:4.4.4`).

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.4.4-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.4.7; disk peak 64 % | 6 s + 1 s (102 MB) + 123 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 29/29) | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded (one RS-350 WebID-attach NPE at start, as before); PostgreSQL log clean | |
| rollback: stop, restore, start 4.4.4-mjd948.1 | healthy, new occupancies, 0 ERROR | 6 s + 0 s + 59 s |

**Live:** `/opt/oscar/oscar-4.4.7-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built
beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.4.7-mjd948.1`.
Outage 08:29:54–08:34:19 UTC (265 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.4.7-mjd948.1`
30 s (859 MB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 229 s. The upgrade re-pointed the host-admin,
host-health, sandbox and usb-backup agent/status units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 29/29 and `archive verify` pass; 0 "mutable and immutable"; lane
status records written after the start (08:31:57 UTC). The only ERROR lines are Patrol 1's RS-350 retrying its
offline site simulator (plus its WebID subscription failing once for the same reason).

**Rollback** (only together with the snapshot; anything recorded on 4.4.7 since 08:34 is lost):
```bash
cd /opt/oscar/oscar-4.4.7-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.4.7-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.4.4-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.4.4-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.5.0 (ORNL merge, by hand): live deployment (2026-12-13)
The live build before this was `/opt/oscar/oscar-4.4.7-mjd948.1` (tag `v4.4.7-mjd948.1`); `main` contains it in every
repo. ORNL 4.5.0 (tag `v4.5.0`, oscar `3f8417c`; 4.4.8 and 4.4.9 come with it) retires the Vaadin SensorHub admin
(`/sensorhub/admin`) for the viewer's `/admin` console and the `/sensorhub/oscar/admin/*` API. Its Mobile Detectors
API only knew the RS-350 and D5, so it refused our phone lanes, and with the Vaadin console gone nothing could make a
phone's `mobile-ingest` account. The merge and our fixes were done by hand (mjd948/osh-oakridge-modules#7,
mjd948/oscar-viewer#2, mjd948/oscar#3); the nightly job then ran on `nightly/v4.5.0` (= `main`) on Mike's request.
4.4.8/4.4.9 on Linux: only the dashboard exception-strip dark-mode contrast, localized default SOP playbook and
dependency updates (the rest is the macOS `oscar-linux` VM). No `.env` keys changed except `OSCAR_VERSION`.

- **Pins:** parent `nightly/v4.5.0` (merge of `v4.5.0`, mjd948/oscar#3), modules `080b1b99` (#7 at `31494b64`: 4.5.0
  merge, phone lanes in the admin API, the Users page makes `mobile-ingest` accounts; plus the build's synced copy of
  `README-mobile-detector.md` in `src/main/resources`), viewer `e0865870` (#2: phone option in Mobile Detectors,
  Phone Upload role on Users), osh-core `3c1b0ac0` (contains ORNL's `22e8cf36`), osh-addons `69e0870a` and
  video-guides `eb9be768` = ORNL's pins.
- **Release:** `oscar-4.5.0-mjd948.1.zip`, SHA-256 `dda0efb74289f451…`.
- **Checks before the build:** viewer lint/tsc, 619/619 component tests (73 specs), build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350 941 (18 skipped; incl.
  `AdminMobilePhoneDetectorTest` and 18 phone-driver tests) with the root-only
  `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`; PostGIS 170 with the 7
  root-only failures plus the 2 knock-ons, which pass alone. All 10 fail identically on a clean ORNL v4.5.0 checkout.
  PostGIS tiered 107/107 (on `oscar-postgis:4.4.7`). `:sensorhub-webui-oscar:test` is gone with the Vaadin module.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.4.7-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.0; disk peak 64.7 % (Cypress cache removed first) | 5 s + 1 s (91 MB) + 123 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`tools/live-upgrade/admin-phone-check.mjs`, `SAVE=1`) | loads; Mobile Detectors lists Phone 1 as `OSCAR_MIKE_PHONE` at `/sensorhub/buckets/mobile/PHONE1`; Edit shows Allowed Users / Silence Timeout, no host/port; Save and apply succeeds; Users shows `phone1` as OSCAR-MIKE Phone Upload | |
| migration | `LegacyAdminConfigMigrator` removed 1 `AdminUIModule` entry with a `0600` `.bak`; phone lane, `mobile-ingest` role and `phone1` unchanged after the save; `/sensorhub/admin` -> 302 `/admin/`, `/sensorhub/admin/*` -> 404 | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded (one WebID-attach NPE at start, as before) | |
| rollback: stop, restore, start 4.4.7-mjd948.1 | healthy, new occupancies, 0 ERROR; the snapshot's `config.json` brings the Vaadin admin back (200) | 6 s + 0 s + 59 s |

**Live:** `/opt/oscar/oscar-4.5.0-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built
beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.5.0-mjd948.1`.
Outage 19:30:10–19:33:45 UTC (215 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.5.0-mjd948.1`
35 s (847 MB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 174 s. The upgrade re-pointed all five units that named
the 4.4.7 dir (host-admin agent, host-health, sandbox agent, usb-backup agent and status); `daemon-reload` run.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(the 4 NSDD Site Sim portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass; 0 "mutable and immutable"; new
occupancies on all four portal lanes from 19:31 UTC. The only ERROR lines are Patrol 1's RS-350 retrying its offline
site simulator. 4.5.0 read-only checks (no saves on live): `/admin` loads; Mobile Detectors lists Phone 1 as
`OSCAR_MIKE_PHONE` (STARTED) and Edit shows Allowed Users / Silence Timeout with no host or port; Users shows `phone1`
as OSCAR-MIKE Phone Upload; `config.json` keeps the `mobile-ingest` role, `phone1` and the phone lane
(`allowedUsers ["phone1"]`, 30 s); the migrator removed the Vaadin entry and wrote `config.json.bak.20261213193109`;
`/sensorhub/admin` redirects to `/admin/`. Still to check by Mike on the Pixel: Test connection and a live upload.

**Rollback** (only together with the snapshot; restore `config.json` from the snapshot, not the migrator's
`.bak`, since 4.4.7 still loads the Vaadin entry; anything recorded on 4.5.0 since 19:33 is lost):
```bash
cd /opt/oscar/oscar-4.5.0-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.0-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.4.7-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.4.7-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.5.8 (ORNL merge, nightly job): live deployment (2026-12-16)
The live build before this was `/opt/oscar/oscar-4.5.0-mjd948.1` (tag `v4.5.0-mjd948.1`); `main` contains it in every
repo. ORNL 4.5.8 (Gelato; 4.5.1–4.5.7 come with it, 4.5.4/4.5.5 carry our phone detector in ORNL's form, which `main`
took on 2026-12-15) is security and maintenance work: request logs no longer trust a client-supplied address and
mask secrets in URLs, support-bundle downloads are rate-limited (12/min/user), defensive bounds in the Rapiscan and
Aspect parsers, FFmpeg 8, Modbus update, tighter operator/viewer bucket and control permissions. No `.env` keys changed
except `OSCAR_VERSION`.

First attempt (run `20261216T080006Z`, release name `v4.5.8-mjd948.1`): tests and rehearsal passed, but on live
`oscar.sh upgrade` timed out because Patrol 1's site RS-350 port (10.235.20.94:10110/10111) hung ~50 s per connect
instead of refusing, so start-up took 11–16 min. Rolled back (snapshot restore, 1060 s outage). That dir, its snapshot
`pre-v4.5.8-mjd948.1` and the `*.pre-restore-20261216T084020Z` copies are kept for a human. From ~10:48 UTC the port
refused at once again (2 ms), so this run deployed the same merge under the next free name, `v4.5.8-mjd948.2`.

- **Pins:** parent `nightly/v4.5.8` `0a89d85` (merge of `v4.5.8`; only the submodule pointers conflicted), osh-core
  `1a6b56b7` (merge of ORNL `f4ff3baf`, clean), modules `05438c97` (merge of ORNL `fac294ba`, clean), viewer `66623f54`
  (merge of ORNL `2c91fb3c`, clean), osh-addons `6fe6d66c` and video-guides `cf2885ed` = ORNL's pins. No silent loss:
  the only fork diff left in the submodules is the D5 `SharedReceiveDataTest`; parent keeps all our tools.
- **Release:** `oscar-4.5.8-mjd948.2.zip`, SHA-256 `d236233edcce9621…`.
- **Checks before the build (re-run, test tasks forced with `--rerun`):** viewer lint/tsc, 624/624 component tests,
  build; phone contract check OK (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/PostGIS
  1149 (19 skipped) with the 10 known failures: root-only `HostAdminBridgeAndServletTest >
  rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`, the 7 root-only PostGIS ones and the 2 knock-ons
  (`backgroundOperation…`, `readSessionPool…`, both pass alone). All 10 fail identically on a clean ORNL v4.5.8
  checkout (proved in run `20261216T080006Z`, same commits). PostGIS tiered 107/107 (on `oscar-postgis:4.5.0`).

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.5.0-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video, Patrol 1 moving) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.8; disk peak 65.6 % for a moment (4.4.4/4.4.7 images removed first) | 6 s + 1 s (107 MB) + 130 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows Allowed Users / Silence Timeout, no host/port; save and apply succeeds | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.5.0-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 1 s + 59 s |

**Live:** `/opt/oscar/oscar-4.5.8-mjd948.2` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/
`secrets/`/`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built
beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.5.8-mjd948.2`.
Outage 11:30:52–11:33:55 UTC (183 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.5.8-mjd948.2`
9 s (1.1 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 168 s. The upgrade re-pointed all five units that named
the 4.5.0 dir (host-admin agent, host-health, sandbox agent, usb-backup agent and status) itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before
(4 portal lanes online with video; Patrol 1 offline before and after, its site simulator is down);
`check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass; 0 "mutable and immutable"; new
occupancies after the start. The only ERROR lines are Patrol 1's RS-350 retrying its offline site (plus its WebID
subscription and occupancy child failing once at start for the same reason, as on every deploy since 4.4.1).
`config.json` on start-up (11:31:21): ORNL's added operator/viewer deny entries (mobile/sitemap/spreadsheets buckets,
controls, lane relay); the phone lane (`allowedUsers ["phone1"]`, 30 s), `mobile-ingest` and `phone1` unchanged; and
Patrol 1's stale persisted `Patrol 1 - Occupancy` subsystem entry is gone. The lane builds a fresh occupancy child
with a new id on every start (live 4.5.0 already ignored the saved id `73b43263…`), so nothing is lost; check that
Patrol 1 records occupancies when its backpack is back.

**Rollback** (only together with the snapshot; anything recorded on 4.5.8 since 11:33 is lost):
```bash
cd /opt/oscar/oscar-4.5.8-mjd948.2 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.8-mjd948.2 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.0-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.0-mjd948.1 dir
and run `systemctl daemon-reload`. While Patrol 1's site port is down, a start can be slow if it hangs again rather
than refusing; then wait for healthy and run `oscar.sh start` a second time.

## Update to 4.5.12 (ORNL merge, nightly job): live deployment (2026-12-17)
The live build before this was `/opt/oscar/oscar-4.5.8-mjd948.2` (tag `v4.5.8-mjd948.2`); `main` contains it in every
repo. ORNL 4.5.12 (Gelato; 4.5.9–4.5.11 come with it): viewer moved to Material UI v9 (4.5.9); Parquet compaction lock
escalation, live multi-operator Wallboard sync and media-retention resilience (4.5.11); fail-soft Ubuntu 26.04/24.04
Autoinstall USB with a macOS creator, a 2-tier Local Site Root CA for self-signed TLS, an Event Details
`Video | Pictures` toggle, storage-maintenance health telemetry (`/health`, `/sensorhub/oscar/diagnostics/storage-maintenance`,
support bundles), bounded compaction catch-up with disk-headroom guards and APT mirror failover (4.5.12). No database
DDL changes; no `.env` keys changed except `OSCAR_VERSION`.

- **Pins:** parent `nightly/v4.5.12` `dcb7e5c` (merge of `v4.5.12`; only the modules/viewer submodule pointers
  conflicted). `git merge` (git 2.47.3) aborted with "Could not read 83ae5d59… (repository corrupt)": it looked up a
  viewer commit inside the modules repo. The merge was recorded from `git merge-tree --write-tree main v4.5.12`
  (`95e0a7ed`) plus the five submodule pointers, with parents `main` and `v4.5.12`. osh-core `1a6b56b7` unchanged (its
  tree already equals ORNL's pin `f4ff3baf`), modules `d2a5827f` (merge of ORNL `9d1ba3ae`, clean), viewer `e0674f99`
  (merge of ORNL `8e59bc9a`, clean), osh-addons `31741f96` and video-guides `27363b1` = ORNL's pins. No silent loss:
  the fork diff left is the D5 `SharedReceiveDataTest` (modules) and our parent tools, the same as before the merge.
- **Release:** `oscar-4.5.12-mjd948.1.zip`, SHA-256 `675dd8a4202c7a67…`.
- **Checks:** viewer lint/tsc, 637/637 component tests, build; phone contract check OK (7 tests); release metadata +
  4 node tests; gradle modules/osh-core/RS-350/PostGIS 819 (15 skipped) with the same 10 known failures as 4.5.8
  (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`, 7 root-only
  PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). The tested source of those
  modules is byte-identical to ORNL v4.5.12 (osh-core and osh-addons trees equal ORNL's pins, modules differs only by
  the extra D5 test), so they are ORNL's. PostGIS tiered 108/108 (on `oscar-postgis:4.5.8`).
- **Patrol 1 is gone from live:** an admin deleted it in the console on 2026-12-16 11:50:47 UTC ("Deleted module
  Patrol 1"), after the 4.5.8 run ended. Rehearsal and gate therefore ran acceptance with `MOBILE=""`.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks):

| step | result | time |
|---|---|---|
| baseline 4.5.8-mjd948.2 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.12; disk peak 64.6 % (viewer `node_modules`/`.next` removed first) | 6 s + 1 s (111 MB) + 191 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30); storage-maintenance endpoint `OK` | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows Allowed Users / Silence Timeout, no host/port; save succeeds | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.5.8-mjd948.2 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 60 s |

**Live:** `/opt/oscar/oscar-4.5.12-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled, `OSCAR_GUI_UPDATE=disabled`,
`OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside live. `config.json` saved
to `/opt/oscar/snapshots/config.json.pre-v4.5.12-mjd948.1`. Site RS-350/D5 ports refused at once (2 ms) beforehand.
Outage 08:34:58–08:36:31 UTC (93 s): `oscar.sh stop` 5 s, snapshot `/opt/oscar/snapshots/pre-v4.5.12-mjd948.1` 16 s
(1.1 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 72 s. The upgrade re-pointed all five units (host-admin agent,
host-health, sandbox agent, usb-backup agent and status) itself; disk peak 63.5 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; `config.json` identical to the pre-upgrade copy (16 modules).

**Rollback** (only together with the snapshot; anything recorded on 4.5.12 since 08:36 is lost):
```bash
cd /opt/oscar/oscar-4.5.12-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.12-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.8-mjd948.2 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.8-mjd948.2 dir
and run `systemctl daemon-reload`.

## Update to 4.5.17 (ORNL merge, nightly job): live deployment (2026-12-18)
The live build before this was `/opt/oscar/oscar-4.5.12-mjd948.1` (tag `v4.5.12-mjd948.1`); `main` contains it in every
repo. ORNL 4.5.17 (Gelato; 4.5.13–4.5.16 come with it): disk hygiene and image-retention pruning (4.5.13); BIOS/UEFI
field guidance, `docs/TROUBLESHOOTING_GUIDE.md` and in-app Help troubleshooting panels (4.5.14); faster Parquet/PostgreSQL
overlay reads and compaction, automatic `ANALYZE` of tables missing planner statistics, single-backup disk-leak fix (4.5.15);
11-language guided installer and headless `tty1` appliance console (4.5.16); `oscar.sh os-patch` Ubuntu/Docker
security-patch engine, `/boot` and OS-update host-health telemetry and Host-Admin OS patch controls (4.5.17). No database
DDL changes; no `.env` keys changed except `OSCAR_VERSION`.

- **Pins:** parent `nightly/v4.5.17` `ba1acc0` (merge of `v4.5.17`; only the modules/viewer submodule pointers
  conflicted). `git merge` (git 2.47.3) again aborted with "Could not read 83ae5d59… (repository corrupt)", so the merge
  was recorded from `git merge-tree --write-tree main v4.5.17` plus the five submodule pointers (`commit-tree` with
  parents `main` and `v4.5.17^{commit}`). osh-core `1a6b56b7` unchanged (already contains ORNL's pin `f4ff3baf`),
  modules `a8d1497e` (merge of ORNL `e6397c83`, clean), viewer `6201797e` (merge of ORNL `e94a13d6`, clean), osh-addons
  `aa3cc876` and video-guides `7f136c6` = ORNL's pins. No silent loss: our own diff from ORNL (modules: the D5
  `SharedReceiveDataTest`; viewer: none; parent: 38 tool/doc files) is fully present after the merge.
- **Release:** `oscar-4.5.17-mjd948.1.zip`, SHA-256 `4428923a5df3cb70…`.
- **Checks:** viewer lint (= `tsc --noEmit`), 638/638 component tests, build; phone contract check OK (7 tests); release
  metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS 1239 (21 skipped) with the same 10 known failures
  as 4.5.12 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`, 7
  root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). The tested Java source is
  byte-identical to ORNL v4.5.17 except the extra D5 test. PostGIS tiered 108/108 (on `oscar-postgis:4.5.12`).
- **Disk:** the 4.5.17 pre-build inside dind peaked at 64.9 %; before the upgrade step unused host images
  (`oscar-postgres-dist-builder:latest`, `eclipse-temurin:21-jre`, `debian:12`, `python:3-alpine`,
  `nginxinc/nginx-unprivileged:1.28.1-alpine`, 1.7 GB) and the 4.5.0 zip were removed.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.5.12-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.17; disk peak 64.6 % | 6 s + 0 s (102 MB) + 103 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30); storage-maintenance endpoint 200 | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows Allowed Users / Silence Timeout, no host/port; save succeeds | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.5.12-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 1 s + 54 s |

**Live:** `/opt/oscar/oscar-4.5.17-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled, `OSCAR_GUI_UPDATE=disabled`,
`OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside live. `config.json` saved
to `/opt/oscar/snapshots/config.json.pre-v4.5.17-mjd948.1`. Site RS-350/D5 ports (10110/10111) refused beforehand.
Outage 08:30:21–08:31:42 UTC (81 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.5.17-mjd948.1` 6 s
(1.2 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s. The upgrade re-pointed all five units itself; disk peak 62.5 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.5.17 since 08:31 is lost):
```bash
cd /opt/oscar/oscar-4.5.17-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.17-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.12-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.12-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.5.18 (ORNL merge, nightly job): live deployment (2026-12-19)
The live build before this was `/opt/oscar/oscar-4.5.17-mjd948.1` (tag `v4.5.17-mjd948.1`); `main` contains it in every
repo. ORNL 4.5.18 (Gelato): shared Linux maintenance helper `dist/release/oscar-common.sh` with PID-owned
continual-backup pause markers and 15 s self-healing of a stalled `oscar-continual-backup.timer` (plus 4 new
`oscar-host-health.sh` timer fields); Windows PowerShell 5.1 `wsl.exe` stderr guard; bounded `MONTHLY_EVENTS` overlay
defragmentation (threshold 256, settled age 7 days; osh-addons#54) with autovacuum invariant tests; viewer Custom
Dashboards on `react-grid-layout` v2 plus Dependabot updates (oscar-viewer#186). No database DDL changes; no `.env`
keys changed except `OSCAR_VERSION`.

- **Pins:** parent `nightly/v4.5.18` `0989c9d` (merge of `v4.5.18`; only the modules/viewer submodule pointers
  conflicted). `git merge` (git 2.47.3) again aborted with "Could not read 83ae5d59… (repository corrupt)" (a viewer
  commit looked up in the modules repo), so the merge was recorded from `git merge-tree --write-tree main v4.5.18`
  plus the five submodule pointers (`commit-tree` with parents `main` and `v4.5.18^{commit}`). osh-core `1a6b56b7`
  unchanged (already contains ORNL's pin `f4ff3baf`; content identical), modules `ba952e95` (merge of ORNL
  `1b4c5445`, clean), viewer `99eb2dbd` (merge of ORNL `b507e860`, clean), osh-addons `2e1934f3` and video-guides
  `d2cf6272` = ORNL's pins. No silent loss: our own diff from ORNL (modules: the D5 `SharedReceiveDataTest`; viewer:
  none; parent: 35 tool/doc files) is fully present after the merge.
- **Release:** `oscar-4.5.18-mjd948.1.zip`, SHA-256 `cd06be0f4ac0b048…`.
- **Checks:** viewer lint (= `tsc --noEmit`), 639/639 component tests (78 specs), build; phone contract check OK (7
  tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS 1239 (21 skipped) with the
  same 10 known failures as 4.5.17 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). The tested Java
  source is byte-identical to ORNL v4.5.18 except the extra D5 test. PostGIS tiered 108/108 (on `oscar-postgis:4.5.17`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, build cache and the 4.5.8 zip removed before the
  rehearsal (57.7 %); the rehearsal upgrade peaked at 64.9 %.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.5.17-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.18; disk peak 64.9 % | 6 s + 1 s (85 MB) + 101 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30); storage-maintenance endpoint 200 | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows Allowed Users / Silence Timeout, no host/port; save succeeds | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts; occupancies recorded | |
| rollback: stop, restore, start 4.5.17-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.5.18-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed; `-Xmx4g`, backups disabled, `OSCAR_GUI_UPDATE=disabled`,
`OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside live. `config.json` saved
to `/opt/oscar/snapshots/config.json.pre-v4.5.18-mjd948.1`. Site RS-350/D5 ports (10110/10111) refused beforehand.
Outage 08:29:15–08:30:41 UTC (86 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.5.18-mjd948.1` 14 s
(1.3 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 66 s. The upgrade re-pointed all five units itself; disk peak 62.9 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.5.18 since 08:30 is lost):
```bash
cd /opt/oscar/oscar-4.5.18-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.18-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.17-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.17-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.5.20 (ORNL merge, nightly job): live deployment (2026-12-20)
The live build before this was `/opt/oscar/oscar-4.5.18-mjd948.1` (tag `v4.5.18-mjd948.1`); `main` contains it in every
repo. ORNL 4.5.20 (Gelato; 4.5.19 comes with it, optional Wi-Fi in the autoinstaller/TUI and `oscar.sh configure-wifi`):
ingest-boundary and extension hardening. Phone ingest is fail-closed (a phone lane with empty `allowedUsers` refuses
uploads with 403; our Phone 1 lane lists `phone1`, so it is unaffected); lane-bound `oscar_mob_*` Bearer tokens with a
QR "Pair Phone" dialog (`/sensorhub/session/admin/mobile-tokens`, `svc-mob-*` service users); gateway
`location ^~ /sensorhub/buckets/mobile/` (18 MB, `limit_req` 20 r/s burst 40, 429) and in-app `IngestRateLimiter`;
`StorageHeadroomGuard` 507 below `OSCAR_UPLOAD_MIN_FREE_MB`; mobile quotas and a 90-day `.n42` spool sweep; XXE-safe N42
validation and PNG/JPEG magic-byte checks before persisting; optional EML SHA-256/Ed25519 verification. No database DDL
changes. New `.env` keys (carried with ORNL's defaults): `OSCAR_MOBILE_LANE_QUOTA_MB=1024`,
`OSCAR_MOBILE_BUCKET_QUOTA_MB=8192`, `OSCAR_UPLOAD_MIN_FREE_MB=2048`, `OSCAR_MOBILE_SPOOL_RETENTION_DAYS=90`,
`OSCAR_EML_ALLOWED_SHA256=`, `OSCAR_EML_SIGNING_PUBKEY=`.

- **Pins:** parent `nightly/v4.5.20` `ff2efa3` (merge of `v4.5.20`; only the modules/viewer submodule pointers
  conflicted, set to the merges below; this time plain `git merge` worked, only `git merge-tree` hit the "Could not
  read 83ae5d59…" lookup). osh-core `1a6b56b7` unchanged (already contains ORNL's pin `f4ff3baf`), modules `2561a344`
  (merge of ORNL `9d73de7e`, clean), viewer `4624876e` (merge of ORNL `540a6afe`, clean), osh-addons `2e1934f3` and
  video-guides `d2cf6272` = ORNL's pins. No silent loss: our own diff from ORNL (modules: the D5
  `SharedReceiveDataTest`; viewer: none; parent: tool/doc files) is fully present after the merge.
- **Tool fix:** `b0ed183` `merge-env.py` now lists missing `.env` keys containing digits (it missed
  `OSCAR_EML_ALLOWED_SHA256`).
- **Release:** `oscar-4.5.20-mjd948.1.zip`, SHA-256 `ce465c891de877e1…`.
- **Checks:** viewer lint (= `tsc --noEmit`), 641/641 component tests, build; phone contract check OK (7 tests);
  release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS 1252 (21 skipped; now incl.
  `N42ValidationAndEmlSupplyChainTest`) with the same 10 known failures as 4.5.18 (root-only
  `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`, 7 root-only PostGIS,
  knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). The tested Java source is byte-identical
  to ORNL v4.5.20 except the extra D5 test. PostGIS tiered 108/108 (on `oscar-postgis:4.5.18`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, build cache and the 4.5.12 zip removed before the
  rehearsal (58.0 %); the rehearsal upgrade peaked at 65.2 % (just over the 65 % rule; ORNL prunes at 75 %).

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.5.18-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.20; disk peak 65.2 % | 6 s + 0 s (85 MB) + 105 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows Allowed Users / Silence Timeout, no host/port; save succeeds | |
| `phone_mock.py` as `phone1` (password file `/root/oscar-phone1-password.txt`) | 401 "Failed Basic authentication" on 4.5.20 **and** on 4.5.18 after rollback: the saved password no longer matches the account, not a 4.5.20 change | |
| server log | 0 ERROR, 0 "mutable and immutable", 0 restarts | |
| rollback: stop, restore, start 4.5.18-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |
| second upgrade (clean, no phone traffic) | healthy; occupancies recorded on 4.5.20; 0 ERROR | 114 s |

**Live:** `/opt/oscar/oscar-4.5.20-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (`OSCAR_VERSION` changed, no Java flags added; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept) plus the six new keys above. New version, so no
re-tagging. Images pre-built beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.5.20-mjd948.1`.
Site RS-350/D5 ports (10110/10111) refused beforehand. Outage 08:30:33–08:31:57 UTC (84 s): `oscar.sh stop` 6 s,
snapshot `/opt/oscar/snapshots/pre-v4.5.20-mjd948.1` 9 s (1.2 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s.
The upgrade re-pointed all five units itself; disk peak 63.1 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.5.20 since 08:31 is lost):
```bash
cd /opt/oscar/oscar-4.5.20-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.20-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.18-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.18-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.5.21 (ORNL merge, nightly job): live deployment (2026-12-21)
The live build before this was `/opt/oscar/oscar-4.5.20-mjd948.1` (tag `v4.5.20-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.5.21 (Gelato): EML Alarm Assessment runtime trust-boundary hardening
(osh-oakridge-modules#193: a pinned trust anchor is required only when `OSCAR_DISABLE_UNSIGNED_JAR_EXTENSIONS=true`,
which we leave at its default `false`; DOCTYPE/ENTITY pre-scan; bounded pool/evaluation timeouts failing closed to
INVESTIGATE); RadComm Syclone `<RadSamplerData>` XML accepted by the WebID pre-persist validator (#208; phone ingest
stays N42-only); QR "Pair Phone" dialog no longer clips (oscar-viewer#189); refreshed manual screenshots and video
guides; junit 4.13.2 test bumps. No database DDL changes; no `.env` keys changed except `OSCAR_VERSION`.

- **Pins:** parent `nightly/v4.5.21` `6b696f8` (merge of `v4.5.21`; only the modules/viewer submodule pointers
  conflicted, set to the merges below). The first `git merge` attempt aborted again with "Could not read 83ae5d59…
  (repository corrupt)"; an immediate retry from a clean index worked. osh-core `1a6b56b7` unchanged (already contains
  ORNL's pin `f4ff3baf`; content identical), modules `8a24b0e7` (merge of ORNL `49cb790d`, clean), viewer `6fc4063b`
  (merge of ORNL `394f471b`, clean), osh-addons `2e1934f3` and video-guides `ecbbd70c` = ORNL's pins. No silent loss:
  our own diff from ORNL (modules: the D5 `SharedReceiveDataTest`; viewer: none; parent: 35 tool/doc files, +5411/-4)
  is identical before and after the merge.
- **Release:** `oscar-4.5.21-mjd948.1.zip`, SHA-256 `c9981fe7db09c72e…`.
- **Checks:** viewer lint (= `tsc --noEmit`), 641/641 component tests, build; phone contract check OK (7 tests);
  release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS 1255 (21 skipped) with the same 10
  known failures as 4.5.20 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). The tested Java
  source is byte-identical to ORNL v4.5.21 except the extra D5 test. PostGIS tiered 108/108 (on `oscar-postgis:4.5.20`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, build cache, the 4.5.17 zip and `~/.gradle/{caches,wrapper}`
  removed before the rehearsal (55.8 %); the rehearsal upgrade peaked at 63.0 %.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.5.20-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.21; disk peak 63.0 % | 5 s + 1 s (85 MB) + 106 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows Allowed Users / Silence Timeout, no host/port; save succeeds | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.5.20-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.5.21-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups
disabled, `OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images
pre-built beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.5.21-mjd948.1`. Site RS-350/D5
ports (10110/10111) refused beforehand. Outage 08:26:06–08:27:29 UTC (83 s): `oscar.sh stop` 6 s, snapshot
`/opt/oscar/snapshots/pre-v4.5.21-mjd948.1` 9 s (1.2 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 68 s. The upgrade
re-pointed all five units itself; disk peak 60.8 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.5.21 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.5.21-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.21-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.20-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.20-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.5.24 (ORNL merge, nightly job): live deployment (2026-12-22)
The live build before this was `/opt/oscar/oscar-4.5.21-mjd948.1` (tag `v4.5.21-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.5.24 (Gelato) brings 4.5.22 and 4.5.23 with it, the three "Pre-Public-Test
Modernization" tracks: 4.5.22 retires unused drivers (Kromek D5/D3S, proximity, z-wave, tstar, d5-occupancy,
`tools/postgis-test`, `d5_mock.py`) and switches `settings.gradle` to an explicit project list (the phone driver is in
it), JAXB 4 / OpenCSV 5.12 / TypeScript 7, CodeQL/SBOM/Trivy CI; 4.5.23 splits large storage, auth and viewer classes
behind characterization tests (no behaviour change), fixes a wallboard Page-0 alarm race and `/lane-view` layout shift,
hardens file parsers, keeps the TLS key (and phone SPKI pins) on `refresh-tls`, and adds opt-in SIEM syslog-over-TLS
(off by default); 4.5.24 adds the native OSCAR Installer & Imager and the Go `oscar-ctl` helper. No database DDL
changes; no `.env` keys changed except `OSCAR_VERSION`. Live has no D5 lane, so the D5 retirement removes nothing it uses.

- **Pins:** parent `nightly/v4.5.24` (merge of `v4.5.24`; no file conflicts, only the three submodule pointers). Plain
  `git merge` aborted on the usual "Could not read 83ae5d59… (repository corrupt)"; merging in a temporary
  `git worktree` (submodules not checked out, so git just marks the pointers as conflicts) and setting them with
  `git update-index --cacheinfo` worked first time. osh-core `512604d8` (merge of ORNL `ca2d8673`, clean), modules
  `d1eda79c` (merge of ORNL `be2db1ec`, clean, plus a commit dropping our orphaned D5 `SharedReceiveDataTest`: ORNL deleted
  the D5 driver around it), viewer `249a6bc5` (merge of ORNL `4416c797`, clean), osh-addons `6b13ae9d` and video-guides
  `ab6d8113` = ORNL's pins. No silent loss: all 38 of our parent tool/doc files survive; the submodules now equal ORNL's
  4.5.24 trees exactly (our fork-first work there was already upstream).
- **Release:** `oscar-4.5.24-mjd948.1.zip`, SHA-256 `ba6724622c01297c…`. It does **not** contain ORNL's
  `bin/oscar-ctl-*` binaries (built by ORNL's CI with Go; no Go toolchain here). `oscar.sh` falls back to
  `oscar-setup.sh` for everything except `create-autoinstall-usb`/`image`, which need ORNL's official zip.
- **Checks:** viewer lint (= `tsc --noEmit`), 647/647 component tests, build (bundle budget passes); phone contract
  check OK (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS 1294 with the same 10
  known failures as 4.5.21 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.5.21`). The D5 test blocks were dropped from the gradle list with the driver.
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, build cache and the 4.5.18 zip removed before the
  rehearsal (56.6 %); the rehearsal upgrade peaked at 64.6 %.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.5.21-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.5.24; disk peak 64.6 % | 6 s + 0 s (89 MB) + 130 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.5.21-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.5.24-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups
disabled, `OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images
pre-built beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.5.24-mjd948.1`. Site RS-350/D5
ports (10110/10111) refused beforehand. Outage 08:28:00–08:29:35 UTC (95 s): `oscar.sh stop` 6 s, snapshot
`/opt/oscar/snapshots/pre-v4.5.24-mjd948.1` 20 s (1.3 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s. The upgrade
re-pointed all five units itself; disk peak 63.1 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; new occupancies on all 4 portal lanes; `config.json` identical to the
pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.5.24 since 08:29 is lost):
```bash
cd /opt/oscar/oscar-4.5.24-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.5.24-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.21-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.21-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.0 (ORNL merge, nightly job): live deployment (2026-12-23)
The live build before this was `/opt/oscar/oscar-4.5.24-mjd948.1` (tag `v4.5.24-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.0 (Empanada) moves the Tier 2 host operations into the Go `oscar-ctl` binary
(`status`, `stop`, `check`, `logs`, `refresh-tls`, `support-bundle`, `site-reference`, `reset-admin-password`,
`remote-access`, `host-health`, `ups`, `host-admin`, `update`), deletes `oscar-remote-access.{sh,ps1}`, slims the other
host scripts to shims and retires `OSCAR_USE_LEGACY_SCRIPTS=1`; adds a Windows NSIS Imager installer; fixes Issue #319
(fast-fail RPM initial connection, live RPM/camera/RS-350 connection errors in `/admin/` Lanes and Mobile Detectors,
`warning`/`startup_failed` outcomes in the Settings Audit Log); and switches `JsonCqlEvaluator` to DuckDB 2.0 lambda
syntax (runtime stays on DuckDB 1.5.6.0). No database DDL changes; no `.env` keys changed except `OSCAR_VERSION`.

- **Pins:** parent `nightly/v4.6.0` (merge of `v4.6.0`; no file conflicts, only the modules and viewer pointers).
  `git merge` aborted on the usual "Could not read 83ae5d59… (repository corrupt)" (the commit is gone from ORNL too:
  "not our ref"); the merge commit was built with `git merge-tree --write-tree`, the five pointers set with
  `git update-index --cacheinfo` in a scratch index, and `git commit-tree -p HEAD -p v4.6.0^{commit}`. osh-core
  `512604d8` unchanged (already contains ORNL's `ca2d8673`), modules `3be58220` (merge of ORNL `ea6df547`, clean),
  viewer `b4c4bae2` (merge of ORNL `12335dda`, clean), osh-addons `de99d353` and video-guides `4db228a0` = ORNL's pins.
  No silent loss: all 38 of our parent tool/doc files still differ from ORNL as before; the submodules equal ORNL's
  4.6.0 trees exactly (no fork-only content there).
- **Release:** `oscar-4.6.0-mjd948.1.zip`, SHA-256 `d8538ac003cc184f…`. **New in 4.6.0: `oscar.sh stop`/`status` and the
  host agents fail closed without `bin/oscar-ctl-*`**, and this host has no Go toolchain. Our `oscar-ctl/`,
  `dist/release/` and `build.gradle` are byte-identical to ORNL v4.6.0, so ORNL's official binaries were staged into
  `build/oscar-ctl/bin` before `gradlew build`: taken from ORNL's `oscar-4.6.0.zip` release asset after its Ed25519
  signature verified against `dist/release/release-signing-pubkey.pem` (and its SHA-256 matched). `oscar-ctl-linux-amd64`
  SHA-256 `38a6b180e8a598b1…` (`oscar-ctl 4.6.0 (linux/amd64, go1.26.11)`). Future builds need the same staging (or Go).
- **Checks:** viewer lint (= `tsc --noEmit`), 656/656 component tests, build (bundle budget passes); phone contract
  check OK (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS 1307 with the same 10
  known failures as 4.5.24 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.5.24`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, build cache and the 4.5.20 zip removed before the
  rehearsal (56.8 %); the rehearsal upgrade touched 65.0 % for ~10 s (two 5 s samples) while dind rebuilt the images.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.5.24-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.0; disk peak 65.0 % | 6 s + 0 s (91 MB) + 131 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (now via `oscar-ctl`) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: `oscar.sh stop` (via `oscar-ctl`), restore, start 4.5.24-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.0-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups
disabled, `OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images
pre-built beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.6.0-mjd948.1`. Site RS-350/D5
ports (10110/10111) refused beforehand. Outage 08:29:04–08:30:30 UTC (86 s): `oscar.sh stop` 6 s, snapshot
`/opt/oscar/snapshots/pre-v4.6.0-mjd948.1` 10 s (1.3 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s. The upgrade
re-pointed all five units itself; disk peak 63.4 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; a new real occupancy recorded at 08:35:15; `config.json` identical to the
pre-upgrade copy; host-health snapshot written by the new dir's `oscar-ctl`.

**Rollback** (only together with the snapshot; anything recorded on 4.6.0 since 08:30 is lost):
```bash
cd /opt/oscar/oscar-4.6.0-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.0-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.5.24-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.5.24-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.1 (ORNL merge, nightly job): live deployment (2026-12-24)
The live build before this was `/opt/oscar/oscar-4.6.0-mjd948.1` (tag `v4.6.0-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.1 (Empanada) is a hardening release for the OSCAR Installer & Imager, `oscar-ctl`
and the bare-metal autoinstall USB: a 2-step Secure Boot "safe default" GRUB menu (an installer USB left plugged in no
longer wipes the disk; `--unattended` for CI), a protected-drive filter for `OSCAR_*` backup/vault volumes and OSCAR
mounts, fixed 8/16 GB USB capacity floors, Linux physical-flash SHA-256 read-back with MB/s progress and `--eject`,
first-boot wizard fixes (standalone `lanes.csv` import crash, zero-touch default GUI password), local-upgrade carry-over
of `.oscar-init-state` and `host-ipc` update/usb-backup state, `0600`/`0700` elevation job files, Imager GUI layout.
No database DDL changes; no `.env` keys changed except `OSCAR_VERSION`. Nothing in it touches the server's lanes,
storage or viewer behaviour (the modules and viewer changes are docs, help text and version strings).

- **Pins:** parent `nightly/v4.6.1` (merge of `v4.6.1`; no file conflicts, only the modules and viewer pointers).
  `git merge` aborted on the usual "Could not read 83ae5d59… (repository corrupt)"; the merge commit was built with
  `git merge-tree --write-tree`, the five pointers set with `git update-index --cacheinfo` in a scratch index, and
  `git commit-tree -p main -p v4.6.1^{commit}`. osh-core `512604d8` unchanged (already contains ORNL's `ca2d8673`),
  modules `3a0f8463` (merge of ORNL `b5ada914`, clean), viewer `d2a6027c` (merge of ORNL `a6d1fdf5`, clean), osh-addons
  `de99d353` and video-guides `4db228a0` = ORNL's pins (unchanged). No silent loss: every file whose fork-vs-ORNL diff
  vanished (89 parent, 14 modules, 16 viewer) is one we never changed since the merge base, i.e. ORNL's 4.6.1 update.
- **Release:** `oscar-4.6.1-mjd948.1.zip`, SHA-256 `7addaa031e12b504…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.1, so ORNL's `bin/oscar-ctl-*` were staged into `build/oscar-ctl/bin`
  from ORNL's `oscar-4.6.1.zip` after its Ed25519 signature verified against `dist/release/release-signing-pubkey.pem`
  (SHA-256 matched). `oscar-ctl-linux-amd64` SHA-256 `3587996c31ab8fec…` (`oscar-ctl 4.6.1 (linux/amd64, go1.26.11)`).
- **Checks:** viewer lint (= `tsc --noEmit`), 656/656 component tests, build (bundle budget passes); phone contract
  check OK (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS with the same 10
  known failures as 4.6.0 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.6.0`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches and build cache removed before the rehearsal (57.8 %).
  The rehearsal went **over 65 %: 66.0 % peak, ≥65 % for ~70 s**, because the build cache was pruned after the dind
  pre-build so `oscar.sh upgrade` rebuilt the images. Keep the dind build cache between pre-build and upgrade next time.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.0-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.1; disk peak 66.0 % | 6 s + 0 s (88 MB) + 129 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.1) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.0-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 0 s + 59 s |

**Live:** `/opt/oscar/oscar-4.6.1-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied (live has no `host-ipc/update-control/channel.json` or `usb-backup-control/last-verify.json` to carry),
`merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside
live (disk peak 62.8 %, build cache kept). `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.6.1-mjd948.1`.
Site RS-350/D5 ports (10110/10111) refused beforehand. Outage 08:32:33–08:34:02 UTC (89 s): `oscar.sh stop` 6 s,
snapshot `/opt/oscar/snapshots/pre-v4.6.1-mjd948.1` 13 s (1.4 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s.
The upgrade re-pointed all five units itself; disk peak 64.4 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 "mutable and immutable"; occupancy-status updates on all 4 portal lanes at 08:33:19 (no vehicle had
passed by 08:36); `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.1 since 08:34 is lost):
```bash
cd /opt/oscar/oscar-4.6.1-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.1-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.0-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.0-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.3 (ORNL merge, nightly job): live deployment (2026-12-25)
The live build before this was `/opt/oscar/oscar-4.6.1-mjd948.1` (tag `v4.6.1-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.3 (Empanada) is a supply-chain / CI / parser hardening release: release signing
isolated in a cache-free `sign-and-publish` job, every GitHub Action pinned to a commit SHA, Dependabot grouped monthly
with a 7-day cooldown, tunnel image pinned to multi-arch OCI digests (Federation Hub v4.1.1), `npm ci --ignore-scripts`;
osh-core `NativeClassLoader` ZipSlip fix and XML DTD/XXE hardening (`TestXmlSecurityHardening`); modules: 9 polynomial
ReDoS fixes (`PolynomialRedosRegressionTest`), path confinement and static 500 responses in the bucket, daily-file and
update-bridge handlers; 11-language manuals and viewer help/What's New synced. No database DDL changes; no `.env` keys
changed except `OSCAR_VERSION`. (ORNL published no separate 4.6.2 tag for us; 4.6.3 includes it.)

- **Pins:** parent `nightly/v4.6.3` (merge of `v4.6.3`; no file conflicts, only the osh-core, modules and viewer
  pointers). Built with `git merge-tree --write-tree`, the five pointers set with `git update-index --cacheinfo` in a
  scratch index, and `git commit-tree -p main -p v4.6.3^{commit}` (the usual workaround). osh-core `e7daf4f4` (merge of
  ORNL `cb1cfd9a`, clean), modules `5ed9ecd7` (merge of ORNL `5b6998ac`, clean), viewer `30890c39` (merge of ORNL
  `0a644efa`, clean), osh-addons `8f1980c2` and video-guides `51ffa8d` = ORNL's pins. No silent loss: the submodules
  equal ORNL's 4.6.3 trees exactly (as before, no fork-only content there), and the parent's fork-vs-ORNL diff is the
  same 38 tool/doc files as against 4.6.1.
- **Release:** `oscar-4.6.3-mjd948.1.zip`, SHA-256 `5c642df25bcb85d7…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.3, so ORNL's `bin/oscar-ctl-*` were staged into `build/oscar-ctl/bin`
  from ORNL's `oscar-4.6.3.zip` after its Ed25519 signature verified against `dist/release/release-signing-pubkey.pem`
  (SHA-256 matched). `oscar-ctl-linux-amd64` SHA-256 `fa003bb04bb07862…` (`oscar-ctl 4.6.3 (linux/amd64, go1.26.11)`).
- **Checks:** viewer `npm ci`, lint (= `tsc --noEmit`), 659/659 component tests, build (bundle budget passes); phone
  contract check OK (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS plus ORNL's
  new `TestXmlSecurityHardening` (7/7) and `PolynomialRedosRegressionTest` (4/4), with the same 10 known failures as 4.6.1
  (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`, 7 root-only PostGIS,
  knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone; the code under test is byte-identical to
  ORNL's 4.6.3 pins). PostGIS tiered 108/108 (on `oscar-postgis:4.6.1`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches and build cache removed before the rehearsal (about 60 %).
  Two single 5 s samples touched the limit: 65.0 % during the dind baseline build and 65.2 % during the dind pre-build.
  Then the host build cache (2.0 GB, `-af`), the Gradle cache and the 4.5.24 zip were removed (63.3 %), and the dind
  build cache was kept between pre-build and upgrade: the rehearsal upgrade peaked at 63.4 %.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.1-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.3; disk peak 63.4 % | 6 s + 0 s (92 MB) + 63 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.3) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.1-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.3-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied (live has no `host-ipc/update-control/channel.json` or `usb-backup-control/last-verify.json` to carry),
`merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside
live (disk peak 61.6 %). `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.6.3-mjd948.1`.
Site RS-350/D5 ports (10110/10111) refused beforehand. Outage 08:25:45–08:27:12 UTC (87 s): `oscar.sh stop` 6 s,
snapshot `/opt/oscar/snapshots/pre-v4.6.3-mjd948.1` 12 s (1.5 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s.
The upgrade re-pointed all five units itself; disk peak 63.8 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 NPE, 0 "mutable and immutable"; occupancy-status updates on all 4 portal lanes from 08:26:30 and a new
occupancy at 08:28:07; `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.3 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.6.3-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.3-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.1-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.1-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.4 (ORNL merge, nightly job): live deployment (2026-12-29)
The live build before this was `/opt/oscar/oscar-4.6.3-mjd948.1` (tag `v4.6.3-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.4 (Empanada) is an OSCAR Academy / Training Sandbox release: all four trainee
roles, idle-TTL fix for passive viewer polling, pre-expiry warning and drain countdown, failure tombstones, graceful vs
forced drain, classroom login rate-limit fix, bundled `oscar-academy-proxy` image; a RAM/CPU/disk capacity gauge with
an auto-polling FIFO waiting room and a read-only pool endpoint for Federation Hub v4.1.2; sandbox-only cold-start and
memory tuning (`compose.yaml` unchanged); interactive UPS / predictive-health / blind mystery-triage drills, a lazily
loaded training pack and SHA-256 completion certificates; 11-language Typst PDF manuals (ORNL/oscar#346, #347).
No database DDL changes; no `.env` keys changed except `OSCAR_VERSION`. osh-core is unchanged (same pin as 4.6.3).

- **Pins:** parent `nightly/v4.6.4` (merge of `v4.6.4`; no file conflicts, only the modules and viewer pointers).
  This time a plain `git merge --no-ff --no-commit v4.6.4` worked (no "repository corrupt" abort). osh-core `e7daf4f4`
  unchanged (already contains ORNL's `cb1cfd9a`), modules `b7bdb19c` (merge of ORNL `e71f2f14`, clean), viewer
  `8bf8c37a` (merge of ORNL `1fb07701`, clean), osh-addons `8f1980c2` and video-guides `51ffa8d` = ORNL's pins.
  No silent loss: the submodules equal ORNL's 4.6.4 trees exactly (as before, no fork-only content there), and the
  parent's fork-vs-ORNL diff is the same 38 tool/doc files (+5733/−7) as against 4.6.3.
- **Release:** `oscar-4.6.4-mjd948.1.zip`, SHA-256 `6bc21c962bbf2080…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.4, so ORNL's `bin/oscar-ctl-*` were staged into `build/oscar-ctl/bin`
  from ORNL's `oscar-4.6.4.zip` after its Ed25519 signature verified against `dist/release/release-signing-pubkey.pem`
  (SHA-256 matched). `oscar-ctl-linux-amd64` SHA-256 `1cbbcfb16a7592f3…` (`oscar-ctl 4.6.4 (linux/amd64, go1.26.11)`).
- **Checks:** viewer `npm ci`, lint (= `tsc --noEmit`), 660/660 component tests, build (bundle budget passes); phone
  contract check OK (7 tests); release metadata + 4 node tests; gradle modules (incl. ORNL's updated
  `SandboxAuthConfigSeederTest`, `TrainingSandboxIntegrationTest`, `OnnxOcrEngineTest`)/osh-core/RS-350/phone/PostGIS
  with the same 10 known failures as 4.6.3 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.6.3`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, Gradle cache, host build cache (`-af`, 2.0 GB) and the
  4.6.0 zip removed before the rehearsal (57.6 %). Rehearsal peaks: baseline 63.4 %, pre-build 64.7 %, upgrade 64.0 %
  (dind build cache kept between pre-build and upgrade). All under 65 %, but with little margin.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.3-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.4; disk peak 64.0 % | 5 s + 1 s (84 MB) + 62 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.4) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.3-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.4-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied (live has no `host-ipc/update-control/channel.json` or `usb-backup-control/last-verify.json` to carry),
`merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside
live (disk peak 62.6 %). `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.6.4-mjd948.1`.
Site RS-350/D5 ports (10110/10111) refused beforehand. Outage 08:25:51–08:27:25 UTC (94 s): `oscar.sh stop` 6 s,
snapshot `/opt/oscar/snapshots/pre-v4.6.4-mjd948.1` 16 s (1.6 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 72 s.
The upgrade re-pointed all five units itself; disk peak 64.5 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 NPE, 0 "mutable and immutable"; occupancy-status updates on all 4 portal lanes at 08:26:42 (no new
vehicle had passed by 08:29); `config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.4 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.6.4-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.4-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.3-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.3-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.5 (ORNL merge, nightly job): live deployment (2026-12-30)
The live build before this was `/opt/oscar/oscar-4.6.4-mjd948.1` (tag `v4.6.4-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.5 (Empanada) is a Training Coach / OSCAR Academy UX release with P0 fixes
(certificate counts and Blob-URL localized print, Mystery Alarm Code 4/5 mapping, sample CSV round-trip, `uniqueID`
immutable on module update, float noise in `RapiscanRPMConfig`/`EMLConfig`, sandbox USB/update drills,
`MobileDetectorSystem` ordering on `/health`) plus operational UI polish (shared `UpsStatusContext`, chart legend
order, maintenance lanes excluded from `/health` healthy counts, Cargo UFF lookup on `/event-log`, `More (N)` overflow
tabs, `<video preload poster>`) and 11-language manuals/help (ORNL/oscar#349, osh-oakridge-modules#222,
oscar-viewer#214). No database DDL changes; no `.env` keys changed except `OSCAR_VERSION`. osh-core unchanged.

- **Pins:** parent `nightly/v4.6.5` (merge of `v4.6.5`; no file conflicts, only the modules and viewer pointers).
  `git merge` aborted again on "Could not read 83ae5d59… (repository corrupt)" (and `merge-tree` too, once the
  submodule work branches existed); the merge commit `679ffbd6` was built from the dry-run `merge-tree` tree with the
  five pointers set in a scratch index and `git commit-tree -p main -p v4.6.5^{commit}`. Every ORNL-changed file equals
  `v4.6.5`; nothing else differs from `main`. osh-core `e7daf4f4` unchanged (contains ORNL's `cb1cfd9a`), modules
  `a42e6741` (merge of ORNL `1bf99e9f`, clean), viewer `9b415082` (merge of ORNL `b0ab607e`, clean), osh-addons
  `8f1980c2` and video-guides `51ffa8d` = ORNL's pins. No silent loss: the submodules equal ORNL's 4.6.5 trees exactly
  (no fork-only content there), and the parent's fork-vs-ORNL diff is the same 38 tool/doc files (+5798/−7).
- **Release:** `oscar-4.6.5-mjd948.1.zip`, SHA-256 `7e7391eec8f5a694…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.5, so ORNL's `bin/oscar-ctl-*` were staged into `build/oscar-ctl/bin`
  from ORNL's `oscar-4.6.5.zip` after its SHA-256 and Ed25519 signature verified against
  `dist/release/release-signing-pubkey.pem`. `oscar-ctl-linux-amd64` SHA-256 `1dc89cf6331c95ce…`
  (`oscar-ctl 4.6.5 (linux/amd64, go1.26.11)`).
- **Checks:** viewer `npm ci`, lint (= `tsc --noEmit`), 668/668 component tests, build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS with the same 10 known
  failures as 4.6.4 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.6.4`).
- **Disk:** viewer `.next`/`node_modules`, Cypress/npm caches, Gradle cache, host build cache (`-af`, 2.0 GB) and the
  4.6.1 zip removed before the rehearsal (58 %). Rehearsal peaks: baseline 63.7 %, pre-build **64.9 %**, upgrade
  64.2 % (dind build cache kept between pre-build and upgrade). Under 65 %, but the margin is now 0.1 point.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.4-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.5; disk peak 64.2 % | 5 s + 1 s (88 MB) + 63 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.5) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.4-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.5-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied (live has no `host-ipc/update-control/channel.json` or `usb-backup-control/last-verify.json` to carry),
`merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups disabled,
`OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images pre-built beside
live (disk peak 63.0 %). `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.6.5-mjd948.1`.
Site RS-350/D5 ports (10110/10111) refused beforehand. Outage 08:26:07–08:27:38 UTC (90 s): `oscar.sh stop` 6 s,
snapshot `/opt/oscar/snapshots/pre-v4.6.5-mjd948.1` 15 s (1.6 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 69 s.
The upgrade re-pointed all five units itself; disk peak 64.8 %.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 NPE, 0 "mutable and immutable"; occupancy-status updates on all 4 portal lanes at 08:26:55;
`config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.5 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.6.5-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.5-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.4-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.4-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.7 (ORNL merge, nightly job): live deployment (2026-12-31)
The live build before this was `/opt/oscar/oscar-4.6.5-mjd948.1` (tag `v4.6.5-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). This merge brings ORNL 4.6.6 and 4.6.7 (Empanada; no nightly ran for 4.6.6).
4.6.6 is an operational UX / report quality / dark mode / a11y / i18n release with 5 P0 fixes: adjudication header
sync and lossless `double` `maxGamma`/`maxNeutron` across adjudication write-back (int accessors and SWE schemas
unchanged), Rapiscan `neutronBackground` from the 1 s `NB` count rate (cps) instead of `GX` midnight counts, unclipped
adjudication notes, `BACK TO FILTERED EVENTS` refresh/sort persistence, working `WEBRELAY` dialog; plus dashboard
sort control, report generator fixes and admin/health/dark-mode polish (osh-oakridge-modules#223, oscar-viewer#215).
4.6.7 is field-install and Day-2 CLI hardening: 80×24 `tty1` console, root-free non-TTY `oscar.sh`/`verify-bundle.sh
--help`, `oscar-ctl` `flag.ErrHelp` and strict `SHA256SUMS`, `os-patch` root errors, Imager RTL polish, doc and
release-version tooling parity (osh-oakridge-modules#224, oscar-viewer#216). No database DDL changes; no `.env` keys
changed except `OSCAR_VERSION`. osh-core unchanged.

- **Pins:** parent `nightly/v4.6.7` `0124321e` (merge of `v4.6.7`; no file conflicts, only the modules and viewer
  pointers; a plain `git merge --no-ff --no-commit` worked this time). osh-core `e7daf4f4` unchanged (contains ORNL's
  `cb1cfd9a`), modules `8c1da86a` (merge of ORNL `46e77263`, clean), viewer `d750e581` (merge of ORNL `eaf28679`,
  clean), osh-addons `8f1980c2` and video-guides `51ffa8d` = ORNL's pins. ORNL's modules commit `dc9649dd`
  accidentally tracks a test artifact, `services/sensorhub-service-oscar/.moduledata/oscar-settings-audit.jsonl`; our
  untracked copy (from earlier test runs) blocked the merge and was moved to the run dir. No silent loss: the
  submodules equal ORNL's trees exactly, and the parent's fork-vs-ORNL diff is the same 38 tool/doc files.
- **Release:** `oscar-4.6.7-mjd948.1.zip`, SHA-256 `6e0f50f89ffaaa5b…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.7, so ORNL's `bin/oscar-ctl-*` were staged from ORNL's
  `oscar-4.6.7.zip` after its SHA-256 and Ed25519 signature verified. `oscar-ctl-linux-amd64` SHA-256
  `618cb59ef962d89f…` (`oscar-ctl 4.6.7 (linux/amd64, go1.26.11)`).
- **Checks:** viewer `npm ci`, lint, `tsc --noEmit`, 688/688 component tests, build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS with the same 10 known
  failures as 4.6.5 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.6.5`).
- **Disk:** the usual cleanups plus the downloaded ORNL zip and Electron caches (57.9 %). Rehearsal peaks: baseline
  63.7 %, pre-build **65.0 % for one 5 s sample**, upgrade 64.3 %. Live pre-build 62.5 %, live upgrade 64.9 %.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.5-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.7; disk peak 64.3 % | 6 s + 1 s (88 MB) + 62 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.7) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.5-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.7-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied (no `host-ipc` state to carry), `merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no
missing keys; `-Xmx4g`, backups disabled, `OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New
version, so no re-tagging. Images pre-built beside live. `config.json` saved to
`/opt/oscar/snapshots/config.json.pre-v4.6.7-mjd948.1`. Site RS-350/D5 ports (10110/10111) refused beforehand.
Outage 08:26:00–08:27:33 UTC (93 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.6.7-mjd948.1` 17 s
(1.7 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 70 s. The upgrade re-pointed all five units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 NPE, 0 "mutable and immutable"; occupancy-status updates on the portal lanes at 08:26:50;
`config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.7 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.6.7-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.7-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.5-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.5-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.8 (ORNL merge, nightly job): live deployment (2027-01-01)
The live build before this was `/opt/oscar/oscar-4.6.7-mjd948.1` (tag `v4.6.7-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.8 (Empanada) is multi-day stability / 24/7 endurance hardening: viewer JS heap
leak fix in `useEventTableBulkActions` (mount-stable `argsRef` callbacks), one persistent `BroadcastChannel` in
`useAdjudicationSync`, no 1 Hz map icon churn, throttled alarm-stream dispatches, bounded OCR/notification caches;
stateless HTTP Basic Auth no longer creates sessions (`TokenAndCredentialAuthenticator`/`OscarIdentityStore`) and
`/sensorhub/session*` answers 200 under Basic Auth; `MALLOC_ARENA_MAX=${OSCAR_MALLOC_ARENA_MAX:-4}` in `compose.yaml`;
archive catalog stats on all 15 core tables (osh-addons#60); `TimeoutStartSec` on oneshot maintenance units; Windows
WSL 2 `vmbus` order:7 maintenance and bounded probes (ORNL/oscar#352). No database DDL changes; no `.env` keys changed
except `OSCAR_VERSION`. osh-core unchanged.

- **Pins:** parent `nightly/v4.6.8` `527a6d9f` (merge of `v4.6.8`; no file conflicts, only the modules and viewer
  pointers; `git merge` again aborted on the unreadable ORNL commit `83ae5d59`, so the commit was built from the step-1
  `merge-tree` tree with `commit-tree`). osh-core `e7daf4f4` unchanged (contains ORNL's `cb1cfd9a`), modules
  `20fc29fd` (merge of ORNL `42e9dbe3`, clean), viewer `4880218d` (merge of ORNL `85be9b12`, clean), osh-addons
  `cfa1494e` and video-guides `51ffa8d` = ORNL's pins. No silent loss: the submodules equal ORNL's trees exactly, and
  the parent's fork-vs-ORNL diff is 35 tool/doc files with unchanged line counts.
- **Release:** `oscar-4.6.8-mjd948.1.zip`, SHA-256 `a56f9b84262397e4…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.8, so ORNL's `bin/oscar-ctl-*` were staged from ORNL's
  `oscar-4.6.8.zip` after its SHA-256 and Ed25519 signature verified. `oscar-ctl-linux-amd64` SHA-256
  `11be569d0549a2d3…` (`oscar-ctl 4.6.8 (linux/amd64, go1.26.11)`).
- **Checks:** viewer `npm ci`, lint, `tsc --noEmit`, 691/691 component tests, build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS with the same 10 known
  failures as 4.6.7 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone). PostGIS tiered
  108/108 (on `oscar-postgis:4.6.7`).
- **Disk:** the usual cleanups (viewer `.next`/`node_modules`, Cypress/npm/Electron caches, `~/.gradle/caches`, host
  build cache, ORNL zip, 4.6.4 zip) gave 58.1 %. Rehearsal peaks: baseline 63.9 %, pre-build **65.2 % for two 5 s
  samples**, upgrade 64.5 %. Live pre-build 63.2 %; live snapshot + upgrade **65.1 %** (steady from the snapshot until
  the step-8 cleanup brought it to 59.3 %).

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.7-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.8; disk peak 64.5 % | 6 s + 0 s (102 MB) + 63 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.8) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.7-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 6 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.8-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied, `merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no missing keys; `-Xmx4g`, backups
disabled, `OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New version, so no re-tagging. Images
pre-built beside live. `config.json` saved to `/opt/oscar/snapshots/config.json.pre-v4.6.8-mjd948.1`. Site RS-350/D5
ports (10110/10111) refused beforehand.
Outage 08:29:17–08:30:48 UTC (91 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.6.8-mjd948.1` 18 s
(1.7 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 67 s. The upgrade re-pointed all five units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 NPE, 0 "mutable and immutable"; occupancy-status updates on the portal lanes at 08:30:09;
`config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.8 since 08:30 is lost):
```bash
cd /opt/oscar/oscar-4.6.8-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.8-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.7-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.7-mjd948.1 dir
and run `systemctl daemon-reload`.

## Update to 4.6.9 (ORNL merge, nightly job): live deployment (2027-01-02)
The live build before this was `/opt/oscar/oscar-4.6.8-mjd948.1` (tag `v4.6.8-mjd948.1`); `main` contains it in every
repo (it was exactly `main`). ORNL 4.6.9 (Empanada) is adversarial hardening and 24/7 renderer memory boundness (6 P1 +
16 P2 findings): longer systemd `TimeoutStartSec` budgets for host-admin/UPS/post-patch/USB-backup units and a
signal-safe USB backup quiesce; bounded `wsl.exe`/Docker probes and StrictMode parsing on Windows WSL 2; `oscar-ctl`
WSL carry-forward stamp checks; bounded `DashboardAlarmReadStateStore` (100 keys/lane, 16 days, 256 KB, self-healing
compaction); catalog recovery `ANALYZE` on all 28 tables with `ANALYZE ONLY obs` (osh-addons#61); Basic Auth PBKDF2
single-flight caching; atomic `FileSystemBucketStore.putObject`; viewer `localStorage` fallback writes throttled to 60 s,
`eventLogSlice` out of `redux-persist`, alarm latch / map alarm-state / notification timestamp fixes; manuals and help
packs at 4.6.9. No database DDL changes; no `.env` keys changed except `OSCAR_VERSION`. osh-core unchanged.

- **Pins:** parent `nightly/v4.6.9` `17f193fa` (merge of `v4.6.9`; no file conflicts, only the modules and viewer
  pointers; this time a plain `git merge --no-ff --no-commit v4.6.9` worked, although `git merge-tree` still dies on
  the unreadable viewer commit `83ae5d59`). osh-core `e7daf4f4` unchanged (contains ORNL's `cb1cfd9a`), modules
  `8b966854` (merge of ORNL `294d4680`, clean), viewer `bc0f89a9` (merge of ORNL `c6c42d77`, clean), osh-addons
  `3f3f5939` and video-guides `51ffa8d1` = ORNL's pins. No silent loss: the submodules equal ORNL's trees exactly, and
  the parent's fork-vs-ORNL diff is the same 38 tool/doc files with unchanged line counts.
- **Release:** `oscar-4.6.9-mjd948.1.zip`, SHA-256 `4a458b54c1fe75b2…`. `oscar-ctl/`, `dist/release/` and
  `build.gradle` are byte-identical to ORNL v4.6.9, so ORNL's `bin/oscar-ctl-*` were staged from ORNL's
  `oscar-4.6.9.zip` after its SHA-256 and Ed25519 signature verified. `oscar-ctl-linux-amd64` SHA-256
  `d2bd210502f6af42…` (`oscar-ctl 4.6.9 (linux/amd64, go1.26.11)`).
- **Checks:** viewer `npm ci`, lint, `tsc --noEmit`, 693/693 component tests, build; phone contract check OK
  (7 tests); release metadata + 4 node tests; gradle modules/osh-core/RS-350/phone/PostGIS with the same 10 known
  failures as 4.6.8 (root-only `HostAdminBridgeAndServletTest > rejectsOversizedFilesAndCleansUpSecretsOnWriteFailure`,
  7 root-only PostGIS, knock-ons `backgroundOperation…` and `readSessionPool…`, which pass alone; the code under test
  is byte-identical to ORNL's v4.6.9 pins). PostGIS tiered 109/109 (on `oscar-postgis:4.6.8`).
- **Disk:** someone freed space before this run (45 % at the start), so no extra cleanups were needed. Rehearsal peaks:
  baseline 55.0 %, pre-build 56.2 %, upgrade 55.5 %. Live pre-build 53.7 %, snapshot + upgrade 56.2 %.

**Rehearsal** (dind, live `config.json`, RPMs on host mocks, `MOBILE=""`):

| step | result | time |
|---|---|---|
| baseline 4.6.8-mjd948.1 (live's own zip) | acceptance passes (4 portal lanes with video) | |
| stop, snapshot, `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` | healthy on 4.6.9; disk peak 55.5 % | 5 s + 1 s (89 MB) + 57 s |
| acceptance, `check-event-log-paging`, `check-gateway-routes` | all pass (routes 30/30) | |
| `/admin` (`admin-phone-check.mjs`, `SAVE=1`) | phone lane Edit shows no host/port; save succeeds | |
| `oscar.sh status` (via `oscar-ctl` 4.6.9) | works | |
| server log | 0 ERROR, 0 NPE, 0 "mutable and immutable", 0 restarts; occupancies recorded on all 4 portal lanes | |
| rollback: stop, restore, start 4.6.8-mjd948.1 | healthy, new occupancies, 0 ERROR, 0 "mutable and immutable" | 5 s + 0 s + 54 s |

**Live:** `/opt/oscar/oscar-4.6.9-mjd948.1` from the zip (SHA-256 checked), `.env`/`.oscar-init-state`/`secrets/`/
`tls/` copied (no `host-ipc` state to carry), `merge-env.py` (only `OSCAR_VERSION` changed, no Java flags added, no
missing keys; `-Xmx4g`, backups disabled, `OSCAR_GUI_UPDATE=disabled`, `OSCAR_KEEP_PRIOR_RELEASES=1` kept). New
version, so no re-tagging. Images pre-built beside live. `config.json` saved to
`/opt/oscar/snapshots/config.json.pre-v4.6.9-mjd948.1`. Site RS-350/D5 ports (10110/10111) refused beforehand.
Outage 08:25:46–08:27:16 UTC (90 s): `oscar.sh stop` 6 s, snapshot `/opt/oscar/snapshots/pre-v4.6.9-mjd948.1` 20 s
(1.8 GB), `OSCAR_UPDATE_SKIP_PRUNE=1 oscar.sh upgrade` 64 s. The upgrade re-pointed all five units itself.

Health gate: all three containers healthy, 0 restarts; `/healthz` 200; admin sign-in; acceptance as before (4 portal
lanes online with video); `check-event-log-paging`, `check-gateway-routes` 30/30 and `archive verify` pass;
0 ERROR lines, 0 NPE, 0 "mutable and immutable"; occupancy-status updates on the portal lanes at 08:26:38;
`config.json` identical to the pre-upgrade copy.

**Rollback** (only together with the snapshot; anything recorded on 4.6.9 since 08:27 is lost):
```bash
cd /opt/oscar/oscar-4.6.9-mjd948.1 && bash oscar.sh stop
bash /root/oscar-nightly/tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-v4.6.9-mjd948.1 --archive-dir /opt/oscar/oscar-storage/archive
cd /opt/oscar/oscar-4.6.8-mjd948.1 && bash oscar.sh start
```
Then point the host-admin, host-health, sandbox and usb-backup agent/status units back at the 4.6.8-mjd948.1 dir
and run `systemctl daemon-reload`.
