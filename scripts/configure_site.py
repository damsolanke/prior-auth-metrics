"""Point the static site at the published metrics file.

Writes site/config.js and adds the file's origin to connect-src in the
Content-Security-Policy in site/staticwebapp.config.json. The site workflow runs
this before deploying; without it the page reads site/metrics.sample.json.

    python scripts/configure_site.py --metrics-url https://<account>.blob.core.windows.net/public/metrics.json
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]

CONFIG_TEMPLATE = """// Written by scripts/configure_site.py. Where the page loads its figures from.
window.PA_METRICS_CONFIG = Object.freeze({{
  metricsUrl: {metrics},
  csvUrl: {csv}
}});
"""


def config_js(metrics_url: str) -> str:
    csv_url = re.sub(r"\.json(\?.*)?$", r".csv\1", metrics_url)
    return CONFIG_TEMPLATE.format(metrics=json.dumps(metrics_url), csv=json.dumps(csv_url))


def with_connect_origin(csp: str, origin: str) -> str:
    directives = [d.strip() for d in csp.split(";") if d.strip()]
    for index, directive in enumerate(directives):
        name, _, sources = directive.partition(" ")
        if name == "connect-src":
            values = sources.split()
            if origin not in values:
                values.append(origin)
            directives[index] = "connect-src " + " ".join(values)
            break
    else:
        directives.append(f"connect-src 'self' {origin}")
    return "; ".join(directives)


def configure(site_dir: Path, metrics_url: str) -> str:
    parsed = urlparse(metrics_url)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.path.endswith(".json"):
        raise ValueError(f"expected an https URL to a .json file, got {metrics_url!r}")
    origin = f"https://{parsed.netloc}"

    (site_dir / "config.js").write_text(config_js(metrics_url), encoding="utf-8")

    config_path = site_dir / "staticwebapp.config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    headers = config.setdefault("globalHeaders", {})
    headers["Content-Security-Policy"] = with_connect_origin(headers.get("Content-Security-Policy", ""), origin)
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return origin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Point the static site at the published metrics file.")
    parser.add_argument("--metrics-url", required=True)
    parser.add_argument("--site-dir", type=Path, default=ROOT / "site")
    args = parser.parse_args(argv)
    origin = configure(args.site_dir, args.metrics_url)
    print(f"site reads {args.metrics_url}; CSP connect-src now allows {origin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
