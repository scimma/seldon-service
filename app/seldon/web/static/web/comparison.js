/*
 * Forecast versus later data: per band, a histogram of how far later
 * measurements fell from the most recent flux forecast before them, in
 * units of the forecast's uncertainty, above a table of the measurements
 * with the largest absolute residual first. The sample note from the API
 * says which objects the sample can include. The comparison is computed
 * ahead of time: the page says when it was last updated, and while it is
 * first being built it says so instead of showing an empty comparison.
 */
"use strict";

(() => {
  const { fetchApi, el, message, num, utc, table, pager, bandStyle } = seldon;
  const PAGE_SIZE = 100;

  const status = document.getElementById("comparison");
  const note = document.getElementById("note");
  const histograms = document.getElementById("histograms");
  const rowsBox = document.getElementById("rows");
  const pagerBox = document.getElementById("pager");
  const definition = document.getElementById("definition");

  /**
   * Draw one band's histogram.
   *
   * @param {Object} histogram - The API's histogram for a band.
   */
  function drawHistogram(histogram) {
    const style = bandStyle(histogram.band);
    const box = el("div", { class: "histogram" });
    const figure = el("figure", {}, [
      box,
      el("figcaption", {
        text:
          "Band " + histogram.band + ": " + histogram.count + " measurement" + (histogram.count === 1 ? "" : "s") +
          "; " + histogram.below + " below and " + histogram.above + " above the plotted range.",
      }),
    ]);
    histograms.append(figure);
    Plotly.newPlot(
      box,
      [
        {
          type: "bar",
          x: histogram.bins.map((b) => (b.low + b.high) / 2),
          y: histogram.bins.map((b) => b.count),
          width: histogram.bins.map(() => histogram.bin_width),
          marker: { color: style.color, line: { color: "#ffffff", width: 1 } },
          customdata: histogram.bins.map((b) => [b.low, b.high]),
          hovertemplate: "%{customdata[0]} to %{customdata[1]}: %{y}<extra>band " + histogram.band + "</extra>",
        },
      ],
      {
        title: { text: "Band " + histogram.band },
        margin: { t: 40, r: 10, b: 50, l: 50 },
        bargap: 0,
        xaxis: { title: { text: "(observed - forecast) / forecast uncertainty" }, zeroline: true },
        yaxis: { title: { text: "Measurements" } },
        height: 300,
      },
      { responsive: true, displayModeBar: false }
    );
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
      histograms.replaceChildren();
      body.histograms.forEach(drawHistogram);
    }
    drawRows(body);
    pager(pagerBox, body, (next) => show(next, false));
  }

  show(0, true);
})();
