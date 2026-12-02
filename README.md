<p align="center">
  <img src="docs/assets/hero.png" width="100%" alt="The system drawn as a subway map. A purple and teal line runs from the visitor through the website to the report file. An orange line runs from plan staff through a private upload box to the nightly job, a blue line joins the job to the database, and an orange line carries the totals from the job up to the report file. A pink monitor checks from three US regions, a green GitHub Actions line runs under everything, and a red no-entry sign says the website never touches the database.">
</p>

<h1 align="center">Prior Authorization Metrics, Live on Azure</h1>

<p align="center">
  <b>The public page a federal rule requires every Medicare Advantage plan to post, with no servers to patch.</b><br>
  Static Web Apps, Functions, SQL Database and Blob Storage, deployed from GitHub with OpenID Connect.
</p>

<p align="center">
  <a href="https://ambitious-mud-0d1b83010.3.azurestaticapps.net"><b>Open the live page</b></a> &nbsp;&middot;&nbsp;
  <a href="#see-it">See it</a> &nbsp;&middot;&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;&middot;&nbsp;
  <a href="#if-something-fails">If something fails</a> &nbsp;&middot;&nbsp;
  <a href="#run-it">Run it</a> &nbsp;&middot;&nbsp;
  <a href="docs/TECHNICAL.md">Technical notes</a>
</p>

## At a glance

| 20,000 | 9 | 0 | 0 | about $10 |
|:---:|:---:|:---:|:---:|:---:|
| synthetic requests | required items | servers to patch | SQL passwords | a month |

## See it

<p align="center">
  <img src="docs/screenshots/desktop.png" width="74%" alt="The live page on a laptop. A facts label like the one on a cereal box lists 20,000 requests, 90.1 percent of standard requests approved and the average time to a decision.">
  <img src="docs/screenshots/phone.png" width="22%" alt="The same page on a phone, with the facts label under the plan name.">
</p>

The browser draws every number from one published file, `metrics.json`. Lone Star Senior Health and contract H9999 are fictional, and every record behind the page is synthetic.

## How it works

Two paths and one file. A visitor's browser reads only the published totals. Plan staff upload new data through a locked admin page, and every night an Azure Function loads it into SQL Database, works out the nine items again and writes a fresh `metrics.json`. The website never touches the database, so the page stays up even when the database is asleep.

| Stop on the map | Service | What it does |
|---|---|---|
| Website | Static Web Apps, Free plan | the public page and the admin page |
| Report file | Blob Storage | `metrics.json` and `metrics.csv`, readable by anyone |
| Upload box | Blob Storage, private | new data files land here |
| Nightly job | Functions, Flex Consumption | runs daily at 07:00 UTC (1 AM Central in winter), or on demand |
| Database | SQL Database, serverless free offer | 20,000 requests and the 40-item list |
| Monitor | Application Insights | checks the page and the file from three US regions every 15 minutes |
| Pipeline | GitHub Actions | tests, Bicep and deploys, signing in with OpenID Connect |

## If something fails

| If this fails | What happens |
|---|---|
| The database | the page and both report files keep working |
| The nightly job | yesterday's report stays up, and an alert fires after 26 hours |
| The page host | both report files stay readable, straight from storage |
| The whole region | rebuild from the same Bicep in another region, then reload the data |

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Python 3.11.

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python data/generate.py
.venv/bin/python -m metrics --requests data/generated/pa_requests_2025.csv \
    --items data/items_requiring_pa.csv --year 2025 --out-dir data/generated
.venv/bin/python -m pytest
```

To see the page locally, run `python3 -m http.server 8080 --directory site`. Locally it reads `site/metrics.sample.json`, and the site workflow points the deployed page at storage.

Deploy steps, the formula behind each of the nine items, the security notes, monitoring and cost are in [docs/TECHNICAL.md](docs/TECHNICAL.md).

<p align="center"><sub>Built by Adedamola Solanke for MSITM-5350 Cloud Computing, Fall 2026.</sub></p>
