// Renders metrics.json into the page. Builds every node with textContent, never
// innerHTML, so nothing in the data file can inject markup. Chart geometry is set
// through element.style, which the Content-Security-Policy allows, unlike style
// attributes in markup.
(function () {
  "use strict";

  var config = window.PA_METRICS_CONFIG || {};
  var metricsUrl = config.metricsUrl || "/metrics.sample.json";
  var csvUrl = config.csvUrl || "";

  var RATE_ORDER = [
    "standard_approved",
    "standard_denied",
    "standard_approved_after_appeal",
    "extended_and_approved",
    "expedited_approved",
    "expedited_denied"
  ];
  var TIME_ORDER = [
    ["standard_decision_time", "Standard"],
    ["expedited_decision_time", "Expedited"]
  ];

  // Items 2 to 7 in regulation order, nested the way a nutrition label nests
  // sub-rows under a total.
  var FACT_GROUPS = [
    {
      title: "Standard requests",
      base: "standard_approved",
      rows: [
        ["standard_approved", "Approved"],
        ["standard_denied", "Denied"],
        ["standard_approved_after_appeal", "Approved after appeal"]
      ]
    },
    { title: null, base: null, rows: [["extended_and_approved", "Extended, then approved"]] },
    {
      title: "Expedited requests",
      base: "expedited_approved",
      rows: [
        ["expedited_approved", "Approved"],
        ["expedited_denied", "Denied"]
      ]
    }
  ];

  // Decision time limits in hours. The 2025 limits applied during the reporting
  // year; the 2026 standard limit is drawn for comparison.
  var LIMITS = {
    standard_decision_time: [
      { hours: 7 * 24, value: "7 days", note: "2026 limit" },
      { hours: 14 * 24, value: "14 days", note: "2025 limit" }
    ],
    expedited_decision_time: [
      { hours: 72, value: "72 hours", note: "2025 limit" }
    ]
  };

  var count = new Intl.NumberFormat("en-US");
  var oneDecimal = new Intl.NumberFormat("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  var twoDecimals = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  function byId(id) {
    return document.getElementById(id);
  }

  function el(tag, text, className) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) {
      node.textContent = text;
    }
    if (className) {
      node.className = className;
    }
    return node;
  }

  // Appends the parts with a space between each, so screen readers and copied
  // text never run two figures together.
  function append(parent, parts) {
    parts.forEach(function (part, index) {
      if (index > 0) {
        parent.appendChild(document.createTextNode(" "));
      }
      parent.appendChild(part);
    });
    return parent;
  }

  function decorative(node) {
    node.setAttribute("aria-hidden", "true");
    return node;
  }

  function setText(id, text) {
    var node = byId(id);
    if (node) {
      node.textContent = text;
    }
  }

  function isNumber(value) {
    return typeof value === "number" && isFinite(value);
  }

  function formatPercent(value) {
    return isNumber(value) ? oneDecimal.format(value) + "%" : "Not available";
  }

  function formatDay(isoDate) {
    var parts = String(isoDate).split("-").map(Number);
    var date = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    return date.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
  }

  function formatGenerated(iso, timeZone) {
    var date = new Date(iso);
    if (isNaN(date.getTime())) {
      return iso;
    }
    // dateStyle cannot be combined with timeZoneName, so the fields are spelled out.
    return date.toLocaleString("en-US", {
      year: "numeric",
      month: "long",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZone: timeZone || "America/Chicago",
      timeZoneName: "short"
    });
  }

  function cell(row, text, className, header) {
    var node = el(header ? "th" : "td", text, className);
    if (header) {
      node.scope = "row";
    }
    row.appendChild(node);
    return node;
  }

  function percentWidth(value) {
    return Math.max(0, Math.min(100, value)) + "%";
  }

  // The label title fills its panel like the heading on a nutrition label. The
  // scale is a ratio against a container-relative font size, so it stays right
  // at any panel width, print included.
  function fitFactsTitle() {
    var title = byId("facts-title");
    var text = title && title.querySelector(".facts__title-text");
    if (!text) {
      return;
    }
    title.style.removeProperty("--title-scale");
    var available = title.clientWidth;
    var natural = text.getBoundingClientRect().width;
    if (available > 0 && natural > 0) {
      title.style.setProperty("--title-scale", Math.min((available / natural) * 0.99, 1.6).toFixed(4));
    }
  }

  function renderHeader(doc) {
    setText("plan-name", doc.plan_name);
    setText("contract-number", doc.contract_number);
    setText("footer-contract", doc.contract_number);
    setText("reporting-year", String(doc.reporting_year));
    document.title = "Prior Authorization Metrics " + doc.reporting_year + " | " + doc.plan_name;

    if (doc.data_notice) {
      setText("data-notice", doc.data_notice);
    } else {
      ["synthetic-notice", "synthetic-flag", "footer-fiction"].forEach(function (id) {
        var node = byId(id);
        if (node) {
          node.hidden = true;
        }
      });
    }
    if (doc.regulation && doc.regulation.ecfr_url) {
      byId("regulation-link").href = doc.regulation.ecfr_url;
    }
    setText("cohort-description", doc.method ? doc.method.cohort_description : "");
    var generated = byId("generated-at");
    generated.dateTime = doc.generated_at;
    generated.textContent = formatGenerated(doc.generated_at, doc.reporting_period && doc.reporting_period.timezone);
  }

  function factsGroupRow(body, name, amount) {
    var row = el("tr", null, "facts__group");
    var header = el("th");
    header.scope = "rowgroup";
    header.colSpan = 2;
    var parts = [el("span", name, "facts__name")];
    if (amount !== null) {
      parts.push(el("span", amount, "facts__amount"));
    }
    append(header, parts);
    row.appendChild(header);
    body.appendChild(row);
  }

  function hoursCell(hours, days) {
    var node = el("td", null, "facts__value");
    if (!isNumber(hours)) {
      node.textContent = "Not available";
      return node;
    }
    var parts = [el("span", oneDecimal.format(hours) + " hours")];
    if (isNumber(days)) {
      parts.push(el("span", "(" + twoDecimals.format(days) + " days)", "facts__days"));
    }
    return append(node, parts);
  }

  function renderFacts(doc) {
    var m = doc.metrics;
    var cohort = doc.method && doc.method.cohort === "decided" ? "decided" : "received";
    setText("facts-contract", "Medicare Advantage contract " + doc.contract_number);
    setText("facts-serving", "All requests " + cohort + " in calendar year " + doc.reporting_year);
    var total = doc.counts && isNumber(doc.counts.requests)
      ? doc.counts.requests
      : m.standard_approved.denominator + m.expedited_approved.denominator;
    setText("facts-requests", count.format(total));

    var notes = [["*", "Percent of the decided requests in that group. Requests still waiting for a decision are left out."]];
    var marker = "*";
    var rates = byId("facts-rates");
    FACT_GROUPS.forEach(function (group) {
      var body = el("tbody");
      var base = group.base ? m[group.base].denominator : null;
      if (group.title) {
        factsGroupRow(body, group.title, count.format(base));
      }
      group.rows.forEach(function (pair) {
        var entry = m[pair[0]];
        // A row whose denominator differs from its group gets its own footnote,
        // the way the label footnotes a nutrient with its own daily value.
        var ownBase = base === null || entry.denominator !== base;
        var row = el("tr", null, group.title ? "facts__sub" : "facts__solo");
        var header = el("th");
        header.scope = "row";
        var name = el("span", pair[1], "facts__name");
        if (ownBase) {
          marker += "*";
          name.appendChild(el("span", marker, "facts__mark"));
          notes.push([marker, "Out of " + count.format(entry.denominator) + " " + entry.denominator_label + "."]);
        }
        append(header, [name, el("span", count.format(entry.numerator), "facts__amount")]);
        row.appendChild(header);
        row.appendChild(el("td", formatPercent(entry.percent), "facts__value"));
        body.appendChild(row);
      });
      rates.appendChild(body);
    });

    var times = byId("facts-times");
    TIME_ORDER.forEach(function (pair) {
      var entry = m[pair[0]];
      var body = el("tbody");
      factsGroupRow(body, pair[1] + " requests", null);
      [["Average", entry.mean_hours, entry.mean_days], ["Median", entry.median_hours, entry.median_days]]
        .forEach(function (measure) {
          var row = el("tr", null, "facts__sub");
          var header = el("th");
          header.scope = "row";
          header.appendChild(el("span", measure[0], "facts__name"));
          row.appendChild(header);
          row.appendChild(hoursCell(measure[1], measure[2]));
          body.appendChild(row);
        });
      times.appendChild(body);
    });

    setText("facts-items", count.format(doc.items_requiring_prior_authorization.length));

    var host = byId("facts-notes");
    notes.forEach(function (note) {
      host.appendChild(append(el("p"), [el("span", note[0], "facts__note-mark"), document.createTextNode(note[1])]));
    });
    byId("facts-body").hidden = false;
  }

  function tickStep(span, inDays) {
    var steps = inDays ? [1, 2, 5, 7, 10, 14, 30, 60] : [6, 12, 24, 48, 72, 168, 336];
    for (var i = 0; i < steps.length; i += 1) {
      if (span / steps[i] <= 8) {
        return steps[i];
      }
    }
    return steps[steps.length - 1];
  }

  function chartHead(title, detail) {
    var head = el("figcaption", null, "chart__head");
    return append(head, [el("span", title, "chart__title"), el("span", detail, "chart__sub")]);
  }

  // Bullet chart: one bar per measure against shaded limit ranges and a rule at
  // each limit. Values sit in the left column, so labels never collide with marks.
  function bulletChart(entry, kind, limits, inDays) {
    var measures = [
      { key: "avg", name: "Average", hours: entry.mean_hours, days: entry.mean_days },
      { key: "med", name: "Median", hours: entry.median_hours, days: entry.median_days }
    ];
    var top = 0;
    limits.concat(measures).forEach(function (item) {
      if (isNumber(item.hours) && item.hours > top) {
        top = item.hours;
      }
    });
    var max = top * 1.08;
    var hoursPerUnit = inDays ? 24 : 1;
    function at(hours) {
      return Math.max(0, Math.min(100, (hours / max) * 100));
    }

    var figure = el("figure", null, "chart chart--bullet");
    figure.appendChild(chartHead(kind + " requests",
      count.format(entry.count) + " with a decision, item " + entry.item));

    var grid = el("div", null, "bullet");

    var bands = decorative(el("div", null, "bullet__bands"));
    var from = 0;
    limits.forEach(function (limit, index) {
      var band = el("span", null, "bullet__band bullet__band--" + (index === 0 ? "near" : "far"));
      band.style.left = at(from) + "%";
      band.style.width = (at(limit.hours) - at(from)) + "%";
      bands.appendChild(band);
      from = limit.hours;
    });
    grid.appendChild(bands);

    var labels = el("div", null, "bullet__limits");
    var rules = decorative(el("div", null, "bullet__rules"));
    limits.forEach(function (limit) {
      var x = at(limit.hours);
      var label = el("p", null, "bullet__limit" + (x < 30 ? " bullet__limit--after" : ""));
      label.style.left = x + "%";
      append(label, [el("strong", limit.value), el("span", limit.note)]);
      labels.appendChild(label);
      var rule = el("span", null, "bullet__rule");
      rule.style.left = x + "%";
      rules.appendChild(rule);
    });
    grid.appendChild(labels);
    grid.appendChild(rules);

    measures.forEach(function (measure) {
      var name = el("p", null, "bullet__name bullet__name--" + measure.key);
      var parts = [el("span", measure.name, "bullet__measure")];
      if (isNumber(measure.hours)) {
        var hours = oneDecimal.format(measure.hours) + " hours";
        var days = twoDecimals.format(measure.days) + " days";
        parts.push(el("span", inDays ? days : hours, "bullet__value"));
        parts.push(el("span", "(" + (inDays ? hours : days) + ")", "bullet__alt"));
      } else {
        parts.push(el("span", "Not available", "bullet__value"));
      }
      grid.appendChild(append(name, parts));

      var track = decorative(el("div", null, "bullet__track bullet__track--" + measure.key));
      if (isNumber(measure.hours)) {
        var bar = el("span", null, "bullet__bar");
        bar.style.width = at(measure.hours) + "%";
        track.appendChild(bar);
      }
      grid.appendChild(track);
    });

    var axis = decorative(el("div", null, "bullet__axis"));
    var step = tickStep(max / hoursPerUnit, inDays);
    for (var value = 0; value * hoursPerUnit <= max; value += step) {
      var tick = el("span", count.format(value), "bullet__tick");
      tick.style.left = at(value * hoursPerUnit) + "%";
      axis.appendChild(tick);
    }
    grid.appendChild(axis);
    grid.appendChild(decorative(el("p", (inDays ? "Days" : "Hours") + " from receipt to decision", "bullet__axis-title")));

    figure.appendChild(grid);
    return figure;
  }

  function renderSpeed(doc) {
    var host = byId("speed-charts");
    TIME_ORDER.forEach(function (pair) {
      var key = pair[0];
      host.appendChild(bulletChart(doc.metrics[key], pair[1], LIMITS[key], key === "standard_decision_time"));
    });
  }

  function splitLabel(entry, word, kind) {
    var label = el("p", null, "split__label split__label--" + kind);
    return append(label, [
      decorative(el("span", null, "key key--" + kind)),
      el("span", formatPercent(entry.percent), "split__pct"),
      el("span", word, "split__word"),
      el("span", count.format(entry.numerator) + " requests", "split__count")
    ]);
  }

  // A 100 percent bar split into approved and denied, plus a thin meter for the
  // share of decided appeals that ended in approval.
  function splitChart(title, approved, denied, appeal, appealNote) {
    var figure = el("figure", null, "chart chart--split");
    figure.appendChild(chartHead(title,
      count.format(approved.denominator) + " with a decision, items " + approved.item + " and " + denied.item));

    var labels = el("div", null, "split__labels");
    labels.appendChild(splitLabel(approved, "approved", "approved"));
    labels.appendChild(splitLabel(denied, "denied", "denied"));
    figure.appendChild(labels);

    var bar = decorative(el("div", null, "split__bar"));
    [[approved, "approved"], [denied, "denied"]].forEach(function (pair) {
      if (isNumber(pair[0].percent) && pair[0].percent > 0) {
        var segment = el("span", null, "split__seg split__seg--" + pair[1]);
        segment.style.flexGrow = String(pair[0].percent);
        bar.appendChild(segment);
      }
    });
    figure.appendChild(bar);

    if (appeal) {
      var block = el("div", null, "split__appeal");
      var detail = count.format(appeal.numerator) + " of " + count.format(appeal.denominator) + " " +
        appeal.denominator_label + "." + (appealNote ? " " + appealNote : "");
      block.appendChild(append(el("p", null, "split__label split__label--appeal"), [
        decorative(el("span", null, "key key--approved")),
        el("span", formatPercent(appeal.percent), "split__pct split__pct--small"),
        el("span", "approved after appeal", "split__word"),
        el("span", detail, "split__count")
      ]));
      var meter = decorative(el("div", null, "meter"));
      if (isNumber(appeal.percent)) {
        var fill = el("span", null, "meter__fill");
        fill.style.width = percentWidth(appeal.percent);
        meter.appendChild(fill);
      }
      block.appendChild(meter);
      figure.appendChild(block);
    }
    return figure;
  }

  function renderOutcomes(doc) {
    var m = doc.metrics;
    var extra = doc.supplementary || {};
    var host = byId("outcome-charts");
    host.appendChild(splitChart("Standard requests", m.standard_approved, m.standard_denied,
      m.standard_approved_after_appeal, null));
    host.appendChild(splitChart("Expedited requests", m.expedited_approved, m.expedited_denied,
      extra.expedited_approved_after_appeal, "A breakout CMS recommends, not one of the nine required items."));
  }

  // Each breakout gets its own row group: the figures, then the definition on a
  // full-width row so it stays readable on a phone.
  function rateRows(table, entry) {
    var body = el("tbody", null, "breakout");
    var row = el("tr");
    cell(row, entry.label, null, true);
    cell(row, formatPercent(entry.percent), "num");
    cell(row, count.format(entry.numerator), "num");
    var base = cell(row, count.format(entry.denominator), "num");
    base.appendChild(el("span", entry.denominator_label, "unit"));
    body.appendChild(row);
    var definition = el("tr", null, "breakout__definition");
    var text = el("td");
    text.colSpan = 4;
    text.appendChild(el("span", entry.definition, "breakout__text"));
    definition.appendChild(text);
    body.appendChild(definition);
    table.appendChild(body);
  }

  function renderSupplementary(doc) {
    var table = byId("supplementary-table");
    var keys = Object.keys(doc.supplementary || {});
    keys.forEach(function (key) {
      rateRows(table, doc.supplementary[key]);
    });
    if (!keys.length) {
      byId("supplementary").hidden = true;
    }
  }

  // Dates are kept whole so "Jan 1, 2024" never breaks across lines.
  function itemPeriod(item) {
    var node = el("td", null, "period");
    var from = el("span", formatDay(item.effective_from), "nowrap");
    if (item.effective_to) {
      return append(node, [from, document.createTextNode("to"), el("span", formatDay(item.effective_to), "nowrap")]);
    }
    return append(node, [document.createTextNode("Since"), from]);
  }

  function plural(n, word) {
    return count.format(n) + " " + word + (n === 1 ? "" : "s");
  }

  function setUpFilters(groups, total) {
    var state = { category: "", query: "" };
    var chips = byId("items-chips");
    var search = byId("items-search");
    var result = byId("items-result");
    var empty = byId("items-empty");
    var buttons = [];

    function apply(override) {
      var view = override || state;
      var words = view.query.toLowerCase().split(/\s+/).filter(Boolean);
      var shown = 0;
      groups.forEach(function (group) {
        var inCategory = !view.category || group.category === view.category;
        var visible = 0;
        group.rows.forEach(function (entry) {
          var match = inCategory && words.every(function (word) {
            return entry.text.indexOf(word) !== -1;
          });
          entry.row.hidden = !match;
          visible += match ? 1 : 0;
        });
        group.body.hidden = visible === 0;
        group.count.textContent = visible === group.rows.length
          ? plural(visible, "item")
          : count.format(visible) + " of " + plural(group.rows.length, "item");
        shown += visible;
      });
      buttons.forEach(function (pair) {
        pair[0].setAttribute("aria-pressed", pair[1] === state.category ? "true" : "false");
      });
      empty.hidden = shown !== 0;
      result.textContent = shown === total
        ? "Showing all " + plural(total, "item") + " and services."
        : "Showing " + count.format(shown) + " of " + plural(total, "item") + " and services.";
    }

    function chip(label, value, n) {
      var button = el("button", null, "chip");
      button.type = "button";
      append(button, [el("span", label, "chip__label"), el("span", count.format(n), "chip__count")]);
      button.addEventListener("click", function () {
        state.category = value;
        apply();
      });
      buttons.push([button, value]);
      chips.appendChild(button);
    }

    chip("All categories", "", total);
    groups.forEach(function (group) {
      chip(group.category, group.category, group.rows.length);
    });
    search.addEventListener("input", function () {
      state.query = search.value.trim();
      apply();
    });
    byId("items-reset").addEventListener("click", function () {
      state.category = "";
      state.query = "";
      search.value = "";
      apply();
      search.focus();
    });
    // Paper always gets the whole list, whatever filter is on screen.
    window.addEventListener("beforeprint", function () {
      apply({ category: "", query: "" });
    });
    window.addEventListener("afterprint", function () {
      apply();
    });
    apply();
  }

  function renderItems(doc) {
    var items = doc.items_requiring_prior_authorization;
    setText("items-count", count.format(items.length) + " items and services, excluding drugs.");
    var table = byId("items-table");
    var groups = [];
    var byCategory = {};
    items.forEach(function (item) {
      var group = byCategory[item.category];
      if (!group) {
        group = { category: item.category, rows: [] };
        byCategory[item.category] = group;
        groups.push(group);
      }
      var row = el("tr");
      cell(row, item.description, null, true);
      var code = el("td", null, "code-cell");
      row.appendChild(append(code, [el("span", item.item_code, "code"), el("span", item.code_system, "code-system")]));
      row.appendChild(itemPeriod(item));
      group.rows.push({
        row: row,
        text: [item.description, item.item_code, item.code_system, item.category].join(" ").toLowerCase()
      });
    });
    groups.forEach(function (group) {
      group.body = el("tbody", null, "items-group");
      var head = el("tr", null, "items-group__head");
      var header = el("th");
      header.scope = "rowgroup";
      header.colSpan = 3;
      group.count = el("span", null, "items-group__count");
      append(header, [el("span", group.category, "items-group__name"), group.count]);
      head.appendChild(header);
      group.body.appendChild(head);
      group.rows.forEach(function (entry) {
        group.body.appendChild(entry.row);
      });
      table.appendChild(group.body);
    });
    setUpFilters(groups, items.length);
  }

  function renderDefinitions(doc) {
    var list = byId("definitions-list");
    RATE_ORDER.concat(TIME_ORDER.map(function (pair) { return pair[0]; })).forEach(function (key) {
      var entry = doc.metrics[key];
      var group = el("div", null, "definition-list__row");
      var term = el("dt");
      append(term, [el("span", "(" + entry.item + ")", "item-no"), document.createTextNode(entry.label)]);
      group.appendChild(term);
      group.appendChild(el("dd", entry.definition));
      list.appendChild(group);
    });
    if (doc.method) {
      setText("method-notes", [doc.method.counting, doc.method.rounding].filter(Boolean).join(" "));
    }
    var notes = byId("data-notes-list");
    (doc.data_quality_notes || []).forEach(function (note) {
      notes.appendChild(el("li", note));
    });
    if (!notes.children.length) {
      byId("data-notes").hidden = true;
    }
  }

  function renderDownloads() {
    byId("download-json").href = metricsUrl;
    if (csvUrl) {
      byId("download-csv").href = csvUrl;
    } else {
      byId("download-csv-item").hidden = true;
    }
  }

  function check(doc) {
    var ok = doc && doc.metrics && doc.items_requiring_prior_authorization &&
      RATE_ORDER.every(function (key) { return doc.metrics[key]; }) &&
      TIME_ORDER.every(function (pair) { return doc.metrics[pair[0]]; });
    if (!ok) {
      throw new Error("The metrics file is missing expected sections.");
    }
    return doc;
  }

  function showError(error) {
    var status = byId("status");
    status.className = "status status--error";
    status.textContent = "The figures could not be loaded. " + (error && error.message ? error.message : "");
  }

  fitFactsTitle();
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(fitFactsTitle);
  }
  renderDownloads();
  fetch(metricsUrl, { cache: "no-cache", credentials: "omit" })
    .then(function (response) {
      if (!response.ok) {
        throw new Error("The server answered " + response.status + ".");
      }
      return response.json();
    })
    .then(check)
    .then(function (doc) {
      renderHeader(doc);
      renderFacts(doc);
      renderSpeed(doc);
      renderOutcomes(doc);
      renderSupplementary(doc);
      renderItems(doc);
      renderDefinitions(doc);
      setText("status", "");
    })
    .catch(showError);
})();
