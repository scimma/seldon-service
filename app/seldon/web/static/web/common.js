/*
 * Shared helpers for the team pages.
 *
 * Every page reads the service's own JSON API under /api/v0/ and builds its
 * content with DOM calls (never innerHTML), so text from the API is always
 * shown as text. Rubin identifiers arrive as decimal strings and stay
 * strings: they exceed what a JavaScript number holds exactly.
 */
"use strict";

const seldon = (() => {
  const API = "/api/v0/";

  /**
   * Fetch an API path.
   *
   * @param {string} path - Path below /api/v0/.
   * @param {Object<string, string|number>} [params] - Query parameters.
   * @returns {Promise<{ok: boolean, status: number, body: ?Object, message: string}>}
   *   The outcome; on failure, message is a plain sentence to show.
   */
  async function fetchApi(path, params) {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      query.set(key, String(value));
    }
    const url = API + path + (query.toString() ? "?" + query.toString() : "");
    let response;
    try {
      response = await fetch(url, { headers: { Accept: "application/json" } });
    } catch (err) {
      return { ok: false, status: 0, body: null, message: "The service could not be reached. Try again later." };
    }
    let body = null;
    try {
      body = await response.json();
    } catch (err) {
      body = null;
    }
    if (response.ok && body) {
      return { ok: true, status: response.status, body: body, message: "" };
    }
    const detail = body && body.error && body.error.message ? " " + body.error.message : "";
    return {
      ok: false,
      status: response.status,
      body: body,
      message: "The API returned an error (HTTP " + response.status + ")." + detail,
    };
  }

  /**
   * Build an element.
   *
   * @param {string} tag - The tag name.
   * @param {Object<string, *>} [attrs] - Attributes; "text" sets textContent,
   *   "class" sets className, a function value is added as an event listener.
   * @param {Array<Node|string|null>} [children] - Children; strings become text.
   * @returns {HTMLElement} The element.
   */
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "text") node.textContent = String(value);
      else if (key === "class") node.className = value;
      else if (typeof value === "function") node.addEventListener(key, value);
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children || []) {
      if (child === null || child === undefined) continue;
      node.append(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }

  /**
   * Replace a container's content with one plain message.
   *
   * @param {HTMLElement} container - Where to show it.
   * @param {string} text - The message.
   * @param {boolean} [isError] - Whether it reports an error.
   */
  function message(container, text, isError) {
    container.replaceChildren(
      el("p", { class: isError ? "message error" : "message", role: isError ? "alert" : null, text: text })
    );
  }

  /**
   * Format a number for a table cell.
   *
   * @param {?number} value - The value.
   * @param {number} [digits] - Significant digits (default 4).
   * @returns {string} The text, or "-" for no value.
   */
  function num(value, digits) {
    if (value === null || value === undefined) return "-";
    if (Number.isInteger(value)) return String(value);
    return String(Number(Number(value).toPrecision(digits || 4)));
  }

  /**
   * Format an ISO 8601 UTC time compactly.
   *
   * @param {?string} iso - The time.
   * @returns {string} "YYYY-MM-DD HH:MM:SS UTC", or "-".
   */
  function utc(iso) {
    if (!iso) return "-";
    return iso.replace("T", " ").replace(/\.\d+/, "").replace(/\+00:00$/, "") + " UTC";
  }

  /**
   * Build a table.
   *
   * @param {Array<string>} headers - Column headers.
   * @param {Array<Array<Node|string>>} rows - Cells.
   * @param {string} [caption] - A caption.
   * @returns {HTMLTableElement} The table.
   */
  function table(headers, rows, caption) {
    return el("table", {}, [
      caption ? el("caption", { text: caption }) : null,
      el("thead", {}, [el("tr", {}, headers.map((h) => el("th", { scope: "col", text: h })))]),
      el("tbody", {}, rows.map((cells) => el("tr", {}, cells.map((c) => el("td", {}, [c]))))),
    ]);
  }

  /**
   * Fill a pager with previous and next controls for a limit/offset list.
   *
   * @param {HTMLElement} container - The pager element.
   * @param {{limit: number, offset: number, total: number}} page - The page.
   * @param {function(number): void} go - Called with the new offset.
   */
  function pager(container, page, go) {
    container.replaceChildren();
    if (page.total <= page.limit && page.offset === 0) return;
    const first = page.total === 0 ? 0 : page.offset + 1;
    const last = Math.min(page.offset + page.limit, page.total);
    container.append(
      el("button", {
        type: "button",
        disabled: page.offset === 0,
        text: "Previous",
        click: () => go(Math.max(0, page.offset - page.limit)),
      }),
      el("span", { text: " " + first + "-" + last + " of " + page.total + " " }),
      el("button", {
        type: "button",
        disabled: page.offset + page.limit >= page.total,
        text: "Next",
        click: () => go(page.offset + page.limit),
      })
    );
  }

  /** Marker shapes per band, so bands differ by shape as well as color. */
  const BAND_STYLE = {
    u: { color: "#5e3c99", symbol: "triangle-down" },
    g: { color: "#1b9e77", symbol: "circle" },
    r: { color: "#d95f02", symbol: "square" },
    i: { color: "#7570b3", symbol: "diamond" },
    z: { color: "#a6761d", symbol: "triangle-up" },
    y: { color: "#666666", symbol: "star" },
  };

  /**
   * Give a band's color and marker shape.
   *
   * @param {string} band - The band.
   * @returns {{color: string, symbol: string}} Its style.
   */
  function bandStyle(band) {
    return BAND_STYLE[band] || { color: "#333333", symbol: "x" };
  }

  return { fetchApi, el, message, num, utc, table, pager, bandStyle };
})();
