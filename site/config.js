// Where the page loads its figures from. The site workflow rewrites this file
// with scripts/configure_site.py so production reads the published blob.
window.PA_METRICS_CONFIG = Object.freeze({
  metricsUrl: "/metrics.sample.json",
  csvUrl: ""
});
