/*
 * Forecast versus later data. With two compared models the page leads with
 * one head-to-head table (a row per band: how often each model's forecast
 * was closer to later measurements, and the median difference in absolute
 * error), then a row per band holding each model's histogram of residuals
 * side by side, older then newer, on a shared y-axis, with that model's
 * summary figures. With one model it shows that model's histograms and says
 * head-to-head figures need a second flux deployment. A table of the
 * measurements, largest absolute residual first, follows. The comparison is
 * computed ahead of time: the page says when it was last updated, and while
 * it is first being built it says so instead of showing an empty comparison.
 */
"use strict";

(() => {
  const { fetchApi, el, message, num, utc, table, pager, bandStyle } = seldon;
  const PAGE_SIZE = 100;

  const status = document.getElementById("comparison");
  const note = document.getElementById("note");
  const headBox = document.getElementById("head-to-head");
  const histograms = document.getElementById("histograms");
  const rowsBox = document.getElementById("rows");
  const pagerBox = document.getElementById("pager");
  const definition = document.getElementById("definition");

  /**
   * Describe a bin's edges, where an open edge is null.
   *
   * @param {?Object} bin - The bin's low and high edges.
   * @returns {string} The range in words.
   */
  function binText(bin) {
    if (!bin) return "-";
    if (bin.low === null) return "below " + bin.high;
    if (bin.high === null) return bin.low + " or above";
    return bin.low + " to " + bin.high;
  }

  /**
   * Draw one model's histogram for one band into a container.
   *
   * @param {Element} container - Where the figure goes.
   * @param {Object} model - The model the histogram belongs to.
   * @param {?Object} histogram - The model's histogram for the band, if any.
   * @param {string} band - The band.
   * @param {number} yMax - The upper end of the shared y-axis.
   * @param {number[]} xRange - The plotted residual range.
   * @param {boolean} paired - Whether two models are compared.
   */
  function drawHistogram(container, model, histogram, band, yMax, xRange, paired) {
    const style = bandStyle(band);
    const box = el("div", { class: "histogram" });
    const count = histogram ? histogram.count : 0;
    const lines = [
      count + " measurement" + (count === 1 ? "" : "s") + (paired ? " in the shared set" : ""),
    ];
    if (histogram) {
      lines.push(histogram.below + " below and " + histogram.above + " above the plotted range");
      lines.push("Within one sigma: " + (histogram.within_one_sigma === null ? "-" : num(100 * histogram.within_one_sigma, 3) + "%"));
      lines.push("Median residual: " + binText(histogram.median_bin));
    }
    const figure = el("figure", {}, [box, el("figcaption", { text: lines.join("; ") + "." })]);
    container.append(figure);
    const bins = histogram ? histogram.bins : [];
    Plotly.newPlot(
      box,
      [
        {
          type: "bar",
          x: bins.map((b) => (b.low + b.high) / 2),
          y: bins.map((b) => b.count),
          width: bins.map(() => histogram.bin_width),
          marker: { color: style.color, line: { color: "#ffffff", width: 1 } },
          customdata: bins.map((b) => [b.low, b.high]),
          hovertemplate: "%{customdata[0]} to %{customdata[1]}: %{y}<extra>" + model.deployment + "</extra>",
        },
      ],
      {
        title: { text: "Band " + band + ": " + model.deployment },
        margin: { t: 40, r: 10, b: 50, l: 50 },
        bargap: 0,
        xaxis: { title: { text: "(observed - forecast) / forecast uncertainty" }, zeroline: true, range: xRange },
        yaxis: { title: { text: "Measurements" }, range: [0, Math.max(1, yMax)] },
        height: 300,
      },
      { responsive: true, displayModeBar: false }
    );
  }

  /**
   * Draw the head-to-head table.
   *
   * @param {Object} head - The API's head-to-head figures.
   * @param {string} unit - The flux unit.
   */
  function drawHeadToHead(head, unit) {
    const older = head.older.deployment;
    const newer = head.newer.deployment;
    if (head.bands.length === 0) {
      message(headBox, "No measurements both models forecast in these nights.");
      return;
    }
    headBox.replaceChildren(
      table(
        ["Band", "Shared measurements", newer + " closer", older + " closer", "Ties", "Median difference (" + unit + ")"],
        head.bands.map((b) =>
          b.shared === 0
            ? [b.band, "0", el("span", { class: "subtle", text: "No shared measurements in this band." }), "", "", ""]
            : [b.band, String(b.shared), String(b.newer_closer), String(b.older_closer), String(b.ties), num(b.median_difference, 3)]
        ),
        "Head to head on the measurements both models forecast from the same detection"
      ),
      el("p", {
        class: "subtle",
        text:
          "The closer forecast is the one with the smaller absolute error. The median difference is " +
          newer + "'s absolute error minus " + older + "'s, so a negative value means " + newer + " was closer.",
      })
    );
  }

  /**
   * Draw every band's row of histograms, one per model.
   *
   * @param {Object} body - The API's comparison.
   */
  function drawModels(body) {
    const paired = body.models.length === 2;
    const bands = [...new Set(body.models.flatMap((m) => m.histograms.map((h) => h.band)))].sort();
    histograms.replaceChildren();
    if (!paired) {
      histograms.append(el("p", { class: "subtle", text: "Head-to-head figures need a second flux deployment." }));
    } else {
      histograms.append(
        el("p", {
          class: "subtle",
          text: body.models
            .map((m) => m.deployment + ": " + m.shared + " shared, " + m.outside_shared + " outside the shared set")
            .join("; ") + ".",
        })
      );
    }
    bands.forEach((band) => {
      const found = body.models.map((m) => m.histograms.find((h) => h.band === band) || null);
      const yMax = Math.max(0, ...found.flatMap((h) => (h ? h.bins.map((b) => b.count) : [0])));
      const bins = found.find((h) => h).bins;
      const xRange = [bins[0].low, bins[bins.length - 1].high];
      const row = el("div", { class: "histogram-row" });
      histograms.append(row);
      body.models.forEach((model, index) => drawHistogram(row, model, found[index], band, yMax, xRange, paired));
    });
  }

  /**
   * Draw one page of comparison rows.
   *
   * @param {Object} body - The API's comparison.
   */
  function drawRows(body) {
    if (body.rows.length === 0) {
      message(rowsBox, "No rows on this page.");
      return;
    }
    const unit = " " + body.flux_unit;
    rowsBox.replaceChildren(
      table(
        ["Object", "Band", "Observed", "Observed flux", "Forecast flux", "Residual", "Deployment", "Head", "Forecast detection"],
        body.rows.map((r) => [
          el("a", { href: "/objects/" + encodeURIComponent(r.dia_object_id), text: r.dia_object_id }),
          r.band,
          utc(r.observed_utc),
          num(r.observed_flux) + " ± " + num(r.observed_flux_err, 3) + unit,
          num(r.forecast_flux) + " ± " + num(r.forecast_flux_err, 3) + unit,
          num(r.residual, 3),
          r.deployment,
          r.head,
          r.forecast_dia_source_id,
        ]),
        "Measurements, largest absolute residual first"
      )
    );
  }

  /**
   * Show the comparison with one page of rows.
   *
   * @param {number} offset - How many rows to skip.
   * @param {boolean} first - Whether this is the first load (draws the
   *   histograms, which do not change with the page).
   */
  async function show(offset, first) {
    if (first) message(status, "Loading...");
    else message(rowsBox, "Loading...");
    const found = await fetchApi("comparison", { limit: PAGE_SIZE, offset: offset });
    if (!found.ok) {
      message(first ? status : rowsBox, found.message, true);
      return;
    }
    const body = found.body;
    if (first) {
      note.textContent = body.note;
      note.hidden = false;
      definition.querySelector("p").textContent = body.definition;
      definition.hidden = false;
      const lines = [
        el("p", {
          class: "subtle",
          text: "Forecasts for detections observed on the nights " + body.from_night + " to " + body.to_night + ".",
        }),
      ];
      if (body.updated_at) {
        lines.push(el("p", { class: "subtle", text: "Last updated " + utc(body.updated_at) + "." }));
      }
      status.replaceChildren(...lines);
      if (body.building) {
        message(rowsBox, "The comparison is still being built; check back in a few minutes.");
        return;
      }
      if (body.total === 0) {
        message(rowsBox, "No later measurements to compare with a forecast in these nights.");
        return;
      }
      if (body.head_to_head) drawHeadToHead(body.head_to_head, body.flux_unit);
      drawModels(body);
    }
    drawRows(body);
    pager(pagerBox, body, (next) => show(next, false));
  }

  show(0, true);
})();
