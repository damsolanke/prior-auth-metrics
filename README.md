<p align="center">
  <img src="docs/assets/hero.png" width="100%" alt="The system drawn as a subway map. A purple and teal line runs from the visitor through the website to the report file. An orange line runs from plan staff through a private upload box to the nightly job, a blue line joins the job to the database, and an orange line carries the totals from the job up to the report file. A pink monitor checks from three US regions, a green GitHub Actions line runs under everything, and a red no-entry sign says the website never touches the database.">
</p>

<h1 align="center">Prior Authorization Metrics, Live on Azure</h1>

<p align="center">
  Medicare Advantage plans must approve some care before they pay for it, so doctors send them prior authorization requests. A federal rule now makes each plan post a yearly public page about those requests.<br>
  <b>This project builds that page on Azure, for a made-up plan, with no servers to look after.</b><br>
  It runs on Static Web Apps, Functions, SQL Database and Blob Storage, and GitHub Actions tests and deploys the code.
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

This is the live page. It is laid out like the nutrition label on a cereal box, because most people already know how to read one. Every result on it comes from a single file called `metrics.json`, which the browser downloads when the page opens. The plan, Lone Star Senior Health, is made up, and so is every record behind it.

## How it works

Here is what happens when someone visits the page. Their browser downloads `metrics.json`, which already holds the year's totals, so the page can show them right away.

Those totals come from a nightly job, an Azure Function that runs once a day. When the plan's staff have new data, they sign in to a locked admin page and upload it. The next time the job runs, it adds the new data to the database, works out the nine items the rule asks for, and saves a fresh `metrics.json`, plus a spreadsheet copy called `metrics.csv`.

Because visitors only ever read that one file, the website never needs to touch the database. That is why the page keeps working even when the database is asleep (the free database pauses after 15 idle minutes) or down.

Apart from the visitor and the plan staff, each stop on the subway map above is one service, and this is what each one does.

| Stop on the map | Service | What it does |
|---|---|---|
| Website | Static Web Apps, Free plan | shows the public page and the admin page |
| Report file | Blob Storage | holds `metrics.json` and `metrics.csv`, which anyone can read |
| Upload box | Blob Storage, private | receives the files that staff upload |
| Nightly job | Functions, Flex Consumption | runs daily at 07:00 UTC (1 AM Central in winter), or on demand |
| Database | SQL Database, serverless free offer | stores the 20,000 requests and the list of 40 services that need approval |
| Monitor | Application Insights | checks the page and the file from three US regions every 15 minutes |
| Pipeline | GitHub Actions | runs the tests, builds the Azure resources from Bicep templates and deploys the code, signing in with OpenID Connect |

## If something fails

Since the page only reads that one file, a database or job failure does not take it down. This is what happens in each case.

| If this fails | What happens |
|---|---|
| The database | the page and both report files keep working |
| The nightly job | yesterday's report stays up, and an alert fires after 26 hours |
| The page host | both report files stay readable, straight from storage |
| The whole region | rebuild from the same Bicep templates in another region, then reload the data |

## Run it

You need [uv](https://docs.astral.sh/uv/) and Python 3.11. These commands make the fake data, work out the nine items from it, and then run the tests.

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/python data/generate.py
.venv/bin/python -m metrics --requests data/generated/pa_requests_2025.csv \
    --items data/items_requiring_pa.csv --year 2025 --out-dir data/generated
.venv/bin/python -m pytest
```

To see the page on your own computer, run `python3 -m http.server 8080 --directory site` and open `localhost:8080`. It shows the sample numbers in `site/metrics.sample.json`, while the deployed page reads the real file from storage.

The full details, from deployment to the formula behind each of the nine items, are in [docs/TECHNICAL.md](docs/TECHNICAL.md).

<p align="center"><sub>Built by Adedamola Solanke for MSITM-5350 Cloud Computing, Fall 2026.</sub></p>
