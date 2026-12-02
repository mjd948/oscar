# OSCAR nightly upstream runbook

Goal: bring ORNL release `RELEASE_TAG` into our `main` branches. Test it, build it,
rehearse it beside live, deploy it, and roll back if live is not healthy. Then report.

`main` here always means **our fork's** `main` (`my-fork/main`; it was called `ornl-3.11-rollin`
until 2026-12-02). ORNL's own `main` is `origin/main`; the fork keeps a stale copy of it as
`ornl-main`, which nothing uses. Our `main` follows ORNL's current line. Since the
2026-11-28 re-sync it equals ORNL plus our tools and a few **fork-first** changes: our own fixes
and features that the user is testing on live before they become ORNL PRs. They live on topic
branches (`fix/*`, `feat/*`, based on ORNL's `origin/main`) merged into our `main`. See the README.

The person who reads your summary is not a developer. Write `summary.md` in plain language:
what changed for them, what was done, and whether they need to do anything.

## Ground rules (never break these)
- **Push only to `my-fork`.** Never push to `origin` (ORNL). Never force-push. Never run
  `git submodule sync`.
- **Do all merge work on a work branch, `nightly/RELEASE_TAG`,** in each repo you change (parent,
  osh-core, modules, viewer), started from `main`. `main` moves only in
  step 8, by fast-forward to the work branch, and only after the tests, the rehearsal and the
  live health gate all passed.
- **You resolve conflicts yourself** (step 2b), then prove the result with the same tests,
  contract check, rehearsal and health gate as a clean merge. Every resolution is explained in the
  summary. Stop with `stopped-conflict` only when a conflict fails the confidence test in step 2b.
  Never "resolve" by dropping a whole side without checking what it carried.
- **Never lose a feature live has.** Whatever build live runs must be contained in what you deploy
  (step 1, "Live build check"). The phone lanes (`feat/phone-detector-4.0`) are the example: 4.0.1
  stopped because live ran them and main did not have them.
- **Leave these alone:** Docker data volumes (`oscar_oscar_state`, `oscar_postgres_data`), the
  admin password, `.env` secrets, and `/srv/oscar-3.5-archive`. Never delete a release dir that
  live or the rollback target uses.
- Never adjudicate alarms or change lanes or users on live. Live checks are read-only.
- **Never start an older release dir on volumes a newer release has run on.** From 3.12 on, an
  upgrade rewrites storage routing in PostgreSQL. An older release on those volumes fails every
  write batch (log: `cannot change between mutable and immutable`), and ingest stops on all
  lanes. Roll back by restoring the cold snapshot taken just before the upgrade
  (`tools/live-upgrade/state-snapshot.sh`, steps 5 and 6).
- Never point a rehearsal or scratch node at the site's real detector ports (10.235.20.94); live
  is connected to them. Rehearsals use the local mocks.
- **The host has 8 GB of RAM, shared with live.** Use gradle `-Xmx2g --max-workers=2`, a dind
  container with `--memory 3500m`, and one heavy job at a time.
- **On anything this runbook does not cover, or a step you can't make pass: stop safely and
  report.** Don't improvise on live. A stop means:
  - live still runs the version it ran before (or was rolled back to it),
  - `main` is not pushed. If you made merge or conflict commits, push the
    `nightly/RELEASE_TAG` branches to `my-fork` (no force) so a person can pick up from them, and
    name them in the summary,
  - any rehearsal container is cleaned up.
- Always finish by writing `RUN_DIR/result.json` and `RUN_DIR/summary.md`, even on failure:
  `{"status": "...", "release": "RELEASE_TAG", "live_version": "...", "notes": "..."}`. Valid
  statuses:
  - `deployed`
  - `ready-no-deploy` (when NO_DEPLOY=1 and everything passed)
  - `rolled-back`
  - `stopped-conflict` (a conflict you could not resolve with confidence; see step 2b)
  - `stopped-fresh-start` (the release refuses an in-place upgrade from live's version; see step 1)
  - `tests-failed`
  - `error`
- Background reading if you need it:
  - `LIVE_UPGRADE_PLAN.md`: every past live update, with its exact commands and checks. Copy
    the most recent "live deployment" section.
  - memory in `/root/.claude/projects/-root-osh-oakridge-buildnode/memory/`: `oscar-live-node-3-11.md`,
    `osh-fork-topology.md` and `oscar-311-scratch-stack.md`.

## Layout
- **Parent repo:** `CHECKOUT` (the wrapper has already reset it to `my-fork/main`).
- **Submodules:**
  - `include/osh-core`, `include/osh-oakridge-modules` and `web/oscar-viewer`: on branch
    `main`, with remotes `origin` = ORNL and `my-fork` = our fork.
  - `include/osh-addons` and `docs/video-guides`: just follow ORNL's pin.
- **Live:** Compose project `oscar`, the newest release dir under `/opt/oscar/`, with containers
  `oscar-oscar-1`, `oscar-postgres-1` and `oscar-gateway-1`. Find the live dir with `docker inspect
  oscar-oscar-1 --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}'`.
- **Admin password file:** `/root/oscar-3.11-admin-password.txt`. Live URL: `https://localhost`.
  Never use `127.0.0.1`.
- **Checks:**
  - in `tools/scratch-verification/`: `check-event-log-paging.mjs`, `check-gateway-routes.sh`,
    `mockctl.sh` (simulators), `harness.mjs`
  - in `tools/live-upgrade/`: `acceptance.mjs`
  - They need Playwright. Reuse an existing install: look for `node_modules/playwright` under
    `/root/osh-oakridge-buildnode/tools` or the session scratchpads. Otherwise install it in
    `RUN_DIR/pw`.

## Steps

### 1. Fetch and dry-run the merge
- **Clean-start check first.** Read the release notes and
  `git show RELEASE_TAG:dist/release/oscar-setup.sh | grep -n "In-place upgrades to OSCAR"`. If the
  release refuses an in-place upgrade from live's version (as 4.0.0 refused every 3.x: "Pre-4.0
  pilot installations must perform a fresh OSCAR 4.0.0 install"), status `stopped-fresh-start`:
  merge nothing, touch nothing. Summarize what the release changes and that a person must plan the
  fresh install (the 3.12 -> 4.0 one is recorded in `LIVE_UPGRADE_PLAN.md`). Then stop.
- In the parent and in osh-core, modules and the viewer: `git fetch origin` and
  `git fetch my-fork`. The wrapper already fetched `RELEASE_TAG`. Don't run
  `git fetch origin --tags` in the parent: our fork's `v3.11.0` differs from ORNL's, so it's
  rejected. Fetch a specific tag with `git fetch origin refs/tags/X:refs/tags/X`.
- Find ORNL's submodule pins at `RELEASE_TAG`: `git ls-tree RELEASE_TAG include/ web/ docs/`.
  Per submodule, the ORNL side is that pinned commit.
- For each of osh-core, modules, viewer and the parent, run
  `git merge-tree --write-tree --name-only main <ornl side>`.
  - If every one is already an ancestor (nothing to merge) and NO_DEPLOY=0: status `error`,
    with a note saying "already merged", then stop.
  - If NO_DEPLOY=1 (a dry run), skip to step 3 on the current main branches.
- **Live build check.** Find the commit live was built from: the parent tag named like the live
  dir (`v4.0.0-mjd948.2` for `/opt/oscar/oscar-4.0.0-mjd948.2`), else its `LIVE_UPGRADE_PLAN.md`
  entry, else the branch the summary of the last `deployed` run names. In each repo, check
  `git merge-base --is-ancestor <live commit> my-fork/main`. When main lacks it:
  - find the `my-fork` branch that holds it (`git branch -r --contains <commit>`); for the phone
    lanes that is `feat/phone-detector-4.0` in the parent, modules and the viewer;
  - merge that branch into the work branch first (`git merge --no-ff`), before ORNL's release,
    and treat its conflicts the same way as ORNL's (step 2b);
  - if you can't tell which commit or branch live runs, that is not covered: stop with `error`
    and say what you found. Never deploy something that may drop what live has.
- **List the conflicts** for the summary. For each one:
  - the repo and file,
  - our commits that touched it (`git log --oneline <merge-base>..main -- <file>`),
  - ORNL's commits that touched it, and whether ORNL's release notes mention the same change,
  - the fork-first branch it belongs to (`git branch -r --contains <our commit>` on `my-fork`).

### 2. Merge
- In each repo, `git checkout -B nightly/RELEASE_TAG main`, then merge the live build's
  branch if step 1 found one.
- In osh-core, modules and the viewer:
  `git merge --no-ff <ornl side> -m "Merge ORNL <ver> (<repo> <short sha>) into main"`.
- osh-addons and video-guides: check out ORNL's pinned commit.
- Parent: run `git merge --no-ff RELEASE_TAG`. Then `git add` the five submodule paths at their new
  commits, and commit with a message that summarizes the ORNL release notes
  (`gh release view RELEASE_TAG -R ORNL/oscar`).
- **Watch for silent losses.** A clean merge can still drop our work: on 3.11.15, `RS350Sensor`
  lost our `LocationOutput`. For each repo, compare
  `git diff <ornl side> main --stat` before and after the merge. Every file where our
  diff from ORNL shrank sharply needs a look. A loss you can't explain means `tests-failed`.

### 2b. Resolve conflicts
Work one file at a time. Read both sides' commits (step 1 listed them) before touching the file.
- **List files** (`.gitignore`, `.dockerignore`, `.gitattributes`, `CODEOWNERS`) where both sides
  only added lines: keep ORNL's lines, then ours, drop exact duplicates.
- **Parent submodule pointers:** step 2 sets them; never resolve them by picking a side blindly.
- **ORNL took our change in its own form** (their release notes or commit mention the same fix,
  or the code does the same thing): take ORNL's version, then check that the behaviour our branch
  added is still there; re-apply only what is missing, as a separate commit on the work branch
  ("Re-apply <what> on top of ORNL <ver>"). Say in the summary that the fork-first branch can be
  retired.
- **Both sides changed the same code for different reasons:** keep ORNL's change and re-apply
  ours on top of it, so the file reads as if we had written our change after theirs. Our phone
  lanes, the mobile-ingest role, `contract-check.sh`'s stock fields, and the fixtures under
  `sensors/sensorhub-driver-phone/src/test/resources/phone/contract/` must survive unchanged
  unless ORNL itself changed a stock field (then the contract check will tell you; stop with
  `error` and explain: the phone app has to change too).
- **Confidence test.** Resolve a conflict only if you can say in two sentences what each side
  wanted and why the result keeps both, and a test (existing or one you add on the work branch)
  covers the code. Otherwise `git merge --abort` everywhere, push the work branches if they hold
  anything useful, and stop with `stopped-conflict`. Database migrations, storage routing,
  security/auth code and `oscar-setup.sh`'s upgrade logic never pass this test: always stop on
  those.
- Commit each repo's merge with a message listing the files you resolved and how.
- In the summary, add a "Conflicts I resolved" section: per file, what clashed, what you kept, and
  the commit to look at.

### 3. Test (stop on any failure that isn't allowlisted: status `tests-failed`; main is not pushed)
- **Viewer** (`web/oscar-viewer`):
  - `npm ci`, `npm run lint`, `npx tsc --noEmit` if a script for it exists
  - `npx cypress run --component --browser electron` (NOT the npm script; chrome isn't installed)
  - `npm run build`
  - Record the pass counts.
- **Phone contract:** `bash tools/nightly-upstream/contract-check.sh`. It checks that ORNL's
  adjudication record, adjudication codes, definitions and adjudication upload parameters are
  still what the OSCAR-MIKE app sends, then runs the phone mock against the shared fixtures. A
  failure is `tests-failed`: name each difference in the summary in plain words ("ORNL renamed
  the adjudication field vehicleId; phone inspections would be refused until the app follows").
  It says "skipped" until the phone detector is merged into main; that is not a failure.
- **Release metadata:** `node tools/validate-release-metadata.js`, plus
  `node --test tools/update-version.test.js tools/collect-release-contributors.test.js`.
- **Gradle:** add `-Dorg.gradle.jvmargs=-Xmx2g --max-workers=2 --no-parallel` to every
  invocation.
  - Modules: the lane, RS-350, D5, session and i18n tests.
  - osh-core: the registry and HTTP tests.
  - The PostGIS tests listed in `build-all.sh`.
  - The PostGIS tiered suite needs a DB on localhost:5432 (gis/postgres/postgres). Run
    `oscar-postgis:<ver>` with `OSCAR_STORAGE_PROFILE_VERSION` and `OSCAR_DB_PASSWORD_FILE`,
    plus `OSCAR_IT_ARCHIVE_DIR`. If it can't be started, note that and continue; the rehearsal
    covers the store.
- **Allowlist** (known ORNL failures, not ours):
  - `TestDisposableTieredPostgresIntegration > deepOffsetPaginationSkipsArchivedClusters…`
    (expected 16 decodes, got 0).
  - **Root-only failures.** This job runs as root, and root ignores the read-only directories
    these tests use to simulate a cleanup failure. They were proven identical on a clean ORNL
    v3.11.15 checkout on 2026-11-25; don't re-prove them:
    - `TestDuckDbResourcePolicy`: `closeSurfacesOperationDirectoryCleanupFailure`,
      `concurrentFirstOpensCannotReapNewLiveOperationDirectories`,
      `concurrentOperationsReceiveDifferentConfinedDirectories`,
      `smallestRegisteredLimitConstrainsDifferentlyConfiguredStores`,
      `staleCleanupFailurePreventsSessionAdmissionUntilCleanupCanSucceed`
    - `TestParquetArchiveReader`: `cursorCloseReportsSpillCleanupFailure`,
      `decodingFailureKeepsCleanupFailureSuppressed`
  - **Knock-on of the root-only failures (v3.12.2, proven 2026-11-28):**
    `TestDuckDbResourcePolicy > backgroundOperationDoesNotConsumeLastPermitWhileArchiveExportIsActive`
    fails with "DuckDB session capacity is busy", because the root-only tests above leave DuckDB
    permits held in the same JVM. It passes when run on its own (`--tests <that one>`). If it ever
    fails alone, it is a real failure.

    Mention them in one line, not as a finding. A new upstream-only failure can be allowlisted only if it fails
  identically on a clean ORNL checkout of `RELEASE_TAG`. Prove it, and note it in the summary.

### 4. Build
- Run `./gradlew build -x test -x osgi` with the memory flags above. The viewer is already built.
- **Release name:** `v<ver>-mjd948.N`. `<ver>` comes from `.env.example` / the release metadata.
  N is 1 plus the highest existing `v<ver>-mjd948.*` tag.
- Copy `build/distributions/oscar-<ver>.zip` to `build/distributions/oscar-<ver>-mjd948.N.zip`,
  and write its `.sha256` next to it.

### 5. Rehearse in dind (mandatory; it caught the 3.11.15 regression)
Check `df` first: you need about 10 GB free and must stay under 65%. ORNL starts pruning alarm media at 75%. Follow the "Rehearsing beside
live" recipe in memory `oscar-live-node-3-11.md`:
1. Start a privileged `docker:27-dind` container with `--memory 3500m`. Bind-mount the rehearsal
   dir `/opt/oscar-nightly-rehearsal` at the same path, and the repo's `tools/live-upgrade` dir
   read-only. Add `tar` (GNU tar, for `--numeric-owner`) to the recipe's `apk add` list.
2. Copy the live `config.json` read-only. Rewrite the RPM `remoteHost` entries (ports
   10100–10103/10110/10111) and the `lastSyncedEndpoint` markers to `172.17.0.1`.
3. Start the mocks on the host with `mockctl.sh`.
4. Build the baseline from the live release's zip (`build/distributions/` in
   `/root/osh-oakridge-buildnode`, or rebuild it from the live tag). Check that `acceptance.mjs`
   passes.
   **Every rehearsal check must set `OSCAR_BASE=https://<dind IP>` explicitly**, e.g.
   `https://172.17.0.2`. The harness default and the site hostname both reach live.
5. Upgrade to the new zip **exactly as step 6 does on live**: prepare the new dir, pre-build,
   `oscar.sh stop` in the old dir, `state-snapshot.sh take` (inside dind: `docker exec <dind>
   bash /…/state-snapshot.sh take … --archive-dir <rehearsal OSCAR_ARCHIVE_DIR>`), then
   `oscar.sh upgrade` in the new dir. Then:
   - run `acceptance.mjs` (portal lanes "Marshall,AFM Gate,Selfridge,Memorial Ave"; mobile
     "Patrol 1", including GPS) and `check-event-log-paging.mjs`;
   - look for new ERROR lines in the logs.
   - Known and harmless: one `OccupancyProcessInterface` null-datablock NPE after start.
6. Roll back the way live would:
   1. `oscar.sh stop` in the new dir;
   2. `state-snapshot.sh restore` with the same arguments;
   3. `oscar.sh start` in the old dir.

   Check that it's healthy, that occupancies are recorded again, and that the logs have no
   `cannot change between mutable and immutable`.
7. **Clean up whatever the result:** remove the dind container, its volumes and
   `/opt/oscar-nightly-rehearsal`. They hold live account data and use about 6 GB. Stop the mocks
   you started.

A failure here means `tests-failed`. If NO_DEPLOY=1, stop after the cleanup with status
`ready-no-deploy`.

### 6. Deploy to live
1. Record the current live dir, the images (`docker inspect` on all three containers) and
   `/healthz`.
2. If the new `<ver>` equals the live version, first tag the current `oscar:<ver>` and
   `oscar-postgis:<ver>` images as `:<live release name minus the v>`, e.g. `:3.11.15-mjd948.1`.
   A new version gets new image tags by itself.
3. Unzip to a temp dir, then move it to `/opt/oscar/oscar-<ver>-mjd948.N`.
4. **Prepare the new dir's `.env`:**
   - Copy over `.env`, `secrets/`, `tls/` and `.oscar-init-state` from the live dir (ORNL's 4.x
     upgrade contract; `.oscar-volume-adoption` is retired since 4.0.0).
   - Keep `OSCAR_GUI_UPDATE=disabled`, the heap `-Xmx4g` and backups as they were.
   - Run `python3 -I tools/live-upgrade/merge-env.py <new dir>/.env <new dir>/.env.example`
     **before any build**. It:
     - sets `OSCAR_VERSION=<ver>`; with the copied old version, a build would overwrite live's
       image tags;
     - adds every flag of ORNL's new `OSCAR_JAVA_OPTS` that ours lacks, keeping our
       `-Xms`/`-Xmx`; `OSCAR_JAVA_OPTS` is a carried key, so ORNL's flag changes never arrive by
       themselves;
     - lists `.env.example` keys missing from `.env`. Carry those over with ORNL's defaults.
5. **Pre-build the images while live still serves:** in the new dir, run
   `docker compose --project-name oscar --env-file .env --file compose.yaml build oscar postgres`.
   It only builds `oscar:<ver>` / `oscar-postgis:<ver>`, so the upgrade's own build is cached.
6. **Save `config.json` separately:** copy it out of the volume, read-only, with
   `docker run --rm --network none -v oscar_oscar_state:/v:ro --entrypoint cat oscar:<live ver> /v/config.json`
   into `/opt/oscar/snapshots/config.json.pre-<release>` (mode 600). The `.bak` rotation is now
   capped at 25.
7. **Stop, snapshot, upgrade** (this is the downtime; log each start and end time):
   1. `bash oscar.sh stop` in the live dir;
   2. `bash tools/live-upgrade/state-snapshot.sh take /opt/oscar/snapshots/pre-<release> --archive-dir <OSCAR_ARCHIVE_DIR from .env>`;
   3. `bash oscar.sh upgrade` in the new dir.

   If the snapshot fails, run `oscar.sh start` in the live dir again and stop with `error`.
8. Repoint the systemd units that hardcode the release path at the new dir:
   `grep -l /opt/oscar/oscar- /etc/systemd/system/*.service`. Today those are
   `oscar-sandbox-agent` and `oscar-usb-backup-status`. Then `systemctl daemon-reload`.

### 7. Health gate (up to 10 minutes after `upgrade` returns)
All of these must hold:
- `oscar-oscar-1` is healthy and `https://localhost/healthz` returns 200;
- a sign-in with the admin password works;
- `check-event-log-paging.mjs` passes;
- `tools/scratch-verification/check-gateway-routes.sh` passes;
- `bash oscar.sh archive verify` passes;
- the portal lanes are online with video (`acceptance.mjs` against live is read-only; use it);
- there's no crash or restart loop (`docker inspect` RestartCount is unchanged) and no flood of
  new ERROR lines;
- `docker logs oscar-oscar-1` has no `cannot change between mutable and immutable`.

A lane that was already offline before the deploy, because its site simulator was down, isn't a
failure. Compare against `LIVE_BEFORE` and the pre-deploy lane states you recorded.

**If the gate fails, roll back.**
1. Run `bash oscar.sh stop` in the new dir.
2. Run `bash tools/live-upgrade/state-snapshot.sh restore /opt/oscar/snapshots/pre-<release> --archive-dir <OSCAR_ARCHIVE_DIR>`.
   Never skip the restore: the old release on the upgraded volumes stops ingesting.
3. If step 6.2 re-tagged images, put the old tags back.
4. Run `bash oscar.sh start` in the previous live dir, point the systemd units back, and
   re-check health.

Status: `rolled-back`. Don't push the merge. Explain what failed. Keep the new dir for diagnosis,
but delete its images if disk is above 65%. The restore leaves the upgraded data in
`*.pre-restore-<time>` beside each path; leave it for a human.

### 8. Record and push (only after a passed gate)
- Add a section to `LIVE_UPGRADE_PLAN.md` in the style of the previous ones: what merged, the
  checks, the rehearsal table, the live times, and the exact rollback commands. Commit it as
  "Deploy ORNL <ver> to live (v<ver>-mjd948.N)". Tag the parent with `v<ver>-mjd948.N`.
- Fast-forward `main` to `nightly/RELEASE_TAG` in each repo
  (`git checkout main && git merge --ff-only nightly/RELEASE_TAG`). Push it in
  osh-core, modules and the viewer to `my-fork` first, then push the parent branch and tag. Also
  push the `nightly/RELEASE_TAG` branches, so the resolution commits are easy to find. If a push is rejected because it isn't a fast-forward (someone pushed in
  the meantime), don't force it: report it in the summary.
- Update memory `oscar-live-node-3-11.md`:
  - the live dir, release and rollback command,
  - a note that `/root/osh-oakridge-buildnode` needs a `git pull` and
    `git submodule update` to catch up.
- **Clean up:**
  - `docker builder prune -f`
  - keep the newest 3 `/opt/oscar/oscar-*` release dirs (live plus 2 rollbacks) and their image
    tags; remove older release dirs and their `oscar:`/`oscar-postgis:` image tags
  - keep the 2 newest `/opt/oscar/snapshots/pre-*` snapshots (and their `config.json.pre-*`);
    remove older ones. A snapshot is the only way back past its release, so never remove the
    newest.
  - never remove `/opt/oscar/oscar-storage`
  - keep the 3 newest zips in `build/distributions`

### 9. Summary (`summary.md`, plain language, under about 60 lines)
1. One line: the result. For example, "OSCAR was updated to ORNL 3.11.16 and is running normally."
2. What ORNL changed, in user terms, from the release notes. Say whether any of our open upstream
   PRs were merged (`gh pr list -R ORNL/<repo> --author mjd948 --state all` for oscar,
   oscar-viewer, osh-oakridge-modules and osh-core). Also say whether the release now contains
   one of our fork-first changes in ORNL's own form.
3. Tests: counts passed and failed, plus anything allowlisted.
4. The rehearsal result, and the live result with the downtime in seconds.
5. If you resolved conflicts or merged the live build's branch: the "Conflicts I resolved"
   section from step 2b, in plain words.
6. Anything to look at. If something went wrong or needs a decision: what happened, what state
   things are in now, and what the options are.
7. The rollback, in one line: stop, restore the snapshot, start the old dir.
