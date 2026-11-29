# OSCAR-MIKE phone detectors

An Android phone running OSCAR-MIKE reads a radiation detector (Kromek D3S, an STE or
Polimaster pager, or an RS-350), runs its own alarm and identification, and can push what it
sees to this node. Each phone is one lane: it moves on the map with its GPS position, shows its
counts and alarm state live, and each of its alarms becomes an event, with the gamma spectrum in
Event Details when the detector has one.

The phone dials the node over HTTPS; the node never dials the phone, so the phone can be on
cellular data or joined to an RS-350's own Wi-Fi. On the phone the link is off until it is set up
(Settings → Data and map → OSCAR server); with it off, nothing leaves the phone.

## What the node needs

This fork's standard `config.json` has both of the additions phones need on top of ORNL's 4.0:

- the bucket `mobile` in the Bucket Storage Service's `initialBuckets` (phones upload there);
- the role `mobile-ingest` in the Users realm, allowed only `bucketservice[*]/create/mobile` and
  `bucketservice[*]/get/mobile`.

ORNL's 4.0 already archives the `location` output that carries the phone's GPS track, so the
storage lists need nothing.

A node initialised from ORNL's release config, or already running, keeps its own `config.json`.
Give it the two additions with

```sh
python3 -I tools/live-upgrade/migrate-config.py --patch config.json --out config.new.json
```

which adds only what is missing and leaves lanes, users and everything else as they are.
`migrate-config.py --live … --fresh …` adds them too, before `--carry-users` checks roles, so phone
accounts carry over. Install the
result the way the live-upgrade plan installs a config (stop the oscar container, copy the file
into the `oscar_oscar_state` volume as uid 10001, mode 600, start it again).

## A lane per phone

In the SensorHub admin console, Sensors → Add New Module → **Mobile Detector System**:

- **Module Name**: 12 characters or fewer, as for every lane.
- **UniqueID**: the phone's lane key, the same text as "Lane" in the phone's OSCAR settings.
  1–64 letters, digits, `.`, `_` or `-`, starting with a letter or digit. The lane's system UID
  becomes `urn:osh:system:lane:<UniqueID>` and its phone driver `urn:osh:sensor:phone:<UniqueID>`.
- **Detector Connection** → Modify → **OSCAR-MIKE Phone**. There is no host or port. Set:
  - **Allowed Users**: the phone's user name. With the list empty, any user allowed to create in
    the `mobile` bucket may post to the lane.
  - **Silence Timeout (s)**: how long without a live upload before the lane shows offline (30).
  - **Automatic Web-ID** and **Web-ID DRF**: send each alarm spectrum to Web-ID. Off by default;
    the node needs internet access for it. The phone can also ask for it per event.

The lane needs no occupancy process and no cameras: the phone sends its alarms as finished events.

## The phone's user

Give each phone its own account with only the `mobile-ingest` role, so a lost phone can post to
its lane and nothing else (not the Connected Systems API, other buckets or other lanes).

The viewer's Users page offers only the admin, operator and viewer roles, so create this account
in the SensorHub admin console instead: Security → **Users** → add a user with the phone's name, a
password of 14 or more characters, and the role `mobile-ingest`. Then add the name to the lane's
**Allowed Users**.

On the phone, enter the node's address, the lane key, this user and its password, and use **Test
connection**. The phone sends Basic credentials until the node sets an `OSCAR_SESSION` cookie,
then reuses the cookie. The node sets one when it verifies the password afresh; for 30 s after a
verification it answers Basic requests from a cache without a new session, so a phone that
restarts within that time sends Basic for up to 30 s.

## Reaching the node over Tailscale

The phone reaches the node by its MagicDNS name, `https://<node>.<tailnet>.ts.net`. Android apps do
not trust a self-signed certificate, so give the node one the phone trusts. Either:

- **`tailscale cert`** on the node writes a publicly trusted certificate for its MagicDNS name:

  ```sh
  sudo tailscale cert --cert-file server.crt --key-file server.key <node>.<tailnet>.ts.net
  ```

  Use it at `init` with `--tls-mode import --certificate server.crt --private-key server.key`, or
  on an existing deployment copy both files into `tls/` and run
  `docker compose up -d --force-recreate gateway` (see `dist/release/DEPLOYMENT.md`). The
  certificate covers only the MagicDNS name, so LAN clients that use another name will then see a
  warning, and it lasts 90 days: run `tailscale cert` again before it expires.
- **`tailscale serve`** keeps the node's own certificate and puts Tailscale's HTTPS in front of it
  on the tailnet only, for example `sudo tailscale serve --bg --https=8443 https+insecure://127.0.0.1:443`;
  the phone then uses `https://<node>.<tailnet>.ts.net:8443`. Pick a port the gateway does not
  already hold on the node.

In the tailnet ACLs, tag the phones and allow that tag to reach only the node's HTTPS port.

## What to expect

- **Map**: the phone is a walker that follows its fixes without re-centring the map. It turns red
  while the phone's alarm is on, goes grey after 15 s with neither counts nor fixes, and says
  "Position as of …" when counts keep coming but the last fix is old (indoors). Its popup shows
  gamma rate, dose rate, neutron rate, detector model and battery levels. These need the viewer's
  `feat/phone-detector` changes.
- **Events**: each alarm is an event at the place it began. For a D3S or RS-350 the alarm spectrum
  and its background open in Event Details; a pager's events have counts and no spectrum. The
  event arrives when the alarm ends.
- **Outages**: the phone keeps up to an hour of readings and sends them in order when it is back;
  an event is sent once, however often the phone retries.

## Trying it without a phone

`tools/mobile-detector-mocks/phone_mock.py` posts what the app posts: a walking track at 1 Hz, an
alarm every 150 s followed by its event (with an N42 fixture, or no file with `--mode pager`), and a
40 s GPS gap while counts continue. On the scratch stack, `tools/scratch-verification` seeds the
lanes Phone 1 and Pager 1 and the user `scratch-phone`, `mockctl.sh start phone` runs the mock,
and `check-map.mjs` checks the walker, its popup and the stale-position title (see its README).

## The upload endpoint

`/sensorhub/buckets/mobile/<lane>`:

| Request | Answer |
|---|---|
| `GET` | `{laneUid, laneKey, started, connected, serverTime, lastLiveAt}` |
| `POST /live`, JSON, ≤ 512 KiB, ≤ 600 samples | `{accepted, dropped, serverTime, laneUid}`; samples at or before the last accepted time, or more than 5 min ahead of the node's clock, are dropped |
| `POST /event`, multipart: field `event`, optional file `foreground` (`<eventId>.n42`) | 201 `{status: "linked", eventId, occupancyObsId, laneUid, n42, webId}`; a retry of the same event gets 200 and the same body; the same ID with a different summary gets 409 |
| `GET /event/<eventId>` | the node's record of that event |

401 means the sign-in failed; 403 that the user may not post to that lane; 404 that the lane does
not exist or is stopped. The server side is `MobileIngestHandler` and `PhonePushSensor` in
`include/osh-oakridge-modules`.
