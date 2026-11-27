"""End-to-end test against the dev Home Assistant container.

Run:  python dev/e2e_test.py
Needs dev/.refresh_token (see dev/README-dev.md). Wipes and recreates the
Multiroom Thermostat config entry in the dev instance.
"""

from __future__ import annotations

import json
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HA = "http://localhost:8123"
DOMAIN = "multiroom_thermostat"
BASE = "climate.fake_thermostat"
WAIT = 15  # controller debounce is 10 s

HERE = pathlib.Path(__file__).parent
failures: list[str] = []


def get_token() -> str:
    refresh = (HERE / ".refresh_token").read_text().strip()
    body = urllib.parse.urlencode(
        {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": f"{HA}/"}
    ).encode()
    with urllib.request.urlopen(f"{HA}/auth/token", body) as resp:
        return json.load(resp)["access_token"]


TOKEN = get_token()


def api(method: str, path: str, data=None):
    req = urllib.request.Request(
        f"{HA}{path}",
        method=method,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def state(entity_id: str) -> dict:
    return api("GET", f"/api/states/{entity_id}")


def call(domain: str, service: str, **data) -> None:
    api("POST", f"/api/services/{domain}/{service}", data)


def check(label: str, actual, expected) -> None:
    ok = actual == expected
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}: {actual!r} (expected {expected!r})")
    if not ok:
        failures.append(label)


def set_temp(sensor: str, value: float) -> None:
    call("input_number", "set_value", entity_id=f"input_number.sim_{sensor}_temp", value=value)


# ---------------------------------------------------------------- setup
print("Resetting config entries")
for entry in api("GET", f"/api/config/config_entries/entry?domain={DOMAIN}"):
    api("DELETE", f"/api/config/config_entries/entry/{entry['entry_id']}")

set_temp("living", 19.0)
set_temp("bedroom", 17.0)
set_temp("office", 18.0)
call("climate", "set_hvac_mode", entity_id=BASE, hvac_mode="heat")
call("climate", "set_temperature", entity_id=BASE, temperature=19.0)

print("Creating config entry")
flow = api("POST", "/api/config/config_entries/flow", {"handler": DOMAIN})
check("first step is user form", flow.get("step_id"), "user")
result = api(
    "POST",
    f"/api/config/config_entries/flow/{flow['flow_id']}",
    {"name": "Living room", "base_entity": BASE},
)
check("entry created", result.get("type"), "create_entry")
entry_id = result["result"]["entry_id"]

for name, sensor in (("Bedroom", "sensor.bedroom_temperature"), ("Office", "sensor.office_temperature")):
    print(f"Adding room {name}")
    flow = api(
        "POST",
        "/api/config/config_entries/subentries/flow",
        {"handler": [entry_id, "room"], "show_advanced_options": False},
    )
    result = api(
        "POST",
        f"/api/config/config_entries/subentries/flow/{flow['flow_id']}",
        {"name": name, "sensor": sensor},
    )
    check(f"room {name} created", result.get("type"), "create_entry")

time.sleep(5)  # entry reloads after subentries are added

zones: dict[str, str] = {}
for s in api("GET", "/api/states"):
    if s["entity_id"].startswith("climate.") and (
        s["attributes"].get("base_entity") == BASE or "sensor_entity" in s["attributes"]
    ):
        zones[s["attributes"]["friendly_name"]] = s["entity_id"]
print("Zone entities:", zones)
check("three zone entities", sorted(zones), ["Bedroom", "Living room", "Office"])
main, bedroom, office = zones["Living room"], zones["Bedroom"], zones["Office"]

check("bedroom current temperature", state(bedroom)["attributes"]["current_temperature"], 17.0)
check("main current temperature (from base)", state(main)["attributes"]["current_temperature"], 19.0)

# ---------------------------------------------------------------- scenarios
print("\nScenario 1: bedroom wants 20 (is 17), living wants 19 (is 19), office wants 18 (is 18)")
m = state(main)
check("main mode is heat_cool", m["state"], "heat_cool")
check("default cap (high setpoint)", m["attributes"]["target_temp_high"], 24.0)
call("climate", "set_temperature", entity_id=main, target_temp_low=19.0, target_temp_high=30.0)
call("climate", "set_temperature", entity_id=bedroom, temperature=20.0)
call("climate", "set_temperature", entity_id=office, temperature=18.0)
time.sleep(WAIT)
check("base setpoint = 19 + 3", state(BASE)["attributes"]["temperature"], 22.0)
m = state(main)["attributes"]
check("leading room", m["leading_room"], "Bedroom")
check("max difference", m["max_temperature_difference"], 3.0)
check("base heating", state(BASE)["attributes"]["hvac_action"], "heating")
check("bedroom hvac_action", state(bedroom)["attributes"]["hvac_action"], "heating")
check("office hvac_action", state(office)["attributes"]["hvac_action"], "idle")

print("\nScenario 2: bedroom warms up to 20 -> every room satisfied")
set_temp("bedroom", 20.0)
time.sleep(WAIT)
check("base setpoint back to 19", state(BASE)["attributes"]["temperature"], 19.0)
# (Not checking the fake thermostat's hvac_action: generic_thermostat keeps heating
# until target + hot_tolerance (0.3), like a real thermostat's hysteresis.)
check("max difference now 0", state(main)["attributes"]["max_temperature_difference"], 0.0)
check("bedroom hvac_action idle", state(bedroom)["attributes"]["hvac_action"], "idle")

print("\nScenario 3: living room warms to 19.4, office wants 19.3 (is 18) -> 19.4 + 1.3 = 20.7 -> 21.0")
set_temp("living", 19.4)
call("climate", "set_temperature", entity_id=office, temperature=19.3)
time.sleep(WAIT)
check("base setpoint rounded up to step", state(BASE)["attributes"]["temperature"], 21.0)
check("leading room", state(main)["attributes"]["leading_room"], "Office")

print("\nScenario 4: office turned off -> living is over its setpoint (19 vs 19.4) -> 19.0")
call("climate", "set_hvac_mode", entity_id=office, hvac_mode="off")
time.sleep(WAIT)
check("base setpoint rounded down", state(BASE)["attributes"]["temperature"], 19.0)
check("office hvac_action off", state(office)["attributes"]["hvac_action"], "off")

print("\nScenario 5: main zone off -> integration leaves the base alone")
call("climate", "set_hvac_mode", entity_id=main, hvac_mode="off")
call("climate", "set_temperature", entity_id=bedroom, temperature=25.0)
time.sleep(WAIT)
check("base untouched", state(BASE)["attributes"]["temperature"], 19.0)
check("control status", state(main)["attributes"]["control_status"], "off")

print("\nScenario 6: main back on -> bedroom 25 vs 20 -> 19.4 + 5 = 24.4 -> 24.5")
call("climate", "set_hvac_mode", entity_id=main, hvac_mode="heat_cool")
time.sleep(WAIT)
check("base setpoint", state(BASE)["attributes"]["temperature"], 24.5)
check("not capped", state(main)["attributes"]["capped"], False)

print("\nScenario 7: main high (cool) setpoint lowered to 23 -> 24.5 is capped to 23.0")
call("climate", "set_temperature", entity_id=main, target_temp_low=19.0, target_temp_high=23.0)
time.sleep(WAIT)
check("base setpoint capped", state(BASE)["attributes"]["temperature"], 23.0)
check("capped attribute", state(main)["attributes"]["capped"], True)

try:
    call("climate", "set_temperature", entity_id=main, target_temp_low=24.0, target_temp_high=23.0)
    rejected = False
except urllib.error.HTTPError:
    rejected = True
check("low above high is rejected", rejected, True)
check("range unchanged after rejection", state(main)["attributes"]["target_temp_low"], 19.0)

print("\nScenario 8: setpoints survive a restart")
api("POST", "/api/services/homeassistant/restart", {})
time.sleep(10)
for _ in range(60):
    try:
        if state(bedroom)["state"] != "unavailable":
            break
    except Exception:  # noqa: BLE001 - HA still restarting
        pass
    time.sleep(2)
time.sleep(WAIT)
check("bedroom setpoint restored", state(bedroom)["attributes"]["temperature"], 25.0)
check("main low restored", state(main)["attributes"]["target_temp_low"], 19.0)
check("main high (cap) restored", state(main)["attributes"]["target_temp_high"], 23.0)
check("office mode restored", state(office)["state"], "off")
# input_numbers reset to their `initial` values on restart: living 19, bedroom 17
check("base setpoint after restart (19 + 25 - 17 = 27, capped)", state(BASE)["attributes"]["temperature"], 23.0)

print()
if failures:
    print(f"{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("ALL PASSED")
