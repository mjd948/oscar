#!/usr/bin/env python3
"""
Add the scratch-verification lanes to an OSCAR 3.11 config.json.

  python3 -I seed-scratch-lanes.py config.json config.new.json

Two Rapiscan portals (rapiscan_mock.py on 10100/10101, each with one RTSP camera), two
mobile detector lanes (rs350_mock.py on 10110, d5_mock.py on 10111) and two OSCAR-MIKE phone
lanes (phone_mock.py, which dials the node: Phone 1 with a D3S and Pager 1 with a counter).
Lanes already present by name are left alone. Members are not written: LaneSystem builds them
from laneOptionsConfig.

Phones also need the mobile bucket, the mobile-ingest role and a user: the first two come from
migrate-config.py's phone additions (already in a fresh init from this branch), and the user
PHONE_USER (default scratch-phone) is added with role mobile-ingest when PHONE_PW_FILE names a
file holding its password (at least 14 characters). The password is stored hashed.

3.11 gotchas this encodes:
  * lane names must be 12 characters or fewer (LaneSystem refuses to initialize otherwise);
  * a CustomCameraConfig takes the RTSP port in remoteHost ("host:9001") and a leading "/" in
    streamPath. The 3.5 form (remoteHost "host", streamPath ":9001/cam1") now builds
    rtsp://host/:9001/cam1 and the camera never connects.

Environment: MOCK_HOST (default 172.18.0.1, the docker bridge gateway seen from the oscar
container), CAM_HOST (default 10.235.20.94, the RTSP sim box), PHONE_USER, PHONE_PW_FILE.
"""
import base64
import hashlib
import importlib.util
import json
import os
import sys
import uuid

MOCK_HOST = os.environ.get("MOCK_HOST", "172.18.0.1")
CAM_HOST = os.environ.get("CAM_HOST", "10.235.20.94")
PHONE_USER = os.environ.get("PHONE_USER", "scratch-phone")
LANE = "com.botts.impl.system.lane"
HERE = os.path.dirname(os.path.abspath(__file__))


def migrate_config():
    spec = importlib.util.spec_from_file_location(
        "migrate_config", os.path.join(HERE, "..", "live-upgrade", "migrate-config.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pbkdf2(password, strength=16):
    """The node's PasswordHasher format: PBKDF2WithHmacSHA1:<strength>:<salt b64>:<hash b64>."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha1", password.encode(), salt, 1 << strength, dklen=16)
    return f"PBKDF2WithHmacSHA1:{strength}:{base64.b64encode(salt).decode()}:{base64.b64encode(digest).decode()}"


def camera(port, path):
    return {"objClass": f"{LANE}.config.CustomCameraConfig", "remoteHost": f"{CAM_HOST}:{port}",
            "streamPath": path, "username": "", "password": "", "bufferSize": 0}


def portal(name, uid, rpm_port, lat, lon, cam_port, cam_path):
    return {
        "objClass": f"{LANE}.config.LaneConfig",
        "laneOptionsConfig": {
            "objClass": f"{LANE}.config.LaneOptionsConfig",
            "rpmConfig": {
                "objClass": f"{LANE}.config.RapiscanRPMConfig",
                "emlConfig": {"objClass": f"{LANE}.config.RapiscanRPMConfig$EMLConfig",
                              "emlEnabled": False, "isCollimated": False, "laneWidth": 4.6},
                "remoteHost": MOCK_HOST, "remotePort": rpm_port},
            "ffmpegConfig": [camera(cam_port, cam_path)]},
        "operationalViewKeys": ["scratch"],
        "uniqueID": uid, "autoDelete": True,
        "location": {"objClass": "org.sensorhub.api.sensor.PositionConfig$LLALocation",
                     "lat": lat, "lon": lon, "alt": 0.0},
        "subsystems": [], "id": str(uuid.uuid4()), "autoStart": True,
        "moduleClass": f"{LANE}.LaneSystem", "name": name}


def mobile(name, uid, rpm_class, port):
    rpm = {"objClass": f"{LANE}.config.{rpm_class}", "remoteHost": MOCK_HOST, "remotePort": port}
    return {
        "objClass": f"{LANE}.mobile.config.MobileDetectorConfig",
        "detectorConfig": dict(rpm),
        "laneOptionsConfig": {"objClass": f"{LANE}.config.LaneOptionsConfig", "rpmConfig": dict(rpm)},
        "operationalViewKeys": ["scratch"],
        "uniqueID": uid, "autoDelete": True, "subsystems": [], "id": str(uuid.uuid4()),
        "autoStart": True, "moduleClass": f"{LANE}.mobile.MobileDetectorSystem", "name": name}


def phone(name, uid):
    rpm = {"objClass": f"{LANE}.config.PhoneRPMConfig", "allowedUsers": [PHONE_USER],
           "silenceTimeoutSeconds": 30, "autoWebId": False}
    return {
        "objClass": f"{LANE}.mobile.config.MobileDetectorConfig",
        "detectorConfig": dict(rpm),
        "laneOptionsConfig": {"objClass": f"{LANE}.config.LaneOptionsConfig", "rpmConfig": dict(rpm)},
        "operationalViewKeys": ["scratch"],
        "uniqueID": uid, "autoDelete": True, "subsystems": [], "id": str(uuid.uuid4()),
        "autoStart": True, "moduleClass": f"{LANE}.mobile.MobileDetectorSystem", "name": name}


def add_phone_user(cfg):
    pw_file = os.environ.get("PHONE_PW_FILE")
    if not pw_file:
        print(f"NOTE: PHONE_PW_FILE not set; add the user {PHONE_USER!r} (role mobile-ingest) by hand")
        return
    password = open(pw_file).read().strip()
    assert len(password) >= 14, "the phone password must be at least 14 characters"
    realm = next((m for m in cfg if m.get("objClass") == "org.sensorhub.impl.security.BasicSecurityRealmConfig"), None)
    assert realm is not None, "no Users realm in this config"
    if any(u.get("id") == PHONE_USER for u in realm.setdefault("users", [])):
        print(f"NOTE: user {PHONE_USER!r} already exists; left as it is")
        return
    realm["users"].append({
        "objClass": "org.sensorhub.impl.security.BasicSecurityRealmConfig$UserConfig",
        "id": PHONE_USER, "name": "Scratch phone", "password": pbkdf2(password),
        "roles": ["mobile-ingest"], "allow": [], "deny": []})


def main(src, dst):
    cfg = json.load(open(src))
    names = {m.get("name") for m in cfg}
    lanes = [
        portal("Marshall", "SCR1", 10100, 38.88772704574456, -77.06768486467479, 9001, "/cam1"),
        portal("Selfridge", "SCR2", 10101, 38.8731, -77.0652, 9002, "/cam2"),
        mobile("Patrol 1", "PATROL1", "RS350RPMConfig", 10110),
        mobile("D5 Walker", "D5W1", "D5RPMConfig", 10111),
        phone("Phone 1", "PHONE1"),
        phone("Pager 1", "PAGER1"),
    ]
    for lane in lanes:
        assert len(lane["name"]) <= 12, lane["name"]
        if lane["name"] not in names:
            cfg.append(lane)
    for module in cfg:
        if module.get("objClass") == "org.sensorhub.ui.AdminUIConfig":
            forms = module.get("customForms", [])
            if not any(str(f.get("configClass", "")).endswith("MobileDetectorConfig") for f in forms):
                print("NOTE: Admin UI has no MobileDetectorConfig form; the walker lanes will use the generic form")
    notes = []
    migrate_config().ensure_phone_support(cfg, notes)
    for note in notes:
        print("NOTE: " + note)
    add_phone_user(cfg)
    json.dump(cfg, open(dst, "w"), indent=2)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
