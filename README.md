# Multiroom Thermostat for Home Assistant

Keeps your main thermostat heating until **every** room has reached its own setpoint, using a separate temperature sensor in each room.

It works with any Home Assistant thermostat (`climate` entity) that has a heat mode and a single target temperature.

## How it works

You choose one **base thermostat** and add **rooms**, each with a temperature sensor. The integration creates a virtual thermostat device for the main room (the room the base thermostat sits in) and one for each extra room. Each has its own setpoint, and each can be switched between heat and off.

Every time a temperature or setpoint changes (debounced by 10 s), it computes:

```
base setpoint = base current temperature + max(room setpoint − room current temperature)
```

<p align="center">
  <img src="docs/how-it-works.svg" alt="Each room's gap between setpoint and current temperature is measured. The largest gap (bedroom, +3.0) is added to the base thermostat's own temperature (19.0), giving a base setpoint of 22.0, below the cap of 24." width="760">
</p>

The max runs over the main room and every room set to heat. Rooms whose sensor is unavailable are skipped.

- When a room still needs heat, the result is rounded **up** to the base thermostat's step (for example 0.5 °C), so the base keeps heating.
- When every room is warm enough, the result is rounded **down**, so the base stops.
- The result is clamped to the base thermostat's min temperature, and to the lower of its max temperature and the **cap** (below).
- A new setpoint is only sent when it differs from the base's current one, which avoids unnecessary calls (useful for cloud thermostats with API rate limits).

Example: the base thermostat reads 19.0 °C and the main room wants 19. The bedroom is 17 and wants 20, so the base thermostat is set to 22.0. As the bedroom warms up, the setpoint keeps following the base thermostat's own temperature plus whatever the bedroom still needs, until it's satisfied.

### The cap: the main thermostat's high setpoint

The main room's virtual thermostat runs in **heat/cool** mode with two setpoints:

- **Low (heat) setpoint:** the main room's own target temperature.
- **High (cool) setpoint:** the cap. The base thermostat is never set above it, however cold a room is. The default is 24°.

Nothing ever cools. The high setpoint is just a convenient dial for the cap on your dashboard. When the cap is limiting the setpoint, the main thermostat's `capped` attribute is `true`. Setting the low setpoint above the high one is rejected.

Extra rooms have a single heat setpoint.

### Switching things off

| Action | Effect |
|---|---|
| Set a room's thermostat to **off** | That room is ignored |
| Set the **main** thermostat to **off** (instead of heat/cool) | The integration stops touching the base thermostat entirely |
| Base thermostat not in `heat` mode (e.g. `off`, `heat_cool`, eco) | Nothing is sent; `control_status` says why |

While the main thermostat is on, the integration owns the base thermostat's setpoint. Change the main room's virtual setpoint instead of the base thermostat's own: a manual change on the base thermostat will be overwritten on the next update.

### Attributes

The main room's entity exposes `control_status`, `computed_base_setpoint`, `max_temperature_difference`, `leading_room` (the room currently driving the setpoint) and `capped`. Every room exposes its `temperature_difference`.

## Installation

1. Copy `custom_components/multiroom_thermostat` into your Home Assistant `config/custom_components/` folder (or add this repo to HACS as a custom repository).
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Multiroom Thermostat**. Pick the base thermostat and name the main room.
4. On the integration's page, use **Add room** for each room (a name and a temperature sensor). Rooms can be edited or deleted there later. The base thermostat can be changed with **Reconfigure**.

Setpoints (including the cap) and on/off states are restored after a restart. The UI is available in English and Dutch.

Requires Home Assistant 2025.3 or newer (config subentries). Tested on 2026.11.3.

## Development / testing

`dev/` contains a Docker Home Assistant with a simulated base thermostat (`climate.fake_thermostat`, a `generic_thermostat`) and room sensors driven by `input_number` helpers.

```powershell
docker compose -f dev/docker-compose.yml up -d
```

```powershell
python dev/e2e_test.py
```

The test creates the integration and two rooms through the REST API. It then runs eight scenarios (heat demand, satisfied, rounding up and down, room off, main off, cap via the high setpoint, restart) and checks the setpoint the simulated base thermostat receives. See `dev/README-dev.md` for the dev login.
