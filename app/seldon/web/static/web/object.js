/*
 * Object page: the observed light curve per band with error bars, flux
 * forecasts overlaid (flux line and uncertainty band), and for the selected
 * forecasts their class probabilities, refusals, failures and caveats, each
 * labeled with the deployment and head that produced it.
 *
 * By default the most recent outcome of each deployment head is selected,
 * and its most recent flux forecast when a refusal or failure came later;
 * the list of forecasts by detection time toggles any other one on. The
 * object detail carries only those default flux forecasts' grids; any other
 * is fetched when its forecast is ticked, and kept for the visit.
 * Bands differ by marker shape and color; deployments by line dash.
 */
"use strict";

(() => {
  const { fetchApi, el, message, num, utc, table, bandStyle } = seldon;
  const DASHES = ["solid", "dash", "dot", "dashdot", "longdash", "longdashdot"];

  const status = document.getElementById("object");
  const plotBox = document.getElementById("plot");
  const selectedSection = document.getElementById("selected");
  const selectedList = document.getElementById("selected-list");
  const forecastSection = document.getElementById("forecasts");
  const forecastList = document.getElementById("forecast-list");
  const diaObjectId = status.dataset.diaObjectId;

  /**
   * Give a band's name from a forecast's band entry.
   *
   * @param {Array<string>|string} entry - A [survey, band] pair or a band.
   * @returns {string} The band.
   */
  function bandOf(entry) {
    return Array.isArray(entry) ? entry[entry.length - 1] : entry;
  }

  /**
   * Turn a #rrggbb color into rgba with an alpha.
   *
   * @param {string} hex - The color.
   * @param {number} alpha - The alpha.
   * @returns {string} The rgba() color.
   */
  function rgba(hex, alpha) {
    const n = parseInt(hex.slice(1), 16);
    return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + alpha + ")";
  }

  /**
   * Describe what an outcome is, in a few words.
   *
   * @param {Object} outcome - The outcome.
   * @returns {string} The description.
   */
  function outcomeKind(outcome) {
    if (outcome.kind === "refusal") return "Refused (" + outcome.code + ")";
    if (outcome.kind === "failure") return "Failed";
    if (outcome.has_flux_series) return "Flux forecast";
    if (outcome.probabilities) return "Class probabilities";
    return "Product (" + (outcome.output_kind || "unknown kind") + ")";
  }

  /**
   * Draw the light curve and the selected flux forecasts.
   *
   * @param {Object} detail - The object detail.
   * @param {Array<Object>} selected - Selected forecast entries.
   * @param {Object<string, string>} dashOf - Line dash per deployment label.
   */
  function drawPlot(detail, selected, dashOf) {
    const traces = [];
    const byBand = {};
    for (const point of detail.light_curve.points) {
      (byBand[point.band] = byBand[point.band] || []).push(point);
    }
    for (const [band, points] of Object.entries(byBand)) {
      const style = bandStyle(band);
      traces.push({
        type: "scatter",
        mode: "markers",
        name: "observed " + band,
        legendgroup: "observed",
        x: points.map((p) => p.observed_mjd),
        y: points.map((p) => p.flux),
        error_y: { type: "data", array: points.map((p) => p.flux_err), visible: true, color: style.color },
        marker: { color: style.color, symbol: style.symbol, size: 8 },
        hovertemplate: "%{x:.4f}<br>%{y:.4g} ± %{error_y.array:.3g} nJy<extra>observed " + band + "</extra>",
      });
    }
    for (const entry of selected) {
      const series = entry.outcome.flux_series;
      if (!series) continue;
      const label = entry.deployment + " " + entry.head + ", forecast from " + utc(entry.outcome.observed_utc);
      const bands = {};
      series.times.forEach((time, i) => {
        const band = bandOf(series.bands[i]);
        (bands[band] = bands[band] || []).push(i);
      });
      for (const [band, indexes] of Object.entries(bands)) {
        const style = bandStyle(band);
        const x = indexes.map((i) => series.times[i]);
        const flux = indexes.map((i) => series.flux[i]);
        const err = indexes.map((i) => series.flux_err[i]);
        traces.push({
          type: "scatter",
          mode: "lines",
          x: x,
          y: flux.map((f, k) => f + err[k]),
          line: { width: 0, color: style.color },
          showlegend: false,
          hoverinfo: "skip",
          legendgroup: entry.key + band,
        });
        traces.push({
          type: "scatter",
          mode: "lines",
          x: x,
          y: flux.map((f, k) => f - err[k]),
          fill: "tonexty",
          fillcolor: rgba(style.color, 0.15),
          line: { width: 0, color: style.color },
          showlegend: false,
          hoverinfo: "skip",
          legendgroup: entry.key + band,
        });
        traces.push({
          type: "scatter",
          mode: "lines+markers",
          name: label + ", " + band,
          legendgroup: entry.key + band,
          x: x,
          y: flux,
          line: { color: style.color, dash: dashOf[entry.deployment], width: 2 },
          marker: { color: style.color, symbol: style.symbol + "-open", size: 7 },
          customdata: err,
          hovertemplate: "%{x:.4f}<br>%{y:.4g} ± %{customdata:.3g} nJy<extra>" + label.replace(/</g, "&lt;") + ", " + band + "</extra>",
        });
      }
    }
    if (traces.length === 0) {
      plotBox.hidden = true;
      return;
    }
    plotBox.hidden = false;
    Plotly.react(
      plotBox,
      traces,
      {
        margin: { t: 20, r: 10, b: 50, l: 70 },
        xaxis: { title: { text: "Observation time (MJD, TAI)" }, exponentformat: "none" },
        yaxis: { title: { text: "Flux (" + detail.light_curve.flux_unit + ")" } },
        legend: { orientation: "h", y: -0.2 },
        hovermode: "closest",
      },
      { responsive: true, displaylogo: false }
    );
  }

  /**
   * Describe one selected outcome: its label, and its forecast, class
   * probabilities, refusal or failure, and caveats.
   *
   * @param {Object} entry - The forecast entry.
   * @returns {HTMLElement} The description.
   */
  function describe(entry) {
    const o = entry.outcome;
    const parts = [
      el("h3", { text: entry.deployment + " · " + entry.head }),
      el("p", {
        class: "subtle",
        text:
          "Detection " + o.dia_source_id + " observed " + utc(o.observed_utc) + " (night " + o.night +
          "); outcome stored " + utc(o.stored_at) + ".",
      }),
    ];
    if (o.kind === "refusal") {
      parts.push(el("p", { class: "refusal", text: "Refused: " + o.code + (o.message ? ". " + o.message : "") }));
    } else if (o.kind === "failure") {
      parts.push(el("p", { class: "refusal", text: "Failed: " + (o.reason || "no reason recorded") }));
    } else {
      if (o.has_flux_series) {
        if (entry.grid === "loaded") {
          const bands = Array.from(new Set(o.flux_series.bands.map(bandOf))).join(", ");
          parts.push(el("p", { text: "Flux forecast in bands " + bands + ", shown on the plot." }));
        } else if (entry.grid === "failed") {
          parts.push(
            el("p", {
              class: "message error",
              role: "alert",
              text: "The flux forecast could not be loaded. " + entry.error + " Untick it and tick it again to retry.",
            })
          );
        } else {
          parts.push(el("p", { class: "subtle", text: "Loading the flux forecast..." }));
        }
      }
      if (o.probabilities) {
        const ranked = Object.entries(o.probabilities).sort((a, b) => b[1] - a[1]);
        parts.push(
          table(
            ["Class", "Probability"],
            ranked.map(([name, p]) => [name === o.predicted_class ? el("strong", { text: name }) : name, num(p, 3)]),
            "Class probabilities"
          )
        );
      }
      if (!o.has_flux_series && !o.probabilities) {
        parts.push(el("p", { text: "Product of kind " + (o.output_kind || "unknown") + "." }));
      }
    }
    const caveats = o.caveat_details && o.caveat_details.length ? o.caveat_details : (o.caveats || []).map((c) => ({ code: c }));
    if (caveats.length) {
      parts.push(
        el("p", { text: "Caveats:" }),
        el(
          "ul",
          {},
          caveats.map((c) => el("li", { text: (c.code || "caveat") + (c.message ? ": " + c.message : "") }))
        )
      );
    }
    return el("article", { class: "outcome" }, parts);
  }

  /**
   * Render the page from the object detail.
   *
   * @param {Object} detail - The API's object detail.
   */
  function render(detail) {
    const entries = [];
    const dashOf = {};
    detail.series.forEach((series, s) => {
      if (!(series.deployment in dashOf)) {
        dashOf[series.deployment] = DASHES[Object.keys(dashOf).length % DASHES.length];
      }
      let lastFlux = -1;
      series.outcomes.forEach((outcome, k) => {
        if (outcome.has_flux_series) lastFlux = k;
      });
      series.outcomes.forEach((outcome, k) => {
        entries.push({
          key: s + ":" + k,
          deployment: series.deployment,
          packageName: series.package_name,
          packageVersion: series.package_version,
          head: series.head,
          outcome: outcome,
          // Whether the flux grid is here: "loaded", or "idle", "loading" or
          // "failed" for one the object detail did not carry. Each request
          // takes the next generation, so a reply to an earlier one is dropped.
          grid: outcome.flux_series ? "loaded" : "idle",
          generation: 0,
          error: "",
          // The newest outcome, and the newest flux forecast if a refusal or
          // failure came after it, so the plot still shows a forecast.
          latest: k === series.outcomes.length - 1 || k === lastFlux,
        });
      });
    });
    const selected = new Set(entries.filter((e) => e.latest).map((e) => e.key));

    const points = detail.light_curve.points;
    const bands = Array.from(new Set(points.map((p) => p.band)));
    if (points.length === 0 && entries.length === 0) {
      message(status, "This object has no measurements and no forecasts yet.");
      return;
    }
    status.replaceChildren(
      el("p", {
        class: "subtle",
        text:
          points.length + " measurement" + (points.length === 1 ? "" : "s") +
          (bands.length ? " in band" + (bands.length === 1 ? " " : "s ") + bands.join(", ") : "") +
          "; " + entries.length + " outcome" + (entries.length === 1 ? "" : "s") + " from " +
          detail.series.length + " deployment head" + (detail.series.length === 1 ? "" : "s") +
          ". Line dash marks the deployment: " +
          (Object.entries(dashOf).map(([d, dash]) => d + " " + dash).join(", ") || "none") + ".",
      })
    );

    /**
     * Fetch the flux grid of a selected forecast the object detail did not
     * carry, then redraw.
     *
     * @param {Object} entry - The forecast entry.
     */
    async function loadGrid(entry) {
      const generation = ++entry.generation;
      entry.grid = "loading";
      const found = await fetchApi(
        "objects/" + encodeURIComponent(diaObjectId) + "/forecasts/" + encodeURIComponent(entry.outcome.dia_source_id),
        { package_name: entry.packageName, package_version: entry.packageVersion, head: entry.head }
      );
      if (generation !== entry.generation) return;
      if (found.ok) {
        entry.outcome.flux_series = found.body.flux_series;
        entry.grid = "loaded";
      } else {
        entry.grid = "failed";
        entry.error = found.message;
      }
      update();
    }

    function update() {
      const chosen = entries.filter((e) => selected.has(e.key));
      for (const entry of chosen) {
        if (entry.outcome.has_flux_series && entry.grid === "idle") loadGrid(entry);
      }
      drawPlot(detail, chosen, dashOf);
      selectedSection.hidden = false;
      if (chosen.length === 0) {
        message(selectedList, "No forecast selected.");
      } else {
        selectedList.replaceChildren(...chosen.map(describe));
      }
    }

    forecastSection.hidden = false;
    if (entries.length === 0) {
      message(forecastList, "No forecast has been made for this object yet.");
    } else {
      const ordered = entries.slice().sort(
        (a, b) =>
          b.outcome.observed_mjd - a.outcome.observed_mjd ||
          (b.outcome.stored_at || "").localeCompare(a.outcome.stored_at || "")
      );
      forecastList.replaceChildren(
        table(
          ["Show", "Detection observed", "diaSourceId", "Deployment", "Head", "Outcome"],
          ordered.map((e) => [
            el("input", {
              type: "checkbox",
              checked: selected.has(e.key),
              "aria-label": "Show the " + e.deployment + " " + e.head + " outcome for detection " + e.outcome.dia_source_id,
              change: (event) => {
                if (event.target.checked) {
                  selected.add(e.key);
                } else {
                  selected.delete(e.key);
                  // Unticking drops a request still in flight and clears an
                  // error, so ticking again starts a fresh request.
                  if (e.grid === "loading" || e.grid === "failed") {
                    e.grid = "idle";
                    e.generation++;
                  }
                }
                update();
              },
            }),
            utc(e.outcome.observed_utc),
            e.outcome.dia_source_id,
            e.deployment,
            e.head,
            outcomeKind(e.outcome),
          ])
        )
      );
    }
    update();
  }

  (async () => {
    const found = await fetchApi("objects/" + encodeURIComponent(diaObjectId));
    if (!found.ok) {
      message(status, found.status === 404 ? "No such object." : found.message, found.status !== 404);
      return;
    }
    render(found.body);
  })();
})();
