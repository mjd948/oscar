# Nightly ORNL catch-up

Every night at 3:00 am US Eastern, a systemd timer (`oscar-nightly-upstream.timer`) checks
whether ORNL has published an OSCAR release that `main` doesn't contain yet.
- **Nothing new:** it exits in about a second. No Claude, no email.
- **A new release:** it runs Claude Code headless with [RUNBOOK.md](RUNBOOK.md): merge, test,
  build, rehearse in dind, deploy, then roll back automatically if live isn't healthy. It then
  emails the summary.
- **A merge conflict:** Claude resolves it on a `nightly/<tag>` branch (RUNBOOK step 2b), and the
  result must pass the same tests, rehearsal and health gate. If live runs a build main lacks
  (the phone lanes), Claude merges that branch first. It stops only on conflicts it can't resolve
  with confidence (migrations, storage, auth, the setup script's upgrade logic), and pushes the
  `nightly/<tag>` branches so the work isn't lost.
- **Failed tests, a fresh-start release, or anything unclear:** it stops with live untouched and
  emails.
- **Rollback** after a 3.12+ upgrade means restoring the cold snapshot taken just before it
  (`tools/live-upgrade/state-snapshot.sh`, under `/opt/oscar/snapshots/`). Starting the old
  release dir on upgraded volumes stops all ingest.

The work happens in a dedicated checkout, `/root/oscar-nightly`, so a run never disturbs
`/root/osh-oakridge-buildnode`. After a successful night, pull this checkout and update its
submodules.

## One-time setup
```bash
bash setup-claude-token.sh   # long-lived Claude sign-in for unattended runs
bash setup-email.sh          # Gmail app password → postfix relay, sends a test email
bash install.sh              # installs/updates the script, runbook and timer (re-run after edits)
```

## Day to day
| what | how |
|---|---|
| next run | `systemctl list-timers oscar-nightly-upstream.timer` |
| skip tonight | `touch /run/oscar-maintenance.lock` (cleared by a reboot) |
| turn off | `systemctl disable --now oscar-nightly-upstream.timer` |
| dry run (no deploy, no push) | `oscar-nightly-upstream --no-deploy --force-tag v3.12.2` |
| retry a release that failed | `oscar-nightly-upstream --force-tag vX.Y.Z` |
| logs | `/var/log/oscar-nightly/<run>/` (`wrapper.log`, `claude.jsonl`, `summary.md`) |
| releases already tried | `/var/lib/oscar-nightly/attempted` (a tag is tried once per main tip: push a fix or merge a branch into main and the next night tries it again) |

## Fork-first changes (our own fixes and features)
On 2026-11-28 the `main` branches were re-synced to ORNL 3.12.2. They now equal ORNL
plus our tools and a short list of our own changes. The user tests those on live before
offering them to ORNL. Until 2026-12-02 the branch was called `ornl-3.11-rollin`; it is now `main` in all four forks
(oscar, osh-core, osh-oakridge-modules, oscar-viewer), and the fork's stale copy of ORNL's `main`
is `ornl-main`. Tags and old commit messages keep the old name. "ORNL's `main`" below means
`origin/main`, not ours.

1. **Start from ORNL.** Create the change on its own branch in the submodule it belongs to,
   started from ORNL's latest `main` (`OSCAR` in osh-core): `fix/<topic>` or `feat/<topic>`.
   Push it to `my-fork`. Starting from ORNL keeps a later PR clean.
2. **Test it on live.** Merge the branch into `main` with `--no-ff`, bump the
   submodule pin in the parent, then build, rehearse and deploy it as `v<ver>-mjd948.N`. The
   user tests it there.
3. **Offer it to ORNL** only when the user says so: open the PR from the same branch, rebased
   onto ORNL's newest `main` if needed.
4. **When ORNL ships it,** the nightly merge takes it in by itself. If ORNL changed it, the
   merge conflicts. The nightly takes ORNL's version and re-applies only what is still missing,
   then says in the summary that the fork-first branch can be retired.

| Fork-first branch | Repo | What it does | Upstream |
|---|---|---|---|
| `fix/rs350-summary-card-counts` | oscar-viewer | RS-350 gamma/neutron counts on the mobile summary card (rebased on ORNL 4.0 main 2026-11-29) | in ORNL by 4.5.5 (viewer equals ORNL); branch can be retired |
| `feat/phone-detector` | osh-oakridge-modules, oscar-viewer, oscar | OSCAR-MIKE phones as mobile lanes: push endpoint, phone driver, walker map, node config, phone mock, guide and the app contract fixtures (on ORNL main 2026-11-30). | merged by ORNL (oscar #290, modules #167/#168, viewer #161) and hardened in 4.5.4–4.5.6; main took ORNL's version on 2026-12-15, branches can be retired |

Also carried, test-only: `SharedReceiveDataTest.java` (modules, D5 EOF handling). The viewer carries
nothing of its own (its mobile-lane test case is in ORNL now).

## OSCAR-MIKE contract (keep the server and the phone app in step)

The phone app talks to the node in two ways: its own lane through the phone detector's
`/buckets/mobile` endpoint, and secondary inspection through stock ORNL calls. The contract is
written down in `docs/PHONE_DETECTORS.md` ("The contract with the app"), and its example
messages live in `include/osh-oakridge-modules/sensors/sensorhub-driver-phone/src/test/resources/phone/contract/v1/`.

- **Changing the node side** (`MobileIngestHandler`, `MobileEventLedger`, `PhoneLiveBatch`,
  `PhoneEvent`, `PhonePushSensor`, `BucketHandler`, the `mobile-ingest` role, or any stock call in
  `stock-api.json`): update the fixtures in the same change, copy them into OSCAR-MIKE
  (`core/src/test/resources/oscar-contract/v1/`, with the modules commit in `SOURCE`), and make
  the app follow before deploying.
- **Changing the app side** (`core/remote/*`, `OscarExport`): see OSCAR-MIKE's `CLAUDE.md`; it
  points back here.
- **ORNL changes:** `contract-check.sh` runs every night after the merge (RUNBOOK step 3).
- Fork notes go in this README, never in ORNL's `CLAUDE.md` or `AGENTS.md`, so they stay out of
  upstream PRs.
