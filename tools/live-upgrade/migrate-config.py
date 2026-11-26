#!/usr/bin/env python3
"""
Carry an older OSCAR node's lanes and site settings into a fresh config.json written by `oscar init`.
Used for 3.5 -> 3.11 (2026-11-17) and for the 3.12 -> 4.0 clean start (2026-11-29).

    python3 -I migrate-config.py --live 3.5/config.json --fresh 3.11/config.json --out new.json \
        [--video-retention-days 7|ornl] [--ocr-alarms-only|--ocr-all-occupancies] \
        [--rpm-host OLD=NEW ...] [--camera-host OLD=NEW ...] [--carry-users]
    python3 -I migrate-config.py --patch current/config.json --out new.json

Only lanes and the OSCAR service's site settings are taken from the 3.5 file. Everything else in
the fresh 3.11 file (database, journal, bucket, MQTT, security modules) is kept as 3.11 wrote it:
the 3.5 module list is not compatible with 3.11's storage profile.

Per lane (LaneConfig and MobileDetectorConfig):
  * kept: name, uniqueID (so system UIDs are unchanged), module id, autoStart, autoDelete,
    location, operationalViewKeys, extendedOccupancyThresholdMinutes, laneOptionsConfig (RPM
    endpoint, EML settings), detectorConfig (mobile), ocrConfig (known 3.11 fields only);
  * subsystems are left empty: LaneSystem rebuilds its RPM/camera members from laneOptionsConfig;
  * cameras: the 3.5 form remoteHost "h" + streamPath ":9001/cam1" becomes remoteHost "h:9001" +
    streamPath "/cam1". 3.11 joins them with a "/", so the old form never connects;
  * names longer than 12 characters are refused (3.11 will not initialize such a lane).

--carry-users replaces the fresh Users module's accounts with the old node's (PBKDF2 hashes, so every
password, including admin's, stays what it was). Roles stay as the fresh release defines them; an
account whose role the fresh release lacks is refused.

--rpm-host / --camera-host rewrite endpoints (a rehearsal points the RPMs at local simulators
instead of the site simulator the live node is attached to). The script prints a report and exits
non-zero on anything it cannot carry over safely.

Phone detectors (OSCAR-MIKE): the output always gets what phone lanes need, which ORNL's release
config lacks. Each is added only if missing, so a config that has it is unchanged:
  * "mobile" in the bucket service's initialBuckets (the phones' upload bucket);
  * the role "mobile-ingest" (create and get on the mobile bucket only) in the Users realm. It is
    added before --carry-users checks roles, so phone accounts carry over.
The archive lists are left as the release wrote them (4.0 already archives "location").
--patch applies just these to a node that already runs the release (its lanes, users and
everything else are kept), instead of migrating an older file.
"""
import argparse
import copy
import json
import sys

LANE = "com.botts.impl.system.lane"
LANE_CLASSES = {f"{LANE}.config.LaneConfig", f"{LANE}.mobile.config.MobileDetectorConfig"}
OSCAR_SERVICE = "com.botts.impl.service.oscar.OSCARServiceConfig"
CUSTOM_CAMERA = f"{LANE}.config.CustomCameraConfig"
MAX_LANE_NAME = 12

LANE_KEYS = ["objClass", "id", "name", "uniqueID", "autoStart", "autoDelete", "moduleClass",
             "location", "operationalViewKeys", "extendedOccupancyThresholdMinutes",
             "laneOptionsConfig", "detectorConfig", "webRelayConfig"]
# OcrConfig fields in 3.11 (sensorhub-system-lane .../config/OcrConfig.java)
OCR_KEYS = ["objClass", "enabled", "alarmsOnly", "modelDir", "readContainerIds", "readPlates",
            "cameraUids", "framesPerVideo", "containerMinConfidence", "plateMinConfidence",
            "ignoreTopFraction", "ignoreBottomFraction"]
SERVICE_KEYS = ["nodeId", "webIdApiRoot", "statsFrequencyMinutes"]
REALM = "org.sensorhub.impl.security.BasicSecurityRealmConfig"

BUCKET_SERVICE = "com.botts.impl.service.bucket.BucketServiceConfig"
PHONE_BUCKET = "mobile"
PHONE_ROLE = {
    "objClass": f"{REALM}$RoleConfig",
    "id": "mobile-ingest",
    "name": "Mobile Ingest (Phone Upload)",
    "description": "OSCAR-MIKE phones: post live readings and alarm events to the mobile bucket, nothing else",
    "allow": [f"bucketservice[*]/create/{PHONE_BUCKET}", f"bucketservice[*]/get/{PHONE_BUCKET}"],
    "deny": [],
}


class MigrationError(Exception):
    pass


def parse_map(pairs):
    out = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise MigrationError(f"expected OLD=NEW, got {pair!r}")
        old, new = pair.split("=", 1)
        out[old] = new
    return out


def convert_camera(cam, camera_hosts, notes, lane):
    cam = copy.deepcopy(cam)
    host = cam.get("remoteHost") or ""
    path = cam.get("streamPath") or ""
    if cam.get("objClass") == CUSTOM_CAMERA and path.startswith(":"):
        port, _, rest = path[1:].partition("/")
        if not port.isdigit():
            raise MigrationError(f"{lane}: cannot parse camera streamPath {path!r}")
        cam["remoteHost"] = f"{host}:{port}"
        cam["streamPath"] = "/" + rest
        notes.append(f"{lane}: camera {host} {path!r} -> {cam['remoteHost']} {cam['streamPath']!r}")
    bare = cam["remoteHost"].split(":")[0]
    if bare in camera_hosts:
        cam["remoteHost"] = camera_hosts[bare] + cam["remoteHost"][len(bare):]
        notes.append(f"{lane}: camera host {bare} -> {camera_hosts[bare]} (rewrite)")
    return cam


def rewrite_rpm(rpm, rpm_hosts, notes, lane, label):
    if rpm and rpm.get("remoteHost") in rpm_hosts:
        old = rpm["remoteHost"]
        rpm["remoteHost"] = rpm_hosts[old]
        notes.append(f"{lane}: {label} host {old} -> {rpm['remoteHost']} (rewrite)")


def migrate_lane(module, args, rpm_hosts, camera_hosts, notes):
    name = module.get("name") or ""
    if len(name) > MAX_LANE_NAME:
        raise MigrationError(f"lane {name!r} is longer than {MAX_LANE_NAME} characters; rename it first")
    lane = {k: copy.deepcopy(module[k]) for k in LANE_KEYS if k in module}
    lane["subsystems"] = []

    options = lane.get("laneOptionsConfig") or {}
    rewrite_rpm(options.get("rpmConfig"), rpm_hosts, notes, name, "RPM")
    rewrite_rpm(lane.get("detectorConfig"), rpm_hosts, notes, name, "detector")
    if options.get("ffmpegConfig"):
        options["ffmpegConfig"] = [convert_camera(c, camera_hosts, notes, name) for c in options["ffmpegConfig"]]

    ocr = module.get("ocrConfig")
    if ocr:
        dropped = sorted(k for k in ocr if k not in OCR_KEYS)
        lane["ocrConfig"] = {k: copy.deepcopy(ocr[k]) for k in OCR_KEYS if k in ocr}
        if args.ocr_alarms_only is not None:
            lane["ocrConfig"]["alarmsOnly"] = args.ocr_alarms_only
        if dropped:
            notes.append(f"{name}: OCR fields not in 3.11 dropped: {', '.join(dropped)}")
    return lane


def carry_users(live, out, notes):
    old = next((m for m in live if m.get("objClass") == REALM), None)
    new = next((m for m in out if m.get("objClass") == REALM), None)
    if old is None or new is None:
        raise MigrationError("--carry-users: a Users (BasicSecurityRealm) module is missing on one side")
    roles = {r.get("id") for r in new.get("roles") or []}
    for user in old.get("users") or []:
        missing = [r for r in user.get("roles") or [] if r not in roles]
        if missing:
            raise MigrationError(f"user {user.get('id')!r} has roles the fresh release lacks: {missing}")
    new["users"] = copy.deepcopy(old.get("users") or [])
    notes.append("Users: carried " + ", ".join(u.get("id", "?") for u in new["users"]) + " (passwords unchanged)")


def ensure_phone_support(modules, notes):
    """Adds the phone upload bucket and the phone role where missing."""
    buckets = [m for m in modules if m.get("objClass") == BUCKET_SERVICE]
    if not buckets:
        notes.append(f"phones: no bucket service; add {PHONE_BUCKET!r} to its initialBuckets by hand")
    for module in buckets:
        initial = module.setdefault("initialBuckets", [])
        if PHONE_BUCKET not in initial:
            initial.append(PHONE_BUCKET)
            notes.append(f"phones: bucket {PHONE_BUCKET!r} added to {module.get('name', 'bucket service')}")

    realms = [m for m in modules if m.get("objClass") == REALM]
    if not realms:
        notes.append(f"phones: no Users realm; role {PHONE_ROLE['id']!r} not added")
    for realm in realms:
        roles = realm.setdefault("roles", [])
        if not any(r.get("id") == PHONE_ROLE["id"] for r in roles):
            roles.append(copy.deepcopy(PHONE_ROLE))
            notes.append(f"phones: role {PHONE_ROLE['id']!r} added to {realm.get('name', 'Users')}")
    return modules


def migrate(live, fresh, args):
    rpm_hosts = parse_map(args.rpm_host)
    camera_hosts = parse_map(args.camera_host)
    notes = []

    lanes = [migrate_lane(m, args, rpm_hosts, camera_hosts, notes)
             for m in live if m.get("objClass") in LANE_CLASSES]
    if not lanes:
        raise MigrationError("no lanes found in the 3.5 config")
    ids = [lane["uniqueID"] for lane in lanes]
    if len(set(ids)) != len(ids):
        raise MigrationError(f"duplicate lane uniqueIDs: {ids}")

    out = [m for m in copy.deepcopy(fresh) if m.get("objClass") not in LANE_CLASSES]
    fresh_service = next((m for m in out if m.get("objClass") == OSCAR_SERVICE), None)
    live_service = next((m for m in live if m.get("objClass") == OSCAR_SERVICE), None)
    if fresh_service is None:
        raise MigrationError("the fresh 3.11 config has no OSCAR Service module")
    if live_service:
        for key in SERVICE_KEYS:
            if key in live_service:
                fresh_service[key] = live_service[key]
        notes.append("OSCAR service: copied " + ", ".join(k for k in SERVICE_KEYS if k in live_service))
    if args.video_retention_days != "ornl":
        days = int(args.video_retention_days)
        fresh_service.setdefault("videoRetentionConfig", {})["timeToRetention"] = days
        notes.append(f"OSCAR service: video retention timeToRetention = {days} days")
    else:
        notes.append("OSCAR service: video retention left at ORNL's 3.11 default")

    # the phone role first, so accounts that hold it are not refused below
    ensure_phone_support(out, notes)
    if args.carry_users:
        carry_users(live, out, notes)

    taken = {m.get("id") for m in out}
    for lane in lanes:
        if lane.get("id") in taken:
            raise MigrationError(f"module id {lane['id']} of lane {lane['name']} collides with a 3.11 module")
    out.extend(lanes)
    return out, notes, lanes


def patch(current):
    """A node already on the release: only the phone additions, everything else as it is."""
    notes = []
    if not isinstance(current, list):
        raise MigrationError("expected a config.json module list")
    out = ensure_phone_support(copy.deepcopy(current), notes)
    if not notes:
        notes.append("phones: nothing to add")
    return out, notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", help="3.5 config.json")
    ap.add_argument("--fresh", help="config.json written by a fresh 3.11 init")
    ap.add_argument("--patch", metavar="CONFIG",
                    help="a running node's config.json to give the phone additions only (instead of --live/--fresh)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--video-retention-days", default="7",
                    help="days before clips are decimated, or 'ornl' to keep the 3.11 default (default 7, as on 3.5)")
    ocr = ap.add_mutually_exclusive_group()
    ocr.add_argument("--ocr-alarms-only", dest="ocr_alarms_only", action="store_const", const=True)
    ocr.add_argument("--ocr-all-occupancies", dest="ocr_alarms_only", action="store_const", const=False,
                     help="keep reading every occupancy, as 3.5 did (default)")
    ap.set_defaults(ocr_alarms_only=False)
    ap.add_argument("--rpm-host", action="append", metavar="OLD=NEW")
    ap.add_argument("--camera-host", action="append", metavar="OLD=NEW")
    ap.add_argument("--carry-users", action="store_true",
                    help="replace the fresh accounts with the old node's (passwords unchanged)")
    args = ap.parse_args(argv)
    if args.patch and (args.live or args.fresh):
        ap.error("--patch replaces --live/--fresh")
    if not args.patch and not (args.live and args.fresh):
        ap.error("--live and --fresh are required (or --patch)")

    try:
        if args.patch:
            out, notes = patch(json.load(open(args.patch)))
            lanes = None
        else:
            live = json.load(open(args.live))
            fresh = json.load(open(args.fresh))
            out, notes, lanes = migrate(live, fresh, args)
    except (MigrationError, OSError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    with open(args.out, "w") as f:
        json.dump(out, f, indent=2)
    if lanes is not None:
        print(f"{len(lanes)} lanes carried over: " + ", ".join(f"{l['name']} ({l['uniqueID']})" for l in lanes))
    for note in notes:
        print("  " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
