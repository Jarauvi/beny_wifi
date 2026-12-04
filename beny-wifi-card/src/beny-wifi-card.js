import { LitElement, html, css } from "lit";
import defaultSvg from "./charger.svg";

const DOMAIN = "beny_wifi";

/** States in which the toggle button stops (rather than starts) charging. */
const ACTIVE_STATES = ["charging", "waiting"];

/** States in which the toggle button is disabled. */
const DISABLED_STATES = ["unknown", "unavailable", "unplugged", "abnormal"];

/**
 * Visual state machine, one entry per integration charger_state value:
 * plug: EV plug drawn; indicator: which toggle button layer is visible;
 * enabled: start/stop button clickable; overlay: SVG state overlay group.
 * States missing from the table (e.g. HA "unavailable") fall back to a
 * disabled button, the unplugged button layer and no overlay.
 */
const CHARGER_VISUAL_STATES = {
  unplugged: { plug: true,  indicator: "unplugged", enabled: false, overlay: "unplugged" },
  standby:   { plug: false, indicator: "off",       enabled: true,  overlay: "idle" },
  // "starting" is a post-stop transitional state the Z-Box app displays as
  // plain standby, so the button offers start (restart) rather than stop.
  starting:  { plug: false, indicator: "off",       enabled: true,  overlay: "idle" },
  unknown:   { plug: false, indicator: "unplugged", enabled: false, overlay: "idle" },
  waiting:   { plug: false, indicator: "on",        enabled: true,  overlay: "idle" },
  charging:  { plug: false, indicator: "on",        enabled: true,  overlay: "charging" },
  abnormal:  { plug: false, indicator: "unplugged", enabled: false, overlay: "error" },
  // Preview-only alias so the test harness can exercise the idle overlay.
  idle:      { plug: false, indicator: "off",       enabled: true,  overlay: "idle" },
};

/** Translations for the SVG label texts (EN matches the artwork). */
const LABELS = {
  fi: {
    power: "Teho:",
    current_limit: "Rajoitus:",
    energy: "Ladattu:",
    state: "Laturi:",
    mode: "Tila:",
    timer_start: "Aloitus:",
    timer_end: "Lopetus:",
    emergency_off: "Hätäpysäytys",
    ground_leakage: "Maavika",
  },
  en: {
    power: "Power:",
    current_limit: "Current limit:",
    energy: "Charged energy:",
    state: "State:",
    mode: "Mode:",
    timer_start: "Timer start:",
    timer_end: "Timer end:",
    emergency_off: "Emergency Off",
    ground_leakage: "Ground Leakage",
  },
};

/** Translations for the dialogs. */
const DIALOG_LABELS = {
  fi: {
    timer_title: "Ajastin",
    mode_title: "Lataustila",
    dlb_title: "DLB-tila",
    current_title: "Virran rajoitus",
    start_time: "Aloitusaika",
    end_time: "Lopetusaika",
    current: "Virta (A)",
    set: "Aseta",
    reset: "Nollaa",
    cancel: "Peruuta",
    close: "Sulje",
    invalid_time: "Anna aika muodossa HH:MM",
    out_of_range: "Virta sallittu välillä {min}–{max} A",
  },
  en: {
    timer_title: "Timer",
    mode_title: "Charging mode",
    dlb_title: "DLB mode",
    current_title: "Current limit",
    start_time: "Start time",
    end_time: "End time",
    current: "Current (A)",
    set: "Set",
    reset: "Reset",
    cancel: "Cancel",
    close: "Close",
    invalid_time: "Enter a time as HH:MM",
    out_of_range: "Current must be {min}–{max} A",
  },
};

const TIME_RE = /^(\d{1,2}):(\d{2})$/;

class BenyWifiCardEditor extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false },
      config: { attribute: false },
    };
  }

  static get styles() {
    return css`
      .hint {
        font-size: 11px;
        color: var(--secondary-text-color, #888);
        margin-top: 8px;
      }
      select {
        width: 100%;
        padding: 8px;
        background: var(--card-background-color, #fff);
        color: var(--primary-text-color, #333);
        border: 1px solid var(--divider-color, #ccc);
        border-radius: 4px;
        font-size: 14px;
      }
    `;
  }

  setConfig(config) {
    this.config = { ...config };
  }

  /** Devices that have at least one beny_wifi entity. */
  _chargerDevices() {
    const deviceIds = new Set(
      Object.values(this.hass?.entities || {})
        .filter((e) => e.platform === DOMAIN && e.device_id)
        .map((e) => e.device_id)
    );
    return Object.entries(this.hass?.devices || {}).filter(([id]) => deviceIds.has(id));
  }

  _deviceChanged(ev) {
    if (!this.config) return;
    const config = { ...this.config, device: ev.target.value };
    delete config.name;
    this.config = config;
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config },
        bubbles: true,
        composed: true,
      })
    );
  }

  render() {
    if (!this.hass) {
      return html`<div class="hint">Open the card editor on a dashboard to select a charger.</div>`;
    }
    const devices = this._chargerDevices();
    return html`
      <select .value=${this.config?.device || ""} @change=${this._deviceChanged}>
        <option value="" disabled selected>Select charger…</option>
        ${devices.map(
          ([id, device]) => html`
            <option value=${id} ?selected=${id === this.config?.device}>
              ${device.name_by_user || device.name || id}
            </option>
          `
        )}
      </select>
      <div class="hint">Lists every device provided by the beny_wifi integration.</div>
    `;
  }
}

customElements.define("beny-wifi-card-editor", BenyWifiCardEditor);

class BenyWifiCard extends LitElement {
  static get properties() {
    return {
      hass: { attribute: false },
      config: { attribute: false },
      _dialog: { state: true },
    };
  }

  static get styles() {
    return css`
      :host {
        display: block;
        position: relative;
      }
      ha-card {
        padding: 0;
        display: block;
        overflow: hidden;
      }
      .bw-header {
        font-size: 1.1em;
        font-weight: 600;
        padding: 10px 14px 6px;
      }
      .bw-svg-wrap svg {
        width: 100%;
        height: auto;
        display: block;
      }
      @keyframes bw-blink {
        0%, 100% { opacity: 1; }
        50%      { opacity: 0.3; }
      }
      .bw-blink {
        animation: bw-blink 2.5s ease-in-out infinite;
      }
      @keyframes bw-travel {
        0%, 100% { transform: translateY(0); }
        50%      { transform: translateY(13px); }
      }
      .bw-travel {
        animation: bw-travel 4.5s ease-in-out infinite;
      }
      /* Clicked start/stop indicator blinks until the state change arrives. */
      @keyframes bw-feedback {
        0%, 100% { opacity: 1; }
        50%      { opacity: 0.2; }
      }
      .bw-toggle-feedback {
        animation: bw-feedback 0.8s ease-in-out infinite;
      }
      /* Charging: blocks1 slides up, blocks2 down; after both reach the end the
         whole overlay fades out, the blocks snap back and the overlay fades in. */
      @keyframes bw-charge-up {
        0%   { transform: translateY(0); }
        40%  { transform: translateY(-5.6806694px); }
        50%  { transform: translateY(-5.6806694px); }
        50.1%{ transform: translateY(0); }
        100% { transform: translateY(0); }
      }
      @keyframes bw-charge-down {
        0%   { transform: translateY(0); }
        40%  { transform: translateY(5.7120828px); }
        50%  { transform: translateY(5.7120828px); }
        50.1%{ transform: translateY(0); }
        100% { transform: translateY(0); }
      }
      @keyframes bw-charge-fade {
        0%   { opacity: 1; }
        40%  { opacity: 1; }
        50%  { opacity: 0; }
        50.1%{ opacity: 0; }
        70%  { opacity: 1; }
        100% { opacity: 1; }
      }
      .bw-charge-up   { animation: bw-charge-up 6s ease-in-out infinite; }
      .bw-charge-down { animation: bw-charge-down 6s ease-in-out infinite; }
      .bw-charge-fade { animation: bw-charge-fade 6s ease-in-out infinite; }
      .bw-backdrop {
        position: absolute;
        inset: 0;
        background: rgba(0, 0, 0, 0.4);
        display: flex;
        align-items: center;
        justify-content: center;
        z-index: 1000;
      }
      .bw-dialog {
        background: var(--card-background-color, #fff);
        color: var(--primary-text-color, #333);
        border-radius: 12px;
        padding: 16px;
        width: 300px;
        max-width: 90vw;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.3);
        font-family: var(--paper-font-body1_-_font-family, sans-serif);
        font-size: 14px;
        box-sizing: border-box;
      }
      .bw-dialog h3 {
        margin: 0 0 12px;
        font-size: 16px;
        font-weight: 600;
      }
      .bw-field {
        display: flex;
        align-items: center;
        gap: 8px;
        margin: 8px 0;
      }
      .bw-field label {
        flex: 0 0 110px;
        color: var(--secondary-text-color, #666);
      }
      .bw-field input,
      .bw-field select {
        flex: 1;
        min-width: 0;
        padding: 8px;
        background: var(--card-background-color, #fff);
        color: var(--primary-text-color, #333);
        border: 1px solid var(--divider-color, #ccc);
        border-radius: 4px;
        font-size: 14px;
        font-family: inherit;
        box-sizing: border-box;
      }
      .bw-error {
        color: var(--error-color, #db4437);
        font-size: 12px;
        margin-top: 8px;
      }
      .bw-actions {
        display: flex;
        gap: 8px;
        margin-top: 12px;
        justify-content: flex-end;
      }
      .bw-actions button {
        padding: 8px 14px;
        border: none;
        border-radius: 6px;
        background: var(--primary-color, #03a9f4);
        color: var(--text-primary-color, #fff);
        cursor: pointer;
        font-size: 14px;
        font-family: inherit;
      }
      .bw-actions button.bw-secondary {
        background: var(--secondary-background-color, #e0e0e0);
        color: var(--primary-text-color, #333);
      }
    `;
  }

  setConfig(config) {
    if (!config || typeof config !== "object") {
      throw new Error("Invalid configuration");
    }
    if (!config.device) {
      throw new Error("beny-wifi-card requires a device");
    }
    this.config = config;
    this._svgRoot = null;
    this._siblingSvgTried = false;
    this._dialog = null;
    this._pendingToggle = null;
    this._pendingToggleTimeout = null;
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    if (this._pendingToggleTimeout) clearTimeout(this._pendingToggleTimeout);
  }

  getCardSize() {
    return 5;
  }

  static getStubConfig(hass) {
    const entry = Object.values(hass?.entities || {}).find(
      (e) => e.platform === DOMAIN && e.device_id
    );
    return entry ? { device: entry.device_id } : { device: "" };
  }

  static async getConfigElement() {
    return document.createElement("beny-wifi-card-editor");
  }

  _str(en, fi) {
    const isFi = String(this.hass?.language || "").toLowerCase().startsWith("fi");
    return isFi ? fi : en;
  }

  _labels() {
    return this._str(LABELS.en, LABELS.fi);
  }

  _dialogLabels() {
    return this._str(DIALOG_LABELS.en, DIALOG_LABELS.fi);
  }

  /** Localize an integration select option / charger state via HA translations. */
  _localizeEntityText(translationKey, value) {
    const localized = this.hass?.localize?.(
      `component.${DOMAIN}.entity.${translationKey}.state.${value}`
    );
    return localized || value;
  }

  /** Resolve the HA device id from a device id or a (friendly) device name. */
  _resolveDeviceId() {
    const wanted = String(this.config.device);
    const devices = this.hass?.devices || {};
    if (devices[wanted]) return wanted;
    for (const [id, device] of Object.entries(devices)) {
      if ((device.name || "").toLowerCase() === wanted.toLowerCase()) return id;
      if ((device.name_by_user || "").toLowerCase() === wanted.toLowerCase()) return id;
    }
    return null;
  }

  _deviceName(deviceId) {
    const device = deviceId ? this.hass?.devices?.[deviceId] : null;
    return device ? device.name_by_user || device.name || "Beny WiFi" : "Beny WiFi";
  }

  /** Map integration translation keys to entity ids for the configured device. */
  _resolveEntities(deviceId) {
    const out = {};
    if (!deviceId) return out;
    for (const [entityId, entry] of Object.entries(this.hass?.entities || {})) {
      if (entry.platform !== DOMAIN || entry.device_id !== deviceId) continue;
      const key = entry.translation_key;
      if (!key) continue;
      // Prefer the number entity for a key: it carries the configured min/max attributes.
      if (!out[key] || (entityId.startsWith("number.") && !out[key].startsWith("number."))) {
        out[key] = entityId;
      }
    }
    return out;
  }

  _stateOf(entityId) {
    if (!entityId) return undefined;
    return this.hass?.states?.[entityId]?.state;
  }

  _isNumeric(value) {
    return value !== undefined && value !== null && value !== "" &&
      value !== "unknown" && value !== "unavailable" && !isNaN(Number(value));
  }

  _fmtTime(value) {
    if (!value || value === "unknown" || value === "unavailable") return null;
    if (value === "not_set" || value === "none") return "-";
    const text = String(value);
    // Timer sensors are UTC timestamps ("2026-11-27 05:30:00+00:00"); the
    // charger works in UTC, so show the UTC time portion as-is.
    const iso = text.match(/^\d{4}-\d{2}-\d{2}[T ](\d{1,2}):(\d{2})/);
    if (iso) {
      return `${iso[1].padStart(2, "0")}:${iso[2]}`;
    }
    // Plain HH:MM or HH:MM:SS: truncate to HH:MM.
    const m = text.match(/^(\d{1,2}:\d{2})/);
    return m ? m[1] : text;
  }

  updated() {
    this._ensureSvg();
    this._applyToSvg();
  }

  /**
   * Insert the embedded SVG immediately, then try to replace it with a
   * charger.svg sitting next to the module (same folder). This keeps the card
   * self-contained when only the JS is installed (e.g. by HACS), while making
   * artwork edits show up in the browser without a rebuild during development.
   */
  _ensureSvg() {
    const host = this.renderRoot?.querySelector(".bw-svg-wrap");
    if (!host || this._svgRoot) return;
    this._insertSvg(defaultSvg);
    this._loadSiblingSvg();
  }

  _insertSvg(svgText) {
    const host = this.renderRoot?.querySelector(".bw-svg-wrap");
    if (!host) return;
    const doc = new DOMParser().parseFromString(svgText, "image/svg+xml");
    const svg = doc.querySelector("svg");
    if (!svg) return;
    host.replaceChildren(document.importNode(svg, true));
    this._svgRoot = host.querySelector("svg");
    if (this._svgRoot) {
      this._applyTextTheme(this._svgRoot);
      this._wireSvg(this._svgRoot);
    }
  }

  async _loadSiblingSvg() {
    if (this._siblingSvgTried) return;
    this._siblingSvgTried = true;
    try {
      const url = new URL("charger.svg", import.meta.url);
      // no-store: /local/ files carry a 31-day cache header, which would serve
      // a stale artwork after redeploying an edited SVG.
      const resp = await fetch(url, { cache: "no-store" });
      if (!resp.ok) return;
      const text = await resp.text();
      if (!text.includes("<svg")) return;
      this._insertSvg(text);
      this._applyToSvg();
    } catch (_err) {
      // embedded artwork already in place
    }
  }

  /** Recolor texts with theme variables so light/dark themes both work. */
  _applyTextTheme(svg) {
    // Warning groups keep their artwork colors (red) — do not recolor them.
    const skip = new Set();
    for (const id of ["charger_emergency_off", "charger_ground_leakage"]) {
      const group = svg.querySelector(`#${id}`);
      if (!group) continue;
      skip.add(group);
      group.querySelectorAll("*").forEach((el) => skip.add(el));
    }
    const primary = "var(--primary-text-color, #333)";
    const secondary = "var(--secondary-text-color, #888)";
    svg.querySelectorAll("text").forEach((t) => {
      if (skip.has(t)) return;
      const id = t.id || "";
      if (!id.startsWith("charger_")) return;
      t.style.fill = id.endsWith("_label") ? secondary : primary;
      t.removeAttribute("fill");
      t.querySelectorAll("tspan").forEach((sp) => {
        if (skip.has(sp)) return;
        sp.style.fill = "";
        sp.removeAttribute("fill");
      });
    });
  }

  /** Attach click handlers to the interactive artwork elements. */
  _wireSvg(svg) {
    const onClick = (id, handler) => {
      const el = svg.querySelector(`#${id}`);
      if (!el) return;
      el.style.cursor = "pointer";
      el.addEventListener("click", handler);
    };
    onClick("charger_toggle_charging_button", () => this._toggleCharging());
    onClick("charger_timer_edit", () => this._openDialog("timer"));
    onClick("charger_mode_edit", () => this._openDialog("mode"));
    onClick("charger_current_limit_edit", () => this._openDialog("current"));
  }

  _toggleCharging() {
    const deviceId = this._resolveDeviceId();
    if (!deviceId) return;
    const entities = this._resolveEntities(deviceId);
    const state = this._stateOf(entities.charger_state) || "unknown";
    if (DISABLED_STATES.includes(state)) return;
    this._callService(ACTIVE_STATES.includes(state) ? "stop_charging" : "start_charging");
    // Blink the pressed indicator until the charger state change acknowledges
    // the command (or a timeout gives up so a lost command cannot blink forever).
    this._pendingToggle = state;
    if (this._pendingToggleTimeout) clearTimeout(this._pendingToggleTimeout);
    this._pendingToggleTimeout = setTimeout(() => {
      this._pendingToggle = null;
      this._pendingToggleTimeout = null;
      this._applyToSvg();
    }, 15000);
    this._applyToSvg();
  }

  _openDialog(type) {
    const deviceId = this._resolveDeviceId();
    if (!deviceId) return;
    const entities = this._resolveEntities(deviceId);
    const dialog = { type, error: null };
    if (type === "timer") {
      dialog.start = this._fmtTime(this._stateOf(entities.timer_start)) || "";
      dialog.end = this._fmtTime(this._stateOf(entities.timer_end)) || "";
    } else if (type === "current") {
      // The number entity (max_current_control) carries the configured min/max;
      // the max_current sensor only mirrors what the charger reports.
      const stateObj = entities.max_current_control
        ? this.hass?.states?.[entities.max_current_control]
        : null;
      dialog.min = Number(stateObj?.attributes?.min ?? 6);
      dialog.max = Number(stateObj?.attributes?.max ?? 32);
      dialog.value = this._isNumeric(this._stateOf(entities.max_current_control))
        ? String(Math.round(Number(this._stateOf(entities.max_current_control))))
        : "";
    }
    this._dialog = dialog;
  }

  _closeDialog() {
    this._dialog = null;
  }

  _parseTime(value) {
    const m = TIME_RE.exec(String(value || "").trim());
    if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return null;
    return `${m[1].padStart(2, "0")}:${m[2]}:00`;
  }

  _applyTimer() {
    const d = this._dialog;
    const texts = this._dialogLabels();
    const start = this._parseTime(d.start);
    if (!start) {
      d.error = texts.invalid_time;
      this.requestUpdate();
      return;
    }
    const data = { start_time: start };
    const end = this._parseTime(d.end);
    if (end) data.end_time = end;
    this._callService("set_timer", data);
    this._closeDialog();
  }

  _resetTimer() {
    this._callService("reset_timer");
    this._closeDialog();
  }

  _applyCurrent() {
    const d = this._dialog;
    const texts = this._dialogLabels();
    const value = Number(d.value);
    if (!d.value || isNaN(value) || value < d.min || value > d.max) {
      d.error = texts.out_of_range.replace("{min}", d.min).replace("{max}", d.max);
      this.requestUpdate();
      return;
    }
    this._callService("set_max_current", { max_current: value });
    this._closeDialog();
  }

  _applyToSvg() {
    const svg = this._svgRoot;
    if (!svg) return;

    const deviceId = this._resolveDeviceId();
    const entities = this._resolveEntities(deviceId);
    const state = this._stateOf(entities.charger_state) || "unknown";
    const knownState = state !== "unknown" && state !== "unavailable";

    // Set text on the first tspan when present: Inkscape often carries the
    // x/y positioning on the tspan, and replacing the text node's content
    // would drop it.
    const set = (id, value) => {
      const el = svg.querySelector(`#${id}`);
      if (!el) return;
      const tspan = el.querySelector("tspan");
      (tspan || el).textContent = value;
    };

    // Localize the drawn labels when HA runs in Finnish (EN matches artwork).
    if (this._str(false, true)) {
      const labels = this._labels();
      set("charger_power_label", labels.power);
      set("charger_current_limit_label", labels.current_limit);
      set("charger_energy_label", labels.energy);
      set("charger_state_label", labels.state);
      set("charger_timer_mode_label", labels.mode);
      set("charger_timer_start_label", labels.timer_start);
      set("charger_timer_end_label", labels.timer_end);
      set("charger_state_label-2", labels.emergency_off);
      set("charger_state_label-2-6", labels.ground_leakage);
    }

    // Inkscape re-saves stale x positions on tspans; the text element's x is
    // authoritative. Snap them on every render so artwork re-saves cannot
    // shift the value texts.
    for (const t of svg.querySelectorAll("text[id^='charger_']")) {
      const tspan = t.querySelector("tspan");
      const x = parseFloat(t.getAttribute("x"));
      if (tspan && x) tspan.setAttribute("x", x);
    }

    // Text elements.
    set(
      "charger_state_text",
      knownState ? this._localizeEntityText("sensor.charger_state", state) : "--"
    );

    const power = this._stateOf(entities.power);
    set("charger_power_text", this._isNumeric(power) ? `${Number(power).toFixed(2)} kW` : "--");

    const maxCurrent = this._stateOf(entities.max_current);
    set("charger_current_limit_text", this._isNumeric(maxCurrent) ? `${Number(maxCurrent)} A` : "--");

    const energy = this._stateOf(entities.total_kwh);
    set("charger_energy_text", this._isNumeric(energy) ? `${Number(energy).toFixed(1)} kWh` : "--");

    const mode = this._stateOf(entities.charging_mode);
    set(
      "charger_mode_text",
      mode && mode !== "unknown" && mode !== "unavailable"
        ? this._localizeEntityText("select.charging_mode", mode)
        : "--"
    );
    this._fitModeText(svg);

    set("charger_timer_start_text", this._fmtTime(this._stateOf(entities.timer_start)) || "--");
    set("charger_timer_end_text", this._fmtTime(this._stateOf(entities.timer_end)) || "--");

    // Visual state machine: one overlay, one button layer, plug and button enablement.
    const visual = CHARGER_VISUAL_STATES[state] || {
      plug: false,
      indicator: "unplugged",
      enabled: false,
      overlay: null,
    };

    // Overlays: hide all, show and animate the one for this state.
    const overlayIds = {
      unplugged: "#charger_state_unplugged",
      idle: "#charger_state_idle",
      charging: "#charger_state_charging",
      error: "#charger_state_error",
    };
    for (const [name, id] of Object.entries(overlayIds)) {
      const el = svg.querySelector(id);
      if (!el) continue;
      const active = visual.overlay === name;
      el.style.display = active ? "" : "none";
      el.classList.toggle("bw-blink", active && name === "unplugged");
      el.classList.toggle("bw-charge-fade", active && name === "charging");
      el.querySelector("#idle_blocks1")?.classList.toggle("bw-travel", active && name === "idle");
      el.querySelector("#charger_state_charging_blocks1")?.classList.toggle("bw-charge-up", active && name === "charging");
      el.querySelector("#charger_state_charging_blocks2")?.classList.toggle("bw-charge-down", active && name === "charging");
    }

    // EV plug is drawn only while the cable is unplugged.
    const evPlug = svg.querySelector("#charger_plug");
    if (evPlug) evPlug.style.display = visual.plug ? "" : "none";

    // Toggle button indicators: exactly one layer visible.
    // A changed state acknowledges the pressed command; stop the blink.
    if (this._pendingToggle != null && state !== this._pendingToggle) {
      if (this._pendingToggleTimeout) clearTimeout(this._pendingToggleTimeout);
      this._pendingToggle = null;
      this._pendingToggleTimeout = null;
    }
    const blinkPressed = this._pendingToggle != null;
    const onIndicator = svg.querySelector("#charger_charging_on_indicator");
    const offIndicator = svg.querySelector("#charger_charging_off_indicator");
    const unplugIndicator = svg.querySelector("#charger_charging_unplugged_indicator");
    if (onIndicator) {
      onIndicator.style.display = visual.indicator === "on" ? "" : "none";
      onIndicator.classList.toggle("bw-toggle-feedback", blinkPressed);
    }
    if (offIndicator) {
      offIndicator.style.display = visual.indicator === "off" ? "" : "none";
      offIndicator.classList.toggle("bw-toggle-feedback", blinkPressed);
    }
    if (unplugIndicator) unplugIndicator.style.display = visual.indicator === "unplugged" ? "" : "none";
    const toggleBtn = svg.querySelector("#charger_toggle_charging_button");
    if (toggleBtn) toggleBtn.style.cursor = visual.enabled ? "pointer" : "default";

    // Fault warnings: visible only while the matching fault binary sensor is on.
    const showWarning = (id, entityId) => {
      const group = svg.querySelector(`#${id}`);
      if (group) group.style.display = this._stateOf(entityId) === "on" ? "" : "none";
    };
    showWarning("charger_emergency_off", entities.emergency_stop_fault);
    showWarning("charger_ground_leakage", entities.leakage_fault);
  }

  // Keep the mode value between its column and the edit icon. Compression is
  // done with textLength (glyph/spacing squeeze) instead of font shrinking so
  // the text stays readable whatever font the browser falls back to.
  _fitModeText(svg) {
    const text = svg.querySelector("#charger_mode_text");
    const tspan = text?.querySelector("tspan");
    const icon = svg.querySelector("#charger_mode_edit");
    if (!text || !tspan || !icon) return;
    text.removeAttribute("textLength");
    text.removeAttribute("lengthAdjust");
    const textRect = text.getBoundingClientRect();
    const iconRect = icon.getBoundingClientRect();
    // Not laid out yet (e.g. mid-insert): leave the artwork size alone.
    if (!textRect.width || !iconRect.width) return;
    const limit = iconRect.left - 2; // screen px gap kept in front of the icon
    if (textRect.right <= limit) return;
    const natural = text.getComputedTextLength(); // user units
    if (!natural) return;
    const available = (limit - textRect.left) / (textRect.width / natural);
    text.setAttribute("textLength", String(available));
    text.setAttribute("lengthAdjust", "spacingAndGlyphs");
  }

  _callService(service, data = {}) {
    const deviceId = this._resolveDeviceId();
    if (!deviceId) return;
    this.hass.callService(DOMAIN, service, { device_id: deviceId, ...data });
  }

  _selectOptions(entityId, translationKey) {
    const stateObj = entityId ? this.hass?.states?.[entityId] : null;
    if (!stateObj) return null;
    return {
      options: stateObj.attributes.options || [],
      value: stateObj.state,
      key: translationKey,
    };
  }

  _renderTimerDialog(texts) {
    const d = this._dialog;
    return html`
      <h3>${texts.timer_title}</h3>
      <div class="bw-field">
        <label>${texts.start_time}</label>
        <input
          type="time"
          .value=${d.start}
          @input=${(e) => { d.start = e.target.value; }}
        />
      </div>
      <div class="bw-field">
        <label>${texts.end_time}</label>
        <input
          type="time"
          .value=${d.end}
          @input=${(e) => { d.end = e.target.value; }}
        />
      </div>
      ${d.error ? html`<div class="bw-error">${d.error}</div>` : ""}
      <div class="bw-actions">
        <button class="bw-secondary" @click=${() => this._resetTimer()}>${texts.reset}</button>
        <button class="bw-secondary" @click=${() => this._closeDialog()}>${texts.cancel}</button>
        <button @click=${() => this._applyTimer()}>${texts.set}</button>
      </div>
    `;
  }

  _renderModeDialog(texts) {
    const deviceId = this._resolveDeviceId();
    const entities = this._resolveEntities(deviceId);
    const charging = this._selectOptions(entities.charging_mode, "charging_mode");
    const dlb = this._selectOptions(entities.dlb_mode, "dlb_mode");
    const renderSelect = (entityId, sel) => html`
      <select
        @change=${(e) =>
          this.hass.callService("select", "select_option", {
            entity_id: entityId,
            option: e.target.value,
          })}
      >
        ${sel.options.map(
          (opt) => html`
            <option value=${opt} ?selected=${opt === sel.value}>
              ${this._localizeEntityText(`select.${sel.key}`, opt)}
            </option>
          `
        )}
      </select>
    `;
    return html`
      <h3>${texts.mode_title}</h3>
      ${charging
        ? html`<div class="bw-field">${renderSelect(entities.charging_mode, charging)}</div>`
        : ""}
      ${dlb
        ? html`
            <div class="bw-field">
              <label>${texts.dlb_title}</label>
              ${renderSelect(entities.dlb_mode, dlb)}
            </div>
          `
        : ""}
      <div class="bw-actions">
        <button @click=${() => this._closeDialog()}>${texts.close}</button>
      </div>
    `;
  }

  _renderCurrentDialog(texts) {
    const d = this._dialog;
    return html`
      <h3>${texts.current_title}</h3>
      <div class="bw-field">
        <label>${texts.current}</label>
        <input
          type="number"
          min=${d.min}
          max=${d.max}
          .value=${d.value}
          @input=${(e) => { d.value = e.target.value; }}
        />
      </div>
      ${d.error ? html`<div class="bw-error">${d.error}</div>` : ""}
      <div class="bw-actions">
        <button class="bw-secondary" @click=${() => this._closeDialog()}>${texts.cancel}</button>
        <button @click=${() => this._applyCurrent()}>${texts.set}</button>
      </div>
    `;
  }

  _renderDialog() {
    const texts = this._dialogLabels();
    let body;
    if (this._dialog.type === "timer") body = this._renderTimerDialog(texts);
    else if (this._dialog.type === "mode") body = this._renderModeDialog(texts);
    else body = this._renderCurrentDialog(texts);
    return html`
      <div class="bw-backdrop" @click=${() => this._closeDialog()}>
        <div class="bw-dialog" @click=${(e) => e.stopPropagation()}>
          ${body}
        </div>
      </div>
    `;
  }

  render() {
    const deviceId = this._resolveDeviceId();
    return html`
      <ha-card>
        <div class="bw-header">${this._deviceName(deviceId)}</div>
        <div class="bw-svg-wrap"></div>
        ${this._dialog ? this._renderDialog() : ""}
      </ha-card>
    `;
  }
}

customElements.define("beny-wifi-card", BenyWifiCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "beny-wifi-card",
  name: "Beny WiFi Charger",
  description: "Charger card for the Beny WiFi integration: interactive SVG artwork with live status.",
  preview: true,
});
