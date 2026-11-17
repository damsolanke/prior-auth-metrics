// Renders metrics.json into the page. Builds every node with textContent, never
// innerHTML, so nothing in the data file can inject markup.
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

  function setText(id, text) {
    var node = byId(id);
    if (node) {
      node.textContent = text;
    }
  }

  function formatPercent(value) {
    return value === null || value === undefined ? "Not available" : oneDecimal.format(value) + "%";
  }

  function formatHours(hours, days) {
    if (hours === null || hours === undefined) {
      return "Not available";
    }
    return oneDecimal.format(hours) + " hours (" + twoDecimals.format(days) + " days)";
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

  function renderHeader(doc) {
    setText("plan-name", doc.plan_name);
    setText("contract-number", doc.contract_number);
    setText("reporting-year", String(doc.reporting_year));
    document.title = "Prior Authorization Metrics " + doc.reporting_year + " | " + doc.plan_name;

    var notice = byId("synthetic-notice");
    if (doc.data_notice) {
      setText("data-notice", doc.data_notice);
    } else if (notice) {
      notice.hidden = true;
    }
    if (doc.regulation && doc.regulation.ecfr_url) {
      byId("regulation-link").href = doc.regulation.ecfr_url;
    }
    setText("cohort-description", doc.method ? doc.method.cohort_description : "");
    var generated = byId("generated-at");
    generated.dateTime = doc.generated_at;
    generated.textContent = formatGenerated(doc.generated_at, doc.reporting_period && doc.reporting_period.timezone);
  }

  function renderSummary(doc) {
    var list = byId("summary-list");
    var m = doc.metrics;
    var entries = [
      ["Standard requests approved", formatPercent(m.standard_approved.percent),
        count.format(m.standard_approved.numerator) + " of " + count.format(m.standard_approved.denominator)],
      ["Expedited requests approved", formatPercent(m.expedited_approved.percent),
        count.format(m.expedited_approved.numerator) + " of " + count.format(m.expedited_approved.denominator)],
      ["Median time to a standard decision", formatHours(m.standard_decision_time.median_hours, m.standard_decision_time.median_days), null],
      ["Median time to an expedited decision", formatHours(m.expedited_decision_time.median_hours, m.expedited_decision_time.median_days), null],
      ["Items and services on the list", count.format(doc.items_requiring_prior_authorization.length), null]
    ];
    entries.forEach(function (entry) {
      var wrapper = el("div", null, "summary-grid__item");
      wrapper.appendChild(el("dt", entry[0]));
      var value = el("dd", entry[1]);
      if (entry[2]) {
        value.appendChild(el("span", entry[2], "summary-grid__detail"));
      }
      wrapper.appendChild(value);
      list.appendChild(wrapper);
    });
  }

  function rateRow(body, entry, withItem) {
    var row = el("tr");
    if (withItem) {
      cell(row, "(" + entry.item + ")", null, false);
    }
    var label = cell(row, entry.label, null, true);
    label.appendChild(el("span", entry.definition, "definition"));
    cell(row, formatPercent(entry.percent), "num");
    cell(row, count.format(entry.numerator), "num");
    var base = cell(row, count.format(entry.denominator), "num");
    base.appendChild(el("span", entry.denominator_label, "unit"));
    body.appendChild(row);
  }

  function renderRates(doc) {
    var body = byId("decisions-body");
    RATE_ORDER.forEach(function (key) {
      rateRow(body, doc.metrics[key], true);
    });
    var extra = byId("supplementary-body");
    Object.keys(doc.supplementary || {}).forEach(function (key) {
      rateRow(extra, doc.supplementary[key], false);
    });
  }

  function renderTimes(doc) {
    var body = byId("timeframes-body");
    TIME_ORDER.forEach(function (pair) {
      var entry = doc.metrics[pair[0]];
      var row = el("tr");
      cell(row, "(" + entry.item + ")");
      cell(row, pair[1], null, true);
      cell(row, formatHours(entry.mean_hours, entry.mean_days), "num");
      cell(row, formatHours(entry.median_hours, entry.median_days), "num");
      cell(row, count.format(entry.count), "num");
      body.appendChild(row);
    });
  }

  function renderItems(doc) {
    var items = doc.items_requiring_prior_authorization;
    setText("items-count", count.format(items.length) + " items and services, excluding drugs.");
    var body = byId("items-body");
    items.forEach(function (item) {
      var row = el("tr");
      cell(row, item.category);
      cell(row, item.description, null, true);
      cell(row, item.item_code);
      cell(row, item.code_system);
      var period = item.effective_to
        ? formatDay(item.effective_from) + " to " + formatDay(item.effective_to)
        : "Since " + formatDay(item.effective_from);
      cell(row, period);
      body.appendChild(row);
    });
  }

  function renderDefinitions(doc) {
    var list = byId("definitions-list");
    RATE_ORDER.concat(TIME_ORDER.map(function (pair) { return pair[0]; })).forEach(function (key) {
      var entry = doc.metrics[key];
      list.appendChild(el("dt", "(" + entry.item + ") " + entry.label));
      list.appendChild(el("dd", entry.definition));
    });
    if (doc.method) {
      setText("method-notes", [doc.method.counting, doc.method.rounding].filter(Boolean).join(" "));
    }
    var notes = byId("data-notes-list");
    (doc.data_quality_notes || []).forEach(function (note) {
      notes.appendChild(el("li", note));
    });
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
      renderSummary(doc);
      renderRates(doc);
      renderTimes(doc);
      renderItems(doc);
      renderDefinitions(doc);
      setText("status", "");
    })
    .catch(showError);
})();
