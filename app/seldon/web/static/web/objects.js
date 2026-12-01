/*
 * Object list: objects with a settled outcome in the last 3 nights, 50 per
 * page, newest outcome first; or, after a search, the object with a given
 * diaObjectId found across all history.
 */
"use strict";

(() => {
  const { fetchApi, el, message, num, utc, table, pager } = seldon;
  const PAGE_SIZE = 50;

  const results = document.getElementById("results");
  const heading = document.getElementById("heading");
  const pagerBox = document.getElementById("pager");
  const form = document.getElementById("search");
  const input = document.getElementById("search-id");
  const showRecent = document.getElementById("show-recent");

  /**
   * Draw a list of objects as a table linking to each object's page.
   *
   * @param {Array<Object>} objects - Objects as the API lists them.
   */
  function drawObjects(objects) {
    results.replaceChildren(
      table(
        ["diaObjectId", "Newest outcome", "Night", "Products", "Refusals", "Failures"],
        objects.map((o) => [
          el("a", { href: "/objects/" + encodeURIComponent(o.dia_object_id), text: o.dia_object_id }),
          utc(o.latest_outcome_at),
          o.latest_outcome_night || "-",
          num(o.products),
          num(o.refusals),
          num(o.failures),
        ])
      )
    );
  }

  /**
   * Show one page of recently forecast objects.
   *
   * @param {number} offset - How many objects to skip.
   */
  async function showRecentPage(offset) {
    showRecent.hidden = true;
    pagerBox.replaceChildren();
    message(results, "Loading...");
    const found = await fetchApi("objects", { limit: PAGE_SIZE, offset: offset });
    if (!found.ok) {
      heading.textContent = "";
      message(results, found.message, true);
      return;
    }
    const page = found.body;
    heading.textContent =
      "Objects with a settled outcome on the nights " + page.from_night + " to " + page.to_night +
      ", newest outcome first.";
    if (page.objects.length === 0) {
      message(results, page.total === 0 ? "No objects have a settled outcome in these nights." : "No objects on this page.");
    } else {
      drawObjects(page.objects);
    }
    pager(pagerBox, page, showRecentPage);
  }

  /**
   * Show the object with a diaObjectId, searched over all history.
   *
   * @param {string} wanted - The diaObjectId, as typed.
   */
  async function showSearch(wanted) {
    showRecent.hidden = false;
    pagerBox.replaceChildren();
    heading.textContent = "Search results for diaObjectId " + wanted + ", over all history.";
    message(results, "Loading...");
    const found = await fetchApi("objects", { dia_object_id: wanted });
    if (!found.ok) {
      message(results, found.message, true);
      return;
    }
    if (found.body.total === 0) {
      message(results, "No object with that id.");
      return;
    }
    drawObjects(found.body.objects);
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const wanted = input.value.trim();
    if (!/^[0-9]+$/.test(wanted)) {
      heading.textContent = "";
      showRecent.hidden = false;
      pagerBox.replaceChildren();
      message(results, "A diaObjectId is a whole number, digits only.", true);
      return;
    }
    showSearch(wanted);
  });

  showRecent.addEventListener("click", () => {
    input.value = "";
    showRecentPage(0);
  });

  showRecentPage(0);
})();
