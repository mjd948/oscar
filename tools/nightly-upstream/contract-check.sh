#!/usr/bin/env bash
# OSCAR-MIKE contract check, run by the nightly job after an ORNL merge (RUNBOOK step 3).
#
# The phone's secondary inspection uses stock ORNL code: the adjudication command record,
# the viewer's adjudication codes, three definitions, and the adjudication bucket's query
# parameters. A clean ORNL merge can change any of them and break the phone with no
# conflict. This compares the merged tree with the contract fixtures
# (include/osh-oakridge-modules/.../phone/contract/v1/stock-api.json) and runs the phone
# mock's tests against the fixtures.
#
# Usage: contract-check.sh [oscar checkout, default: this repo]
# Exit 0 = contract holds (or the phone detector is not merged yet, which it says);
# 1 = a difference, printed one per line.
set -euo pipefail
ROOT=${1:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}
MODULES=$ROOT/include/osh-oakridge-modules
FIX=${OSCAR_CONTRACT_DIR:-$MODULES/sensors/sensorhub-driver-phone/src/test/resources/phone/contract/v1}

if [ ! -f "$FIX/stock-api.json" ]; then
  echo "contract-check: skipped, no fixtures at $FIX (phone detector not merged into this tree)"
  exit 0
fi

python3 -I - "$ROOT" "$FIX" <<'PY'
import json, os, re, sys
root, fix = sys.argv[1], sys.argv[2]
want = json.load(open(os.path.join(fix, "stock-api.json")))
problems = []

def read(rel):
    p = os.path.join(root, rel)
    if not os.path.isfile(p):
        problems.append(f"missing file {rel}")
        return ""
    return open(p, encoding="utf-8").read()

rad = read("include/osh-oakridge-modules/sensors/sensorhub-utils-rad/src/main/java/org/sensorhub/impl/utils/rad/RADHelper.java")
m = re.search(r"createAdjudicationRecord\(\)\s*\{(.*?)\n    \}", rad, re.S)
if not m:
    problems.append("RADHelper.createAdjudicationRecord() not found")
else:
    fields = re.findall(r'\.addField\("([A-Za-z]+)"', m.group(1))
    if fields != want["adjudicationFields"]:
        problems.append(f"adjudication record fields changed: ORNL {fields}, phone {want['adjudicationFields']}")

for name, uri in want["definitions"].items():
    tail = uri.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    src = rad if "opengis" in uri else read(
        "include/osh-oakridge-modules/services/sensorhub-service-oscar/src/main/java/com/botts/impl/service/oscar/AdjudicationCodesOutput.java")
    if f'"{tail}"' not in src and uri not in src:
        problems.append(f"definition {name} ({uri}) no longer found")

consts = read("web/oscar-viewer/src/lib/data/oscar/adjudication/models/AdjudicationConstants.ts")
codes = dict(re.findall(r'\{code:\s*(\d+),\s*label:\s*"Code \d+: ([^"]*)"', consts))
for code, label in want["adjudicationCodes"].items():
    if codes.get(code) != label:
        problems.append(f"adjudication code {code}: ORNL '{codes.get(code)}', phone '{label}'")

webid = read("include/osh-oakridge-modules/services/sensorhub-service-oscar/src/main/java/com/botts/impl/service/oscar/webid/WebIdResourceHandler.java")
for p in ("occupancyObsId", "laneUid", "webIdEnabled"):
    if f'getParameter("{p}")' not in webid:
        problems.append(f"adjudication upload no longer reads the '{p}' parameter")

for p in problems:
    print("contract-check: " + p)
sys.exit(1 if problems else 0)
PY

OSCAR_CONTRACT_DIR=$FIX python3 -I -m unittest discover -s "$ROOT/tools/mobile-detector-mocks" -p 'test_phone_mock.py' 2>&1 | tail -3
echo "contract-check: OK"
