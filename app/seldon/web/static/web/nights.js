/*
 * Nightly summary: per night, alerts taken in per broker, owed and missed
 * detections, and per deployment head the detections forecast, refused,
 * failed and still owed, with the median and 90th-percentile time from
 * alert publication to a stored forecast. Each night links to its own
 * page, which shows the same figures from the single-night API call.
 * A background job stores each night's figures; a night it has not stored
 * yet shows its alerts and "Pending", and the page says when the stored
 * figures were last confirmed up to date.
 */
"use strict";

(() => {
  const { fetchApi, el, message, num, utc } = seldon;

  const status = document.getElementById("nights");
  const definition = document.getElementById("definition");
  const oneNight = status.dataset.night;

  /**
   * Join a night's head counts and latencies by deployment head.
   *
   * @param {Object} night - One night from the API.
   * @returns {Array<Object>} One entry per deployment head.
   */
  function headsOf(night) {
    const found = new Map();
    const entry = (h) => {
      const key = h.package_name + " " + h.package_version + " " + h.head;
      if (!found.has(key)) found.set(key, { label: key, counts: null, latency: null });
      return found.get(key);
    };
    for (const h of night.heads) entry(h).counts = h;
    for (const l of night.latency) entry(l).latency = l;
    return Array.from(found.values());
  }

  /**
   * Make a night's name and alert-count cells.
   *
   * @param {Object} night - One night from the API.
   * @param {Array<string>} brokers - The broker columns, in order.
   * @param {number} span - How many rows the cells span.
   * @returns {Array<Element>} The cells.
   */
  function alertCells(night, brokers, span) {
    return [
      el("th", { scope: "row", rowspan: span }, [
        oneNight ? night.night : el("a", { href: "/nights/" + encodeURIComponent(night.night), text: night.night }),
      ]),
      ...brokers.map((b) => el("td", { rowspan: span, text: num(night.alerts.brokers[b] || 0) })),
      el("td", { rowspan: span, text: num(night.alerts.all) }),
    ];
  }

  /**
   * Draw the nights as one table, a row group per night.
   *
   * @param {Array<Object>} nights - Nights from the API, any order.
   */
  function drawNights(nights) {
    const brokers = Array.from(new Set(nights.flatMap((n) => Object.keys(n.alerts.brokers)))).sort();
    const headers = [
      "Night",
      ...brokers.map((b) => "Alerts: " + b),
      "Alerts: all",
      "Owed",
      "Missed",
      "Deployment head",
      "Forecast",
      "Refused",
      "Failed",
      "Still owed",
      "Latency median (min)",
      "Latency 90th pct (min)",
    ];
    const body = el("tbody");
    const ordered = nights.slice().sort((a, b) => b.night.localeCompare(a.night));
    for (const night of ordered) {
      if (night.pending) {
        body.append(
          el("tr", {}, [
            ...alertCells(night, brokers, 1),
            el("td", { colspan: 9, class: "subtle", text: "Pending: not summarized yet" }),
          ])
        );
        continue;
      }
      const heads = headsOf(night);
      const span = Math.max(1, heads.length);
      const nightCells = [
        ...alertCells(night, brokers, span),
        el("td", { rowspan: span, text: num(night.detections.owed) }),
        el("td", { rowspan: span, text: num(night.detections.missed) }),
      ];
      const headCells = (h) => {
        const c = h.counts;
        const l = h.latency;
        return [
          el("td", { text: h.label }),
          el("td", { text: c ? num(c.products) : "-" }),
          el("td", { text: c ? num(c.refusals) : "-" }),
          el("td", { text: c ? num(c.failures) : "-" }),
          el("td", { text: c ? num(c.due) : "-" }),
          el("td", { text: l ? num(l.median_minutes, 3) : "-" }),
          el("td", { text: l ? num(l.p90_minutes, 3) : "-" }),
        ];
      };
      if (heads.length === 0) {
        body.append(el("tr", {}, [...nightCells, el("td", { colspan: 7, class: "subtle", text: "No forecasts due" })]));
        continue;
      }
      heads.forEach((h, i) => body.append(el("tr", {}, [...(i === 0 ? nightCells : []), ...headCells(h)])));
    }
    status.replaceChildren(
      el("table", { class: "nights" }, [
        el("thead", {}, [el("tr", {}, headers.map((h) => el("th", { scope: "col", text: h })))]),
        body,
      ])
    );
  }

  (async () => {
    const found = await fetchApi(oneNight ? "nights/" + encodeURIComponent(oneNight) : "nights");
    if (!found.ok) {
      message(status, found.message, true);
      return;
    }
    const nights = oneNight ? [found.body] : found.body.nights;
    definition.querySelector("p").textContent = found.body.definition;
    definition.append(
      el("p", {
        class: "subtle",
        text: found.body.checked_at
          ? "Summaries checked " + utc(found.body.checked_at) + "."
          : "Summaries are still being built; check back in a few minutes.",
      })
    );
    definition.hidden = false;
    const quiet = nights.every((n) =>
        !n.pending && n.alerts.all === 0 && n.detections.owed === 0 && n.detections.missed === 0 && n.heads.length === 0 && n.latency.length === 0);
    if (quiet) {
      message(status, oneNight ? "No alerts or forecasts on this night." : "No alerts or forecasts in these nights.");
      return;
    }
    drawNights(nights);
  })();
})();
