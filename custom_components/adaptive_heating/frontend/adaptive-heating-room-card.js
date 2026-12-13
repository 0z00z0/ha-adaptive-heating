// The dashboard card: the app's own tile for one room, framed through the app's ingress the way Home
// Assistant's app panel opens it (frontend src/data/hassio/ingress.ts, src/panels/app/ha-panel-app.ts).

const TYPE = "adaptive-heating-room-card";
const KEEP_ALIVE_MS = 60000;

const LABELS = {
  area: "Room",
  hours_back: "Hours back",
  hours_ahead: "Hours ahead",
  setpoints: "Set-points",
  layout: "Header",
};

// Only what the card sets reaches the page, which holds its own defaults and limits.
function pageQuery(config, theme) {
  const query = new URLSearchParams({ theme });
  for (const key of ["hours_back", "hours_ahead", "layout"]) {
    if (config[key] !== undefined && config[key] !== null && config[key] !== "") {
      query.set(key, String(config[key]));
    }
  }
  if (config.setpoints === true) {
    query.set("setpoints", "true");
  }
  return query.toString();
}

// One session for every card on the page, as the panel keeps one per app.
let shared = null;
let keepAlive = null;
let latestHass = null;

function setCookie(session) {
  document.cookie = `ingress_session=${session};path=/api/hassio_ingress/;SameSite=Strict${
    location.protocol === "https:" ? ";Secure" : ""
  }`;
}

async function createSession(hass, slug) {
  const answer = await hass.callWS({ type: "supervisor/ingress/session", slug });
  setCookie(answer.session);
  return answer.session;
}

async function openApp(hass) {
  const { slug } = await hass.callWS({ type: "adaptive_heating/app" });
  if (!slug) {
    return { said: "App not installed" };
  }
  const info = await hass.callWS({ type: "supervisor/ingress/info", slug });
  if (info.state !== "started" || !info.ingress_url) {
    return { said: "App not running" };
  }
  return { slug, url: info.ingress_url, session: await createSession(hass, slug) };
}

function theApp(hass) {
  latestHass = hass;
  if (!shared) {
    shared = openApp(hass).catch(() => ({ said: "App cannot be opened" }));
    shared.then((app) => {
      // Only an open app is kept; anything else is asked again at the next beat.
      if (!app.session) {
        shared = null;
      }
    });
  }
  if (!keepAlive) {
    keepAlive = setInterval(refresh, KEEP_ALIVE_MS);
    document.addEventListener("visibilitychange", () => !document.hidden && refresh());
  }
  return shared;
}

async function refresh() {
  if (!shared || !latestHass) {
    window.dispatchEvent(new Event(`${TYPE}-retry`));
    return;
  }
  const app = await shared;
  if (!app.session) {
    return;
  }
  try {
    await latestHass.callWS({ type: "supervisor/ingress/validate_session", session: app.session });
  } catch (_expired) {
    try {
      app.session = await createSession(latestHass, app.slug);
    } catch (_failed) {
      shared = null;
      window.dispatchEvent(new Event(`${TYPE}-retry`));
    }
  }
}

function roomsAreas(hass) {
  return Object.values(hass.entities || {})
    .filter((entity) => entity.platform === "adaptive_heating" && entity.entity_id.startsWith("climate."))
    .map((entity) => entity.area_id || hass.devices?.[entity.device_id]?.area_id)
    .filter(Boolean);
}

class AdaptiveHeatingRoomCard extends HTMLElement {
  static getConfigForm() {
    return {
      schema: [
        {
          name: "area",
          required: true,
          selector: { area: { entity: { integration: "adaptive_heating", domain: "climate" } } },
        },
        { name: "hours_back", selector: { number: { min: 1, max: 72, step: 1, mode: "box" } } },
        { name: "hours_ahead", selector: { number: { min: 1, max: 48, step: 1, mode: "box" } } },
        { name: "setpoints", selector: { boolean: {} } },
        {
          name: "layout",
          selector: {
            select: {
              mode: "dropdown",
              options: [
                { value: "one_line", label: "One line" },
                { value: "two_lines", label: "Two lines" },
              ],
            },
          },
        },
      ],
      computeLabel: (field) => LABELS[field.name] || field.name,
    };
  }

  static getStubConfig(hass) {
    return { area: roomsAreas(hass)[0] || "" };
  }

  constructor() {
    super();
    this._retry = () => this._hass && this._open();
    // The card page reports its height, which changes with what the tile shows.
    this._height = (event) => {
      if (this._frame && event.source === this._frame.contentWindow && event.data?.type === "adaptive-heating/height") {
        this._frame.style.height = `${event.data.height}px`;
      }
    };
    this.attachShadow({ mode: "open" }).innerHTML = `
      <style>
        ha-card { height: 100%; overflow: hidden; cursor: pointer; }
        iframe { display: block; width: 100%; height: 96px; border: 0; pointer-events: none; background: transparent; }
        p { margin: 0; padding: 16px; color: var(--secondary-text-color); }
      </style>
      <ha-card></ha-card>`;
    this._card = this.shadowRoot.querySelector("ha-card");
    this._card.addEventListener("click", () => this._press());
  }

  setConfig(config) {
    this._config = config || {};
    this._shown = null;
    if (this._hass) {
      this._open();
    }
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    latestHass = hass;
    if (first) {
      this._open();
    } else if (this._app?.url) {
      this._show();
    }
  }

  connectedCallback() {
    window.addEventListener(`${TYPE}-retry`, this._retry);
    window.addEventListener("message", this._height);
  }

  disconnectedCallback() {
    window.removeEventListener(`${TYPE}-retry`, this._retry);
    window.removeEventListener("message", this._height);
  }

  getCardSize() {
    return 4;
  }

  getGridOptions() {
    return { columns: 6, min_columns: 3 };
  }

  async _open() {
    if (!this._config?.area) {
      this._say("Pick a room");
      return;
    }
    this._app = await theApp(this._hass);
    if (this._app.said) {
      this._say(this._app.said);
    } else {
      this._show();
    }
  }

  _show() {
    // Also covers an _open() still waiting on the app while the area is cleared.
    if (!this._config?.area) {
      this._say("Pick a room");
      return;
    }
    const theme = this._hass.themes?.darkMode ? "dark" : "light";
    const src = `${this._app.url}room/${encodeURIComponent(this._config.area)}/card?${pageQuery(this._config, theme)}`;
    if (this._shown === src) {
      return;
    }
    this._shown = src;
    this._frame = document.createElement("iframe");
    this._frame.src = src;
    this._frame.tabIndex = -1;
    this._frame.title = "Adaptive Heating";
    this._card.replaceChildren(this._frame);
  }

  _say(words) {
    this._shown = null;
    this._frame = null;
    const line = document.createElement("p");
    line.textContent = words;
    this._card.replaceChildren(line);
  }

  _press() {
    if (!this._app?.slug || !this._config?.area) {
      return;
    }
    history.pushState(null, "", `/app/${this._app.slug}/room/${encodeURIComponent(this._config.area)}`);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
  }
}

if (!customElements.get(TYPE)) {
  customElements.define(TYPE, AdaptiveHeatingRoomCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TYPE,
    name: "Adaptive Heating room",
    description: "One room as the app shows it.",
  });
}
