# beny-wifi-card

Lovelace card for the [Beny WiFi](https://github.com/Jarauvi/beny_wifi) Home Assistant
integration. Renders charger artwork (SVG) with live status, and exposes the most used
controls: start/stop charging, mode dropdowns and timer setting.

The card resolves all entities automatically from a single device — no entity ids to configure.

## Features

- **The SVG is the card.** The charger artwork (`src/charger.svg`) is embedded into
  the bundle at build time and fills the card; the title is the selected device's name.
  - `#charger_plug` — hidden when the charger state implies the EV is plugged in
    (configurable with `plug_hidden_states`).
  - `#charger_state` — status indicator, colored per state and pulsing while charging.
  - `#charger_power_text`, `#charger_current_limit_text`, `#charger_energy_text`,
    `#charger_timer_text` — live text overlays.
  - `#charger_state_text` — optional state text overlay (absent from the current
    artwork; add a text element with this id in Inkscape to enable it).
  - `#charger_controls` — optional placeholder: draw a rect with this id in Inkscape
    and the control bar (start/stop, mode dropdowns, timer) is embedded exactly over
    that area. Without it, the controls are appended on a strip below the artwork.
- **Controls live inside the SVG canvas**: start/stop charging, charging mode and
  DLB mode dropdowns (hidden when the entity does not exist), and timer inputs
  calling `beny_wifi.set_timer` / `reset_timer`.

## Configuration

The card is configured through its GUI editor: pick the charger from a dropdown
listing only `beny_wifi` devices. The equivalent YAML:

```yaml
type: custom:beny-wifi-card
device: <device_id>            # selected in the editor
plug_hidden_states:            # optional, states that hide #charger_plug
  - starting
  - waiting
  - charging
```

`device` is the Home Assistant device id (what the editor stores). The card resolves
all its `beny_wifi` entities from that device automatically.

## Installation (dev environment)

1. Build: `cd beny-wifi-card && npm install && npm run build`
   (`build` also deploys the bundle and the SVG to
   `config/www/community/beny-wifi-card/`. With `npm run watch`, run
   `npm run deploy` after edits.)
2. The deploy folder mirrors the HACS layout:
   `config/www/community/beny-wifi-card/` contains `beny-wifi-card.js` and
   `charger.svg`. The SVG is also embedded inside the JS bundle, so the card
   works even if only the `.js` is installed (which is what HACS downloads for
   plugins); when `charger.svg` sits next to the module it is loaded at runtime,
   so artwork edits show up without a rebuild.
3. Add a Lovelace resource: Settings → Dashboards → Resources →
   `/local/community/beny-wifi-card/beny-wifi-card.js` (type: JavaScript module).
   HA serves `/local/` with a 31-day cache header, so hard-refresh
   (Ctrl+Shift+R) after rebuilding.
4. Add the card to a dashboard with YAML mode using the config above.

## Project layout

```
src/beny-wifi-card.js   card source (Lit element)
src/charger.svg         charger artwork, embedded into the bundle at build time
dist/beny-wifi-card.js  built bundle — the only file users install
node_modules/           build-time dependencies only, never shipped
```

To move the project to its own repo, just copy the folder (without `node_modules/`)
and update the `deploy` script's target path (or copy `dist/beny-wifi-card.js` and
`src/charger.svg` into that install's `config/www/community/beny-wifi-card/`).

## Element ID contract

Your SVG must use these ids for the card to drive it:

| Element id | Behaviour |
|---|---|
| `charger_controls` | optional placeholder rect; the control bar is embedded over its bounding box |
| `charger_plug` | `display: none` while state is in `plug_hidden_states` |
| `charger_state` | gets class `bw-state-<state>` and inline fill from the state color map; `bw-state-charging` pulses |
| `charger_state_text` | charger state, uppercase |
| `charger_power_text` | live power, `kW` |
| `charger_current_limit_text` | max current, `A` |
| `charger_energy_text` | total energy, `kWh` |
| `charger_timer_text` | `HH:MM - HH:MM` or `not set` |

States come from the `charger_state` sensor: `abnormal`, `unplugged`, `standby`,
`starting`, `unknown`, `waiting`, `charging`.
