# Technical notes

The full write-up covers the rule, the architecture in detail, how each of the nine items is computed, the synthetic data, running and deploying, security, monitoring, cost and limitations. The short version is the [README](../README.md).


A public web page that a Medicare Advantage plan has to publish every year, built on Azure with no servers to patch. Lone Star Senior Health and its contract number H9999 are fictional, and every record behind the page is synthetic.

## Why this page exists

The CMS Interoperability and Prior Authorization Final Rule (CMS-0057-F) added [42 CFR 422.122(c)](https://www.ecfr.gov/current/title-42/chapter-IV/subchapter-B/part-422/subpart-C/section-422.122). Beginning in 2026, after each calendar year, a Medicare Advantage organization must post prior authorization data for the previous year on its website by March 31, reported at the contract level and excluding drugs. CMS summarizes the rule in its [fact sheet](https://www.cms.gov/newsroom/fact-sheets/cms-interoperability-prior-authorization-final-rule-cms-0057-f). Nine items are required, each aggregated across all items and services. They are the list of items and services that need prior authorization (item 1), the shares of standard requests approved, denied and approved after appeal (items 2 to 4), the share of requests approved after an extended review (item 5), the shares of expedited requests approved and denied (items 6 and 7), and the average and median time to a decision for standard and for expedited requests (items 8 and 9).

A spreadsheet export would satisfy the rule. This project rebuilds the page from the data instead. A year of requests sits in Azure SQL Database, a scheduled Azure Function computes the nine items, and the page reads the result. Only totals leave the database.

## Architecture

```mermaid
flowchart LR
    visitor(["Public visitor"]) -->|"HTTPS"| page
    admin(["Plan admin"]) -->|"Entra ID sign-in"| adminpage
    subgraph swa["Azure Static Web Apps, Free plan"]
        page["Public page"]
        adminpage["Admin page"]
        api["Managed API, upload"]
    end
    adminpage --> api
    api -->|"SAS that can only create blobs"| incoming
    subgraph intake["Storage account, intake"]
        incoming[("incoming")]
        processed[("processed")]
    end
    job["Azure Function on Flex Consumption, daily timer plus on-demand HTTP"]
    job -->|"managed identity"| incoming
    job -->|"moves loaded files"| processed
    job -->|"managed identity, Entra token"| sql[("Azure SQL Database, serverless free offer")]
    job -->|"managed identity"| public
    subgraph pub["Storage account, public"]
        public[("public container, metrics.json and metrics.csv")]
    end
    page -->|"fetch"| public
    appi["Application Insights"] -.->|"availability tests"| page
    appi -.->|"availability tests"| public
    job -.->|"logs and traces"| appi
    gha["GitHub Actions with OIDC"] -->|"Bicep, code, site"| swa
```

The flow, end to end.

- Visitors get plain HTML, CSS and JavaScript from Static Web Apps. Their browser fetches `metrics.json` from the `public` container and renders it, so no database sits behind the page.
- Admins sign in with Microsoft Entra ID and need a custom `admin` role. Their page posts a CSV to `/api/upload`, which validates the file and writes it to the private `incoming` container.
- Once a day at 07:00 UTC, and whenever called, the Function loads any new CSV into SQL, moves the file to `processed`, recomputes the report and writes `metrics.json` and `metrics.csv` to the `public` container.
- SQL and Blob Storage only ever see the Function's system-assigned managed identity. There is no SQL login and no password anywhere in the code or settings.
- Bicep under `infra/` defines every resource, and five GitHub Actions workflows test, provision, deploy and wake the database before a demo.

## Repository layout

```
data/            generate.py (synthetic data), load_sql.py (bulk loader), sample.csv, items_requiring_pa.csv
metrics/         pure Python calculations, no Azure imports
pa_azure/        Azure glue (settings, SQL with an Entra token, Blob Storage, the job pipeline)
function_app/    Azure Functions app, Python v2 programming model (timer and HTTP triggers)
api/             Static Web Apps managed API, the upload endpoint
site/            public page, admin page, staticwebapp.config.json, metrics.sample.json
sql/             schema.sql and grant_function_identity.sql
infra/           main.bicep, main.parameters.json, modules/
scripts/         vendor_shared.py (packaging), configure_site.py (points the page at the blob)
tests/           pytest suite
.github/         ci.yml, infra.yml, function.yml, site.yml, warm-up.yml
```

Azure Functions packages a single folder, so `scripts/vendor_shared.py` copies `metrics/` and `pa_azure/` into `function_app/` (and `metrics/` into `api/`) at build time. Git ignores the copies, so the root packages stay the only source.

## How the nine items are computed

The regulation names the measures but leaves the denominators open. CMS filled the gap in two subregulatory documents, and the defaults here follow both. CMS's [Prior Authorization Metrics Reporting Overview and Template](https://www.cms.gov/files/document/prior-authorization-metrics-reporting-overview-template-pdf.pdf) gives the expected numerators and denominators. Its [FAQ on improving prior authorization processes](https://www.cms.gov/initiatives/burden-reduction/overview/interoperability/frequently-asked-questions/improving-prior-authorization-processes) adds that the approved total includes requests approved after appeal and the denied total includes requests denied after appeal.

| Item | Numerator | Denominator |
| --- | --- | --- |
| 1 | Items whose prior authorization requirement applied on at least one day of the year, drugs left out | Not a rate |
| 2 | Standard requests approved at the initial determination or later on appeal | Standard requests with a determination |
| 3 | Standard requests denied and not overturned on appeal | Same as item 2 |
| 4 | Standard requests denied, appealed and approved on appeal | Standard requests whose appeal has an outcome |
| 5 | Requests of either type with an extended review that were approved at the initial determination | All requests with a determination, standard and expedited |
| 6 | Expedited requests approved, as in item 2 | Expedited requests with a determination |
| 7 | Expedited requests denied, as in item 3 | Same as item 6 |
| 8 | Mean and median calendar time from receipt to determination, standard requests | Standard requests with a determination |
| 9 | The same for expedited requests | Expedited requests with a determination |

Items 2 and 3 add up to 100 percent before rounding. Item 5 counts only approvals made inside the extended review. A request that was extended, denied and later overturned shows up in item 4 instead. Times run from the moment the plan received the request, because CMS starts the clock at receipt and measures calendar time rather than business hours. Each time is reported in hours and in days. Days are computed from unrounded hours, and CMS asks for hours whenever a median is under one day.

Where a fair reading of the rule differs from CMS's template, the choice is a setting rather than a hard-coded rule. On the command line these are flags; in Azure they are app settings.

| Setting | Default | Alternatives |
| --- | --- | --- |
| `--cohort` / `METRICS_COHORT` | `received`, requests received during the year | `decided`, requests decided during the year |
| `--outcome-basis` / `METRICS_OUTCOME_BASIS` | `final`, the outcome after any appeal | `initial`, the first determination only |
| `--appeal-denominator` / `METRICS_APPEAL_DENOMINATOR` | `appealed`, appeals with an outcome | `denied`, initial denials, or `all`, every standard request |
| `--extension-denominator` / `METRICS_EXTENSION_DENOMINATOR` | `all_requests` | `extended`, only extended requests |
| `--timezone` / `REPORT_TIMEZONE` | `America/Chicago` | any IANA zone |

Edge cases, each covered by a test in `tests/test_compute.py`.

- An empty denominator gives `null` in the JSON and "Not available" on the page, never zero.
- A request with no determination yet is left out of every measure and counted in `counts.pending_excluded`.
- An appeal still open when the report runs does not count as approved after appeal. It stays out of the item 4 denominator because it has no outcome yet, and the page lists the number in its data notes.
- Requests in a drug category are dropped before counting, and drug entries never reach the item 1 list.
- Calendar years follow the plan's time zone. A request received at 9 PM on December 31 in Chicago belongs to that year even though it is already January 1 in UTC.
- Percentages round half up on exact decimals. Python's `round` would turn 12.5 into 12.
- Each request counts once, including follow-on requests inside one episode of care, as the CMS FAQ directs.

## The synthetic data

`data/generate.py` writes 20,000 requests received in calendar year 2025 across 40 items and services, seeded with 5350 so every run produces the same file. Categories include advanced imaging, sleep studies, durable medical equipment, home health, skilled nursing and inpatient rehabilitation stays, outpatient surgery, joint replacement, genetic testing, radiation therapy and a few others, coded with real CPT, HCPCS and revenue code numbers and described in plain language. Cardiac rehabilitation drops off the list on June 30, 2025, so the generator stops producing requests for it after that date while it still appears on the 2025 list.

Volumes, approval rates and timings are invented parameters, not estimates for any real plan. In the generated file 15.3 percent of requests are expedited and 97.6 percent of those are decided within 72 hours. Of standard requests, 80.5 percent are decided within 7 days and 96.3 percent within 14 days, and extended reviews make up the tail out to 29 days. Members are 7,617 random tokens such as `SYN-3RNM96S2`, which look nothing like a Medicare number. Because the extract date is February 15, 2026, 17 appeals are still open in the file.

Results for the generated 2025 data, as the page shows them.

| Item | Result |
| --- | --- |
| 1 | 40 items and services |
| 2 | 90.1 percent (15,270 of 16,944 standard requests) |
| 3 | 9.9 percent (1,674 of 16,944) |
| 4 | 59.8 percent (146 of 244 decided appeals) |
| 5 | 1.8 percent (356 of 20,000 requests) |
| 6 | 92.8 percent (2,836 of 3,056 expedited requests) |
| 7 | 7.2 percent (220 of 3,056) |
| 8 | Mean 121.3 hours (5.05 days), median 102.5 hours (4.27 days) |
| 9 | Mean 26.5 hours (1.11 days), median 22.5 hours (0.94 days) |

## Run it locally

Python 3.11 matches the Azure runtime.

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt

.venv/bin/python data/generate.py
.venv/bin/python -m metrics --requests data/generated/pa_requests_2025.csv \
    --items data/items_requiring_pa.csv --year 2025 --out-dir data/generated
.venv/bin/python -m pytest
```

Until the site workflow points it at the blob, the page reads `site/metrics.sample.json`, so `python3 -m http.server 8080 --directory site` shows it with real numbers. That simple server ignores `staticwebapp.config.json`. For the routes, headers and a mock sign-in on the admin page, use the [Static Web Apps CLI](https://github.com/Azure/static-web-apps-cli).

## Deploy

Everything below runs in your own subscription and GitHub repository. Static Web Apps is not offered in South Central US, so every resource goes to Central US.

1. Create the resource group once.

   ```bash
   az group create --name rg-msitm5350-project2 --location centralus \
     --tags course=MSITM-5350 project=Project-2 owner=Adedamola-Solanke data=synthetic
   ```

2. Create a deployment identity for GitHub. Register an Entra application, add a federated credential for the `main` branch, and give its service principal Contributor plus Role Based Access Control Administrator on the resource group. That second role lets the template assign roles to the Function's identity. The subject has to match the claim GitHub presents exactly. For this repository GitHub sends the owner and repository IDs too, as in `repo:OWNER@OWNER_ID/REPO@REPO_ID:ref:refs/heads/main`, and a failed `azure/login` step prints the subject it presented.

3. Add repository secrets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`. Add `SQL_ADMIN_LOGIN` and `SQL_ADMIN_OBJECT_ID` as secrets too, for the Entra user or group that will administer SQL, plus `ALERT_EMAIL` if you want alert emails. They are secrets rather than variables because GitHub hides secret values in run logs, and anyone can read the logs of a public repository. `AZURE_RESOURCE_GROUP` is an optional repository variable.

4. Run the `infra` workflow. Its summary lists the outputs. Copy `functionAppName` into a `FUNCTION_APP_NAME` variable and `metricsJsonUrl` into `METRICS_URL`.

5. Load the database from a machine with ODBC Driver 18 for SQL Server, signed in with `az login` as the SQL admin. Allow your IP first, either with the `clientIpAddress` template parameter or a firewall rule. From there the loader creates the schema, merges the CSVs and grants the Function's identity `db_datareader` and `db_datawriter`.

   ```bash
   .venv/bin/python data/load_sql.py --server SQL_SERVER_FQDN --database sqldb-pa-metrics --schema \
     --items data/items_requiring_pa.csv --requests data/generated/pa_requests_2025.csv \
     --grant-identity FUNCTION_APP_NAME
   ```

   `sql/grant_function_identity.sql` does the same grant from `sqlcmd` or the portal query editor.

   On a Mac, Homebrew's `msodbcsql18` formula installs the driver, and since Homebrew 7 the tap has to be trusted first (`brew trust --formula microsoft/mssql-release/msodbcsql18`). If the driver then reports that the OpenSSL library could not be loaded, Homebrew's default `openssl` has moved to version 4, which Driver 18 does not load. Point it at OpenSSL 3 for that one command by prefixing it with `DYLD_LIBRARY_PATH=$(brew --prefix openssl@3)/lib`.

6. Run the `function` and `site` workflows. After that, each push to `main` redeploys whatever changed.

7. Publish the first report without waiting for the timer, and check the runtime.

   ```bash
   KEY=$(az functionapp keys list -g rg-msitm5350-project2 -n FUNCTION_APP_NAME --query functionKeys.default -o tsv)
   curl -X POST -H "x-functions-key: $KEY" https://FUNCTION_APP_NAME.azurewebsites.net/api/metrics/publish
   curl -H "x-functions-key: $KEY" "https://FUNCTION_APP_NAME.azurewebsites.net/api/health?sql=1"
   ```

8. Give yourself the `admin` role. Static Web Apps sends an invitation link, and the role applies once you open it and sign in with Entra ID.

   ```bash
   az staticwebapp users invite --name STATIC_WEB_APP_NAME --authentication-provider AAD \
     --user-details you@example.org --roles admin --domain SITE_HOST_NAME --invitation-expiration-in-hours 24
   ```

Loading next year's data works the same way from the admin page. Upload the requests file (and an updated list if it changed), then wait for the daily run or call the publish endpoint. With `REPORTING_YEAR` left empty the job publishes the previous calendar year, and until that year has data it keeps the earlier report on the page instead of replacing it with an empty one.

## Security notes

This deployment holds synthetic data only. It has never held protected health information and must not be used for real member data as configured.

- **Identity.** The Function uses its system-assigned managed identity for SQL, both storage accounts and Application Insights. SQL accepts Entra ID logins only, so the server has no SQL admin password. GitHub Actions signs in with OpenID Connect, so no Azure credential is stored in the repository. The `site` workflow reads the Static Web Apps deployment token from Azure at run time and masks it, so that token is never stored in GitHub either.
- **Least privilege in the database.** The Function's identity is a contained database user with `db_datareader` and `db_datawriter`, nothing more. When the job reads requests it selects only the columns the calculation needs, never `member_id`.
- **Only totals are public.** The `public` container allows anonymous reads of individual blobs but not listing, and the job writes nothing there except the report files. Request rows stay in SQL, where only the Function's identity and the Entra admin can read them. Loaded CSVs in `processed` are deleted after 30 days by a lifecycle rule.
- **Two storage accounts on purpose.** Shared key access is an account-wide switch. It is off for the account that holds the Functions host data and the public container. It is on only for the intake account, because the upload API needs it.
- **Upload API trade-off.** Static Web Apps managed functions cannot use a managed identity, so the API reads a connection string from an app setting. Bicep fills it with a service SAS rather than the account key. It works only over HTTPS, only on the `incoming` container, only to create new blobs, and expires after a year (`uploadSasValidity`). A leaked token could still drop a well-formed file that the daily job would load, which is why the token is this narrow. Rotating the intake account's key1, which signs it, revokes the token at once, and rerunning the `infra` workflow issues a new one. For production, move to the Static Web Apps Standard plan with a linked Function App that has its own managed identity. That removes the SAS entirely, and shared key access can then be turned off on the intake account too.
- **SQL network access.** A Flex Consumption app without VNet integration has no fixed outbound address, so the server allows Azure services. Every connection still needs an Entra token. A production setup would put the Function in a VNet and reach SQL and storage through private endpoints with public access disabled.
- **Routes and headers.** `staticwebapp.config.json` protects `/admin` and every `/api` route with the `admin` role, sends anonymous visitors to the Entra sign-in, returns 404 for GitHub and X sign-in, and sets a Content-Security-Policy with `frame-ancestors 'none'`, plus `X-Content-Type-Options`, `Referrer-Policy` and related headers. On top of that, the upload API checks the role itself. Every element on the page is built with `textContent`, so nothing in the data file can inject markup.

What a real plan would add before going live.

- A HIPAA business associate agreement with Microsoft, with each service confirmed as in scope.
- Static Web Apps Standard, which carries an SLA (the Free plan has none) and supports private endpoints and a linked Function App.
- Azure Front Door with a web application firewall in front of the site.
- Private endpoints for SQL and storage, VNet integration for the Function, and public network access turned off.
- Microsoft Defender for Cloud, diagnostic settings on every resource, and a custom domain for the public page.

## Monitoring

Application Insights watches both halves of the system. Standard availability tests load the public page and the published `metrics.json` every 15 minutes from South Central US, North Central US and East US, and an alert fires when two locations fail. Function logs go to the same resource with Entra authentication, and local authentication on the resource is off. After each successful publish the job logs a line starting with `PA_METRICS_PUBLISHED`, and a log alert fires if no such line appears for 26 hours. That alert fires once after the first deployment, until the first publish. A metric alert warns when less than 10 percent of the month's free SQL vCore seconds remain. Set `alertEmail` to have any of these sent by email.

## Cost

At Nov 17, 2026 list prices for Central US from the Azure Retail Prices API, the two standard availability tests, run from three locations every 15 minutes, come to 17,520 runs a month at $0.00056 each, about $9.81. The rest fits a free allowance or bills on usage, as listed below. For another region or other usage, use the [Azure pricing calculator](https://azure.microsoft.com/pricing/calculator/).

- Static Web Apps runs on the Free plan, which includes 100 GB of bandwidth a month according to Microsoft's quota page.
- Azure SQL Database runs on the free offer. Microsoft documents 100,000 vCore seconds, 32 GB of data and 32 GB of backup storage free each month per database, for up to 10 databases per subscription. After 15 idle minutes the free database pauses, and with `AutoPause` it stays paused for the rest of the month once the allowance is used. Even then the public page keeps working, because it reads the last published file from storage.
- The `warm-up` workflow keeps the database awake for a demo. It calls the health check with the database probe every 10 minutes on November 25 and December 2, 2026, from 4:00 PM to 10:50 PM Central, and it also runs by hand from the Actions tab. It reads the function key at run time through the same OpenID Connect sign-in as the other workflows, so no key is stored. One evening awake uses about 13,000 of the month's 100,000 free vCore seconds, assuming the database idles at its 0.5 vCore minimum.
- Flex Consumption bills the Function for executions and memory time while it runs. Here it runs once a day with an instance ceiling of 10.
- Storage, Log Analytics ingestion (capped at 1 GB a day here), standard availability tests and alert rules all bill on usage. Microsoft's availability test documentation notes that standard tests incur charges, so the frequency is a template parameter (`availabilityTestFrequency`) and the three locations are listed in `infra/modules/alerts.bicep`.

## Limitations

- ODBC Driver 18 for SQL Server is present in Microsoft's Azure Functions Python 3.11 container image, where the loader and schema were tested against SQL Server 2022. Flex Consumption runs on its own image, so check `/api/health` after the first deployment; it lists the installed drivers.
- Partial approvals and withdrawn requests are not in the data model. A real plan would need to decide where those count.
- Upload tokens expire after the validity period. When that happens the upload page says so, and rerunning the `infra` workflow issues a new one.
