"""Generate a year of synthetic prior authorization requests for Lone Star Senior Health.

Everything here is invented: the plan, the contract number H9999, the members
and every rate. The codes are real CPT, HCPCS and revenue code numbers so the
list looks like a plan's list, but the descriptions are plain-language
summaries written for this project, and the volumes, approval rates and
timings are made-up parameters, not estimates of any real plan.

Output is deterministic for a given seed:

    python data/generate.py                      # 20,000 requests for 2025, seed 5350
    python data/generate.py --count 500 --seed 7 --out /tmp/small.csv
"""

from __future__ import annotations

import argparse
import bisect
import csv
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
PLAN_TZ = ZoneInfo("America/Chicago")

REQUEST_COLUMNS = (
    "request_id",
    "item_code",
    "item_name",
    "category",
    "request_type",
    "submitted_at",
    "decided_at",
    "initial_decision",
    "extended",
    "appealed",
    "appeal_outcome",
    "member_id",
)
ITEM_COLUMNS = ("item_code", "code_system", "item_name", "category", "effective_from", "effective_to")

LIST_START = date(2024, 1, 1)


@dataclass(frozen=True)
class CatalogItem:
    code: str
    code_system: str
    name: str
    category: str
    weight: float  # relative request volume
    approval: float  # chance the initial determination is an approval
    expedited: float  # relative chance a request is expedited, rescaled below
    extension: float  # relative chance a standard review is extended, rescaled below
    appeal: float  # chance a denial is appealed
    overturn: float  # chance an appeal is decided in the member's favor
    effective_to: date | None = None


# Forty items across the categories a Medicare Advantage list usually covers.
CATALOG: tuple[CatalogItem, ...] = (
    CatalogItem("70553", "CPT", "MRI of the brain, without and then with contrast", "Advanced imaging", 6.0, 0.94, 0.12, 0.6, 0.08, 0.70),
    CatalogItem("72148", "CPT", "MRI of the lower back (lumbar spine), without contrast", "Advanced imaging", 7.0, 0.91, 0.06, 0.6, 0.08, 0.65),
    CatalogItem("73721", "CPT", "MRI of a leg joint such as the knee, without contrast", "Advanced imaging", 5.0, 0.92, 0.05, 0.6, 0.07, 0.65),
    CatalogItem("71250", "CPT", "CT scan of the chest, without contrast", "Advanced imaging", 4.0, 0.95, 0.15, 0.5, 0.06, 0.70),
    CatalogItem("74177", "CPT", "CT scan of the abdomen and pelvis, with contrast", "Advanced imaging", 6.0, 0.95, 0.18, 0.5, 0.06, 0.70),
    CatalogItem("75574", "CPT", "CT angiography of the heart arteries (coronary CTA)", "Advanced imaging", 2.0, 0.88, 0.08, 0.8, 0.10, 0.60),
    CatalogItem("78815", "CPT", "PET/CT scan from the base of the skull to mid-thigh", "Advanced imaging", 3.0, 0.90, 0.20, 0.8, 0.12, 0.70),
    CatalogItem("95810", "CPT", "Overnight sleep study in a sleep lab", "Sleep studies", 2.0, 0.85, 0.02, 1.0, 0.10, 0.60),
    CatalogItem("95811", "CPT", "Overnight sleep study in a lab with CPAP adjustment", "Sleep studies", 1.2, 0.87, 0.02, 1.0, 0.10, 0.60),
    CatalogItem("G0399", "HCPCS", "Home sleep apnea test", "Sleep studies", 2.5, 0.96, 0.02, 0.4, 0.05, 0.60),
    CatalogItem("K0823", "HCPCS", "Power wheelchair, group 2 standard", "Durable medical equipment", 0.8, 0.68, 0.05, 2.5, 0.30, 0.60),
    CatalogItem("K0856", "HCPCS", "Power wheelchair, group 3 with a single power option", "Durable medical equipment", 0.6, 0.62, 0.05, 2.5, 0.32, 0.58),
    CatalogItem("E0601", "HCPCS", "CPAP machine for sleep apnea", "Durable medical equipment", 2.5, 0.92, 0.04, 0.8, 0.10, 0.70),
    CatalogItem("E0260", "HCPCS", "Semi-electric hospital bed with mattress", "Durable medical equipment", 1.0, 0.88, 0.25, 1.0, 0.15, 0.65),
    CatalogItem("E2402", "HCPCS", "Wound vacuum pump (negative pressure wound therapy)", "Durable medical equipment", 0.8, 0.84, 0.30, 1.2, 0.18, 0.65),
    CatalogItem("E0784", "HCPCS", "External insulin infusion pump", "Durable medical equipment", 0.6, 0.86, 0.05, 1.5, 0.20, 0.70),
    CatalogItem("L5856", "HCPCS", "Microprocessor-controlled prosthetic knee", "Prosthetics and orthotics", 0.2, 0.70, 0.03, 2.5, 0.35, 0.60),
    CatalogItem("0023", "Revenue code", "Home health care, start of an episode of care", "Home health", 5.0, 0.93, 0.25, 0.8, 0.12, 0.70),
    CatalogItem("G0299", "HCPCS", "Home visits by a registered nurse", "Home health", 3.0, 0.94, 0.15, 0.6, 0.10, 0.70),
    CatalogItem("0022", "Revenue code", "Skilled nursing facility stay", "Post-acute facility care", 4.0, 0.90, 0.60, 0.8, 0.22, 0.62),
    CatalogItem("0024", "Revenue code", "Inpatient rehabilitation facility stay", "Post-acute facility care", 1.5, 0.78, 0.60, 1.2, 0.28, 0.55),
    CatalogItem("29881", "CPT", "Knee arthroscopy to repair or remove a torn meniscus", "Outpatient surgery", 1.5, 0.86, 0.03, 1.2, 0.15, 0.62),
    CatalogItem("63047", "CPT", "Lower back surgery to relieve pressure on nerves (laminectomy)", "Outpatient surgery", 1.0, 0.84, 0.05, 1.5, 0.18, 0.60),
    CatalogItem("22551", "CPT", "Neck spine fusion with disc removal (ACDF)", "Outpatient surgery", 0.8, 0.85, 0.05, 1.5, 0.18, 0.60),
    CatalogItem("63650", "CPT", "Spinal cord stimulator trial, lead placement", "Outpatient surgery", 0.5, 0.80, 0.02, 2.0, 0.20, 0.60),
    CatalogItem("15823", "CPT", "Upper eyelid surgery for drooping lids (blepharoplasty)", "Outpatient surgery", 0.6, 0.72, 0.01, 1.5, 0.10, 0.50),
    CatalogItem("27447", "CPT", "Total knee replacement", "Joint replacement", 1.5, 0.94, 0.02, 1.0, 0.15, 0.65),
    CatalogItem("27130", "CPT", "Total hip replacement", "Joint replacement", 1.2, 0.94, 0.04, 1.0, 0.15, 0.65),
    CatalogItem("64635", "CPT", "Radiofrequency nerve ablation for lower back pain", "Pain management", 1.5, 0.82, 0.01, 1.2, 0.15, 0.55),
    CatalogItem("81162", "CPT", "BRCA1 and BRCA2 gene test for inherited breast and ovarian cancer risk", "Genetic testing", 0.8, 0.80, 0.04, 3.0, 0.12, 0.60),
    CatalogItem("81519", "CPT", "Breast cancer gene expression test (21-gene recurrence score)", "Genetic testing", 0.4, 0.92, 0.10, 2.0, 0.12, 0.65),
    CatalogItem("81479", "CPT", "Unlisted molecular pathology test", "Genetic testing", 0.5, 0.55, 0.03, 3.5, 0.10, 0.45),
    CatalogItem("77385", "CPT", "Intensity-modulated radiation therapy (IMRT) treatment", "Radiation therapy", 1.2, 0.93, 0.25, 1.0, 0.15, 0.70),
    CatalogItem("77373", "CPT", "Stereotactic body radiation therapy (SBRT) treatment", "Radiation therapy", 0.4, 0.90, 0.25, 1.5, 0.18, 0.65),
    CatalogItem("77520", "CPT", "Proton beam radiation treatment", "Radiation therapy", 0.2, 0.60, 0.20, 3.5, 0.40, 0.50),
    CatalogItem("93798", "CPT", "Cardiac rehabilitation session with heart monitoring", "Rehabilitation", 1.5, 0.97, 0.02, 0.4, 0.05, 0.70, date(2025, 6, 30)),
    CatalogItem("97110", "CPT", "Outpatient physical therapy exercises, after the first 12 visits", "Rehabilitation", 3.0, 0.90, 0.02, 0.8, 0.08, 0.60),
    CatalogItem("90867", "CPT", "Transcranial magnetic stimulation for depression, first treatment", "Behavioral health", 0.4, 0.75, 0.05, 1.5, 0.20, 0.55),
    CatalogItem("G0277", "HCPCS", "Hyperbaric oxygen therapy, per 30 minutes", "Other services", 0.3, 0.70, 0.20, 1.5, 0.20, 0.55),
    CatalogItem("A0428", "HCPCS", "Scheduled non-emergency ambulance trip (basic life support)", "Other services", 1.0, 0.80, 0.15, 1.0, 0.15, 0.55),
)

TARGET_EXPEDITED_SHARE = 0.15
TARGET_EXTENSION_SHARE = 0.03  # of standard requests
EXPEDITED_APPROVAL_LIFT = 0.02
EXTENDED_APPROVAL_FACTOR = 0.85

MEMBER_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _rescale(values: list[float], weights: list[float], target: float) -> list[float]:
    mean = sum(v * w for v, w in zip(values, weights)) / sum(weights)
    return [min(0.9, v * target / mean) for v in values]


def _day_weight(day: date) -> float:
    return {5: 0.15, 6: 0.10}.get(day.weekday(), 1.0)


def _submission_times(rng: random.Random, year: int, count: int) -> list[datetime]:
    """Receipt times in plan-local time, weighted toward weekdays and business hours."""
    days = [date(year, 1, 1) + timedelta(days=i) for i in range((date(year + 1, 1, 1) - date(year, 1, 1)).days)]
    cumulative = []
    running = 0.0
    for day in days:
        running += _day_weight(day)
        cumulative.append(running)
    times = []
    for _ in range(count):
        day = days[bisect.bisect_left(cumulative, rng.random() * running)]
        if rng.random() < 0.85:
            seconds = rng.randrange(8 * 3600, 18 * 3600)
        else:
            seconds = rng.randrange(0, 24 * 3600)
        local = datetime.combine(day, time(seconds // 3600, (seconds % 3600) // 60, seconds % 60), tzinfo=PLAN_TZ)
        times.append(local.astimezone(timezone.utc))
    return times


def _decision_delay(rng: random.Random, urgent: bool, extended: bool) -> timedelta:
    """Hours from receipt to determination.

    Expedited reviews mostly finish inside 72 hours. Standard reviews mostly
    finish within 7 days and nearly all within the 14 days allowed in 2025, with
    a thin tail of late decisions. Extended reviews use part of the extra 14
    days allowed, so they land between about 10 and 28 days.
    """
    if urgent:
        hours = min(rng.lognormvariate(math.log(22), 0.6), 240.0)
    elif extended:
        hours = rng.triangular(10 * 24, 28 * 24, 19 * 24)
    elif rng.random() < 0.10:
        hours = rng.uniform(0.5, 24.0)
    else:
        hours = min(rng.lognormvariate(math.log(4.5 * 24), 0.5), 30 * 24.0)
    return timedelta(seconds=round(hours * 3600))


def _appeal_decided_on(rng: random.Random, denied_at: datetime, urgent: bool) -> datetime:
    filed = denied_at + timedelta(days=rng.uniform(2, 60))
    review = timedelta(hours=rng.uniform(12, 72)) if urgent else timedelta(days=rng.uniform(5, 30))
    return filed + review


def _member_pool(rng: random.Random, size: int) -> list[str]:
    seen: set[str] = set()
    pool = []
    while len(pool) < size:
        token = "SYN-" + "".join(rng.choice(MEMBER_ALPHABET) for _ in range(8))
        if token not in seen:
            seen.add(token)
            pool.append(token)
    return pool


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate(count: int = 20_000, seed: int = 5350, year: int = 2025, as_of: date | None = None) -> list[dict[str, str]]:
    """Return ``count`` request rows sorted by submission time.

    ``as_of`` is the day the data was extracted for reporting. Appeals that
    would be decided after it are left open (appealed true, no outcome).
    """
    rng = random.Random(seed)
    as_of = as_of or date(year + 1, 2, 15)
    extract_moment = datetime.combine(as_of, time(0, 0), tzinfo=PLAN_TZ).astimezone(timezone.utc)

    weights = [item.weight for item in CATALOG]
    expedited_p = _rescale([item.expedited for item in CATALOG], weights, TARGET_EXPEDITED_SHARE)
    extension_p = _rescale([item.extension for item in CATALOG], weights, TARGET_EXTENSION_SHARE)

    submitted = sorted(_submission_times(rng, year, count))
    members = _member_pool(rng, max(1, int(count * 0.45)))

    rows = []
    for index, received in enumerate(submitted, start=1):
        # Draw only from items that were on the list on the day of receipt.
        local_day = received.astimezone(PLAN_TZ).date()
        active = [
            i for i, item in enumerate(CATALOG)
            if item.effective_to is None or local_day <= item.effective_to
        ]
        pick = rng.choices(active, weights=[weights[i] for i in active], k=1)[0]
        item = CATALOG[pick]

        urgent = rng.random() < expedited_p[pick]
        extended = (not urgent) and rng.random() < extension_p[pick]
        approval = item.approval + (EXPEDITED_APPROVAL_LIFT if urgent else 0.0)
        if extended:
            approval *= EXTENDED_APPROVAL_FACTOR
        approved = rng.random() < min(approval, 0.995)
        decided = received + _decision_delay(rng, urgent, extended)

        appealed = False
        outcome = ""
        if not approved and rng.random() < item.appeal:
            appealed = True
            if _appeal_decided_on(rng, decided, urgent) <= extract_moment:
                outcome = "approved" if rng.random() < item.overturn else "upheld"

        member = members[int(len(members) * rng.random() ** 1.6)]
        rows.append(
            {
                "request_id": f"PA-{year}-{index:06d}",
                "item_code": item.code,
                "item_name": item.name,
                "category": item.category,
                "request_type": "expedited" if urgent else "standard",
                "submitted_at": _iso(received),
                "decided_at": _iso(decided),
                "initial_decision": "approved" if approved else "denied",
                "extended": "true" if extended else "false",
                "appealed": "true" if appealed else "false",
                "appeal_outcome": outcome,
                "member_id": member,
            }
        )
    return rows


def item_rows() -> list[dict[str, str]]:
    return [
        {
            "item_code": item.code,
            "code_system": item.code_system,
            "item_name": item.name,
            "category": item.category,
            "effective_from": LIST_START.isoformat(),
            "effective_to": item.effective_to.isoformat() if item.effective_to else "",
        }
        for item in CATALOG
    ]


def write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic prior authorization requests.")
    parser.add_argument("--count", type=int, default=20_000)
    parser.add_argument("--seed", type=int, default=5350)
    parser.add_argument("--year", type=int, default=2025)
    parser.add_argument("--as-of", type=date.fromisoformat, help="extraction date (default: February 15 of the next year)")
    parser.add_argument("--out", type=Path, help="requests CSV (default: data/generated/pa_requests_<year>.csv)")
    parser.add_argument("--sample", type=Path, default=HERE / "sample.csv", help="first rows, committed to the repo")
    parser.add_argument("--sample-rows", type=int, default=200)
    parser.add_argument("--items-out", type=Path, default=HERE / "items_requiring_pa.csv")
    args = parser.parse_args(argv)

    rows = generate(args.count, args.seed, args.year, args.as_of)
    out = args.out or HERE / "generated" / f"pa_requests_{args.year}.csv"
    write_csv(out, REQUEST_COLUMNS, rows)
    write_csv(args.sample, REQUEST_COLUMNS, rows[: args.sample_rows])
    write_csv(args.items_out, ITEM_COLUMNS, item_rows())

    expedited = sum(r["request_type"] == "expedited" for r in rows)
    print(f"wrote {len(rows):,} requests to {out}")
    print(f"  expedited {expedited / len(rows):.1%}, standard {1 - expedited / len(rows):.1%}")
    print(f"wrote {min(args.sample_rows, len(rows))} sample rows to {args.sample}")
    print(f"wrote {len(CATALOG)} items to {args.items_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
