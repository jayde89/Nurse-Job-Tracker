#!/usr/bin/env python3
"""
Daily scan runner.

  python3 run_scan.py            full scan, write digest + csv
  python3 run_scan.py --quick    skip detail fetches (fast, no classification)

Pipeline:
    adapters -> title prefilter -> geo filter -> detail fetch
             -> requirement classifier -> dedupe against seen.json
             -> digest.html + postings.csv

State lives in state/seen.json so "new since last scan" is real across runs.
Run it three times a day; anything already seen stays in the CSV but drops
out of the New section.

Suppression is narrow on purpose. Two things are hidden: ACUTE_REQUIRED,
and titles carrying a graded Level II+ rung ("Registered Nurse II"), which
is the grade above the one a new graduate is hired into. Everything else
reaches you, ranked, with the requirement sentence attached.

The Level II rule is a deliberate exception to "bias toward showing too
much", made at the user's request after the graded roles crowded out the
usable ones. It is safe to the extent that the grade and the entry-level
buckets never coincided in live data -- if that stops being true, this is
the rule to re-examine first.
"""

from __future__ import annotations

__version__ = "0.1.0"

import csv
import json
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import adapters
import classifier as C
import geo
import highlights
import mobile_page
import ranking

STATE_DIR = "state"
SEEN_PATH = os.path.join(STATE_DIR, "seen.json")
SOURCES_PATH = os.path.join(STATE_DIR, "sources.json")
LEDGER_PATH = "applications.csv"

LEDGER_FIELDS = ["Key", "Status", "Applied On", "Notes", "Bucket", "Tier",
                 "Title", "Details", "Employer", "Location", "Drive time",
                 "Setting", "Requirement evidence", "Posted", "First seen", "Last seen",
                 "Marked active", "URL"]

# ── what a status means to the dashboard ─────────────────────────────
# You set Status by hand. The scanner only ever writes "unapplied" on a
# brand-new row, or "closed" when a posting disappears while you had not
# applied to it.
#
#   ACTIVE    an application in flight. It is remembered for as long as it
#             stays in flight, it gets its own section, and it comes OFF
#             every list of jobs to apply to — you already did.
#   ARCHIVED  done with. Off the main page, still in the ledger. "closed"
#             is the scanner's own: the posting stopped appearing.
#   OPEN      still a candidate. This is the only state that belongs in
#             "Worth applying to now".
#
# Anything unrecognised is treated as OPEN, so a typo in the CSV shows the
# job to you again rather than silently swallowing it.
ACTIVE_STATUS = {"applied", "pending", "interviewing", "offer"}
# "not relevant" is what the phone page's Pass button and sync_marks.py
# write; "pass" and "not interested" are the words he uses in chat. Before
# these were listed here a passed job counted as OPEN (unrecognised) and
# came straight back as a job to apply to.
ARCHIVED_STATUS = {"rejected", "declined", "withdrawn", "closed",
                   "not relevant", "pass", "not interested"}

# Most-advanced first, so an offer never sorts below a bare "applied".
ACTIVE_ORDER = {"offer": 0, "interviewing": 1, "pending": 2, "applied": 3}

# The ones you set yourself when an application ends. "closed" is excluded:
# it means the posting vanished while you had not applied, which is not
# something you did and does not belong in a list of your outcomes.
FINISHED_STATUS = {"rejected", "declined", "withdrawn"}


def _age_days(posted: str):
    """Days since the posting went up, or None when it does not say."""
    # Note the import style at the top of this file: `datetime` here is
    # the class, not the module, so .date.fromisoformat does not exist.
    try:
        d = datetime.fromisoformat((posted or "")[:10]).date()
    except Exception:
        return None
    return (datetime.now(timezone.utc).date() - d).days


def normalize_status(value) -> str:
    """A blank Status is an unapplied one. Case and spacing never matter."""
    return (value or "").strip().lower() or "unapplied"


def is_active(value) -> bool:
    """An application in flight."""
    return normalize_status(value) in ACTIVE_STATUS


def is_open(value) -> bool:
    """Still worth showing you as something to apply to."""
    return normalize_status(value) not in (ACTIVE_STATUS | ARCHIVED_STATUS
                                           | FINISHED_STATUS)


def active_applications(ledger) -> list:
    """
    Your applications in flight, read from the LEDGER rather than from the
    postings this scan happened to return.

    That distinction is the whole difference between a tracker and a list.
    A posting you applied to is among the likeliest to disappear — the
    employer fills it, or pulls it down while they interview — and this
    section used to be built from the scan's own results, so the moment
    that happened your application dropped off the dashboard entirely. The
    row was still sitting in applications.csv; nothing put it in front of
    you. An application in progress is exactly the thing a job tracker must
    not forget.
    """
    rows = [r for r in ledger.values() if is_active(r.get("Status"))]
    rows.sort(key=lambda r: (
        ACTIVE_ORDER.get(normalize_status(r.get("Status")), 9),
        r.get("Applied On") or r.get("Marked active") or "",
        r.get("Employer") or ""))
    return rows


OTHER_APPLICATIONS_PATH = "other_applications.json"


def load_other_applications(path: str = OTHER_APPLICATIONS_PATH) -> list:
    """
    Applications the scan cannot see: civil-service lists, state jobs,
    anything not on a board this repo reads. Kept by hand (or by Claude,
    when he says he applied somewhere) as a JSON list of
    {"employer": ..., "role": ...}.

    A missing or broken file is an empty list, never a failed scan: this
    is a convenience box, and the job list matters more.
    """
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out = []
    for d in data:
        if isinstance(d, dict) and (d.get("employer") or d.get("role")):
            out.append({"employer": str(d.get("employer") or ""),
                        "role": str(d.get("role") or "")})
    return out


def page_applications(ledger, other=None) -> list:
    """
    The phone page's "Your applications" box: employer and role only,
    because the page is public. Ledger rows in flight first, then the
    hand-kept ones, with exact repeats dropped.
    """
    rows = [{"employer": r.get("Employer") or "", "role": r.get("Title") or ""}
            for r in active_applications(ledger)]
    rows += load_other_applications() if other is None else other
    seen, out = set(), []
    for r in rows:
        k = (r["employer"].strip().lower(), r["role"].strip().lower())
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def finished_applications(ledger) -> list:
    rows = [r for r in ledger.values()
            if normalize_status(r.get("Status")) in FINISHED_STATUS]
    rows.sort(key=lambda r: (r.get("Applied On") or r.get("Marked active") or "",
                             r.get("Employer") or ""), reverse=True)
    return rows


def applied_on(row) -> str:
    """
    The date to show beside an application.

    "Applied On" is yours and the scanner never writes it — but you are
    usually marking a job applied by editing a CSV on a phone, where typing
    a date as well is exactly the step that gets skipped. So the scanner
    keeps its own "Marked active": the first scan at which it saw the row
    in an active status. Yours wins when you filled it in.
    """
    return (row.get("Applied On") or "").strip() or (
        row.get("Marked active") or "").strip()


def still_listed(row, now) -> bool:
    """Was this posting in the scan that just ran?"""
    return (row.get("Last seen") or "") == now

# Which postings are the day's action list is decided by the phone page's
# tier rule (mobile_page.group_for), not by the bucket alone, so that the
# digest, the phone page and the alert email always agree.
#
# History: until 2026-09-19 the action list was the buckets
# ("STAFF_NURSE_I", "NO_EXPERIENCE"). That day it was flipped to
# ("ACUTE_REQUIRED", "LEVEL_II_TITLE") on the reading that the search had
# become an acute-care hunt, which put 344 jobs needing acute experience
# under a heading that still said "Level I or no experience required".
# 2026-10-31: Jayde confirmed the target is jobs open to them now — Level I,
# new grad or residency, no experience required, basic non-acute
# experience — with 6-12 months of general experience as "Reachable soon".
# See "Who this is for" in CLAUDE.md before changing this again.


@dataclass
class Digest:
    """Everything the two renderers draw, decided once in build()."""
    shown: list
    top: list           # open to you now and unapplied — the action list
    new: list           # new since last scan, unapplied
    watch: list         # not yet: needs acute experience or more years
    active: list        # ledger rows: applications in flight
    finished: list      # ledger rows: rejected / declined / withdrawn
    review: list
    hidden: int
    now: str
    sources: dict        # state/sources.json as of this scan
    quick: bool = False
    soon: list = field(default_factory=list)   # reachable soon (B_soon)


BUCKET_LABEL = {
    "STAFF_NURSE_I": "Level I / new grad",
    "NO_EXPERIENCE": "No experience required",
    "UNCLEAR": "Requirements unclear",
    "GENERAL_EXPERIENCE": "Experience required, not acute",
    "ACUTE_REQUIRED": "Acute care required",
    "LEVEL_II_TITLE": "Level II role",
}
LABEL_BUCKET = {v: k for k, v in BUCKET_LABEL.items()}


def posting_from_ledger(row: dict):
    """
    An open ledger row as a Posting, for an employer this scan could not
    read. Only for display: it is never written back, never marked new, and
    never counted as seen.
    """
    key = row.get("Key") or ""
    employer, _, req = key.partition("::")
    p = adapters.Posting(employer=row.get("Employer") or employer,
                         req_id=req or key,
                         title=row.get("Title") or "",
                         location=row.get("Location") or "",
                         url=row.get("URL") or "")
    raw = row.get("Bucket") or ""
    p.bucket = LABEL_BUCKET.get(raw, raw)
    p.evidence = row.get("Requirement evidence") or ""
    p.details = row.get("Details") or ""
    p.setting = row.get("Setting") or None
    p.drive_time_bucket = row.get("Drive time") or None
    p.tier = row.get("Tier") or ""
    p.is_new = False
    p.status = row.get("Status") or "unapplied"
    p.stale = (row.get("Last seen") or "")[:10]
    return p


def load_ledger() -> dict:
    try:
        with open(LEDGER_PATH, newline="") as f:
            return {r["Key"]: r for r in csv.DictReader(f) if r.get("Key")}
    except (OSError, KeyError):
        return {}


def save_ledger(ledger: dict) -> None:
    with open(LEDGER_PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LEDGER_FIELDS, extrasaction="ignore")
        w.writeheader()
        for row in ledger.values():
            w.writerow(row)


def load_seen() -> dict:
    try:
        with open(SEEN_PATH) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_seen(seen: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(SEEN_PATH, "w") as f:
        json.dump(seen, f, indent=1)


def load_sources() -> dict:
    """Per-source health from the last scan. A missing or malformed file
    (never scanned yet, or a hand-edit gone wrong) reads as empty rather
    than crashing the scan."""
    try:
        with open(SOURCES_PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_sources(sources: dict) -> None:
    """Same shape as save_seen, but atomic: a scan killed mid-write must
    never leave state/sources.json truncated for the next run to read."""
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = SOURCES_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(sources, f, indent=1)
    os.replace(tmp, SOURCES_PATH)


def scan(fetch_details=True):
    rows, review = [], []
    prev_sources = load_sources()
    sources = {}
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for ad in adapters.ADAPTERS:
        name = getattr(ad, "employer", type(ad).__name__)
        adapter_name = type(ad).__name__
        # Class name alone isn't unique — WorkdayCXS is instantiated once
        # per hospital system — so the source id pairs it with the
        # employer, which is what jayde-os keys its "check manually" list
        # on.
        source_id = f"{adapter_name}:{name}"
        try:
            listings = ad.fetch_listings()
        except Exception as e:                              # noqa: BLE001
            print(f"  !! {name}: {e}")
            sources[source_id] = {
                "employer": name,
                "adapter": adapter_name,
                "status": "failed",
                "error": str(e),
                "listings": 0,
                "in_range": 0,
                "checked_at": checked_at,
                "last_success": prev_sources.get(source_id, {}).get("last_success"),
                "covered": [],
            }
            continue

        passed = [p for p in listings if adapters.title_passes(p.title)]
        in_range, needs_review, too_far = geo.partition(passed)
        print(f"  {name}: {len(listings)} listings -> {len(passed)} nurse "
              f"-> {len(in_range)} in range ({len(too_far)} far, "
              f"{len(needs_review)} review)")
        sources[source_id] = {
            "employer": name,
            "adapter": adapter_name,
            "status": "ok",
            "error": None,
            "listings": len(listings),
            "in_range": len(in_range),
            "checked_at": checked_at,
            "last_success": checked_at,
        }
        # Which employers this source actually read end to end. An adapter
        # that fans out over several — NEOGOV over county agencies, Radancy
        # over city pages — says so itself; one that reads a single employer
        # reached it by definition, because getting here means
        # fetch_listings() returned. Recorded on the source rather than
        # returned, because scan()'s (rows, review) shape is unpacked
        # positionally by jayde-os and is not ours to change.
        reached = (ad.covered_employers() if hasattr(ad, "covered_employers")
                   else {name})
        managed = (ad.all_employers() if hasattr(ad, "all_employers")
                   else {name})
        sources[source_id]["covered"] = sorted(reached)
        # A source can fail in part. NEOGOV reads eleven county and city
        # agencies through one adapter; when five of them time out it still
        # returns the other six and still counts as "ok", which is how a
        # two-day outage at Contra Costa went unreported. Name the gap.
        missed = sorted(managed - reached)
        if missed:
            sources[source_id]["status"] = "degraded"
            sources[source_id]["missed"] = missed
            print(f"     !! {name}: degraded — no listing read for "
                  f"{', '.join(missed)}")

        for p in in_range:
            if fetch_details:
                try:
                    p = ad.fetch_detail(p)
                except Exception as e:                      # noqa: BLE001
                    print(f"     detail failed {p.req_id}: {e}")
            v = C.classify(p.title, p.description)
            p.bucket, p.evidence, p.why = v.bucket, v.evidence, v.reason
            # What the job actually is — facility, setting, hours, pay — so
            # a row reading "RN" is still triageable without opening it.
            p.details = highlights.summarize(p)
            rows.append(p)
        review.extend(needs_review)
    save_sources(sources)
    return rows, review


def build(rows, review, quick=False):
    seen = load_seen()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Jayde, 2026-09-09 and again 2026-12-31: no Staff Nurse II role should
    # reach him. A Level II+ grade in the title is not a job he can apply
    # to, and listing it in the "watch" section behind a toggle still read
    # as the tracker handing him Staff Nurse II jobs. Hidden entirely:
    # never on the page, never in DIGEST.md, never in an alert email —
    # still in the ledger history, never counted closed (live is `rows`).
    hide_keys = {p.key for p in rows if C.title_is_grade_ii(p.title)}
    shown = [p for p in rows
             if p.bucket in C.SHOW and p.key not in hide_keys]
    hidden = len(rows) - len(shown)
    for p in shown:
        p.is_new = p.key not in seen
    shown.sort(key=lambda p: (not p.is_new, C.RANK.get(p.bucket, 9),
                              p.drive_time_bucket or "zz", p.employer))

    new = [p for p in shown if p.is_new]

    # ---- application ledger -------------------------------------------
    # APPEND-ONLY. The scanner may add rows and may update the posting's own
    # details, but it must never touch Status / Applied On / Notes — those
    # are yours. An earlier version opened this file in "w" mode and would
    # have wiped your tracking three times a day.
    ledger = load_ledger()
    for p in shown:
        # The tier is the reading order the phone page uses. Computed here,
        # where the posting's own evidence sentence is still in scope —
        # reconstructing it later from the Bucket column alone is provably
        # wrong (it promoted a Nurse Midwife into "apply now" and hid nine
        # ED jobs), so it is written down rather than re-derived.
        p_tier = mobile_page.tier_for(
            BUCKET_LABEL.get(p.bucket, p.bucket) or "",
            setting=getattr(p, "setting", "") or "",
            evidence=p.evidence or "",
            title=p.title)
        # Kept on the posting too: the digest groups by it below, and it
        # must be the same value the ledger and the phone page carry.
        p.tier = p_tier
        row = ledger.get(p.key)
        if row is None:
            ledger[p.key] = {
                "Key": p.key, "Status": "unapplied", "Applied On": "",
                "Notes": "", "Bucket": BUCKET_LABEL.get(p.bucket, p.bucket),
                "Tier": p_tier,
                "Title": p.title, "Details": getattr(p, "details", ""),
                "Employer": p.employer,
                "Location": p.location, "Drive time": p.drive_time_bucket or "",
                "Setting": getattr(p, "setting", "") or "",
                "Requirement evidence": (p.evidence or "")[:300],
                "Posted": p.posted_date or "", "First seen": now,
                "Last seen": now, "URL": p.url,
            }
        else:
            # Refresh what the employer controls; leave your columns alone.
            row.update({
                "Bucket": BUCKET_LABEL.get(p.bucket, p.bucket),
                "Tier": p_tier,
                "Title": p.title, "Details": getattr(p, "details", ""),
                "Location": p.location,
                "Drive time": p.drive_time_bucket or "",
                "Setting": getattr(p, "setting", "") or "",
                "Requirement evidence": (p.evidence or "")[:300],
                "Last seen": now, "URL": p.url,
            })

    # A posting that stops appearing has closed. Flag it rather than deleting
    # it, so an application you already sent keeps its history.
    #
    # "live" is every posting this scan CLASSIFIED, not every posting it
    # showed. Those are different sets the moment anything is suppressed,
    # and reading it off `shown` meant "we stopped displaying this" was
    # recorded as "the employer took it down". Hiding graded Level II
    # titles would have marked 66 still-open roles closed on the next scan
    # and written that into your ledger, where closed rows never come back.
    live = {p.key for p in rows}

    # And "the source stopped listing it" is not the same as "we could not
    # read the source". `covered` holds only the employers whose listing
    # this scan read end to end, so an employer that timed out has none of
    # its rows touched.
    #
    # This is the second half of the same invariant and it was missing.
    # On 2026-09-08 and 09-09 governmentjobs.com timed out for five of six
    # agencies; the NEOGOV adapter still returned the sixth, so it counted
    # as a healthy source, and eleven still-open postings were marked
    # closed — six of them Contra Costa Regional Medical Center RN roles
    # that were verified live the next day. It is read back out of
    # state/sources.json, which scan() has just written. A missing or empty
    # "covered" — an older sources.json, or a source that failed — closes
    # nothing, because the failure this guards against is silent and
    # permanent while the cost of skipping a close is one stale row until
    # the next scan.
    covered = set()
    for rec in load_sources().values():
        covered.update(rec.get("covered") or [])
    for key, row in ledger.items():
        if key in live or row.get("Employer") not in covered:
            continue
        if is_open(row.get("Status")):
            row["Status"] = "closed"

    # A posting that comes back reopens. "closed" is the scanner's own
    # status — the one state in ARCHIVED_STATUS that you never set — so
    # clearing it cannot overwrite a decision you made, and every other
    # archived status is left exactly alone. Without this, any row wrongly
    # closed by an outage stays invisible forever even after the source
    # recovers, which is what happened to the eleven rows above.
    for p in rows:
        row = ledger.get(p.key)
        if row is not None and normalize_status(row.get("Status")) == "closed":
            row["Status"] = "unapplied"

    # An employer this scan could not read keeps its open rows on the page,
    # marked with the date they were last confirmed. They used to vanish:
    # on 2026-12-26, 31 of 76 apply-now rows were missing from the page (9
    # Seton STAFF NURSE I among them) only because their source failed.
    # These rows are never written back, never marked new, never seen.
    carried = []
    for key, row in ledger.items():
        if key in live or row.get("Employer") in covered:
            continue
        if not is_open(row.get("Status")):
            continue
        # A carried row skips the grade-II hide above (it never went through
        # `rows`), so two Seton "*STAFF NURSE II" rows on 2026-12-31 came
        # back through this path. Hide them here too.
        if C.title_is_grade_ii(row.get("Title") or ""):
            continue
        carried.append(posting_from_ledger(row))
    if carried:
        print(f"  carried forward {len(carried)} open rows from employers "
              f"not read this scan")

    # Remember when an application became active. This is a scanner-owned
    # column: "Applied On" is yours and is never written here, but it is
    # also the field that gets skipped when you are editing a CSV on a
    # phone, and the dashboard needs a date to sort by and to show. Written
    # once, on the first scan that sees the row active, and cleared only if
    # you put the row back to unapplied.
    for row in ledger.values():
        if is_active(row.get("Status")):
            if not (row.get("Marked active") or "").strip():
                row["Marked active"] = now[:10]
        elif is_open(row.get("Status")):
            row["Marked active"] = ""

    save_ledger(ledger)

    for p in shown:
        p.status = ledger[p.key]["Status"]

    # A job you have applied to is not a job to apply to. Everything you
    # have marked — active or finished — comes off the lists below and
    # lives in its own section, which is what "remove it from the main
    # page" means. Nothing here is ever dropped, only moved.
    open_shown = [p for p in shown if is_open(getattr(p, "status", ""))] + carried
    new_open = [p for p in new if is_open(getattr(p, "status", ""))]

    # Three groups, the same three the phone page uses, so the counts on
    # both pages and in the alert email match:
    #   top   — open to you now (Level I, new grad, no experience, basic
    #           non-acute experience; skilled nursing ranks below hospital)
    #   soon  — reachable soon: 6-12 months of general experience
    #   watch — not yet: acute or specialty experience, or years of it
    # Each group is complete. A new posting is in its group AND in "New
    # since last scan", so a group's count never depends on when the
    # posting first appeared.
    def by_tier(items):
        return sorted(items, key=lambda p: (
            mobile_page.TIER_RANK.get(getattr(p, "tier", ""), 99),
            not getattr(p, "is_new", False),
            p.drive_time_bucket or "zz", p.employer))

    def group(p):
        return mobile_page.group_for(getattr(p, "tier", ""))

    top = by_tier([p for p in open_shown if group(p) == "now"])
    soon = by_tier([p for p in open_shown if group(p) == "soon"])
    watch = by_tier([p for p in open_shown if group(p) == "notyet"])

    d = Digest(shown=shown, top=top,
               # "New since last scan" is read as a list to act on, and it
               # sat directly under "Worth applying to now" — so every new
               # Staff Nurse II posting landed in it (110 of the last 404
               # rows, 2026-12-26). A row he cannot apply to is already
               # listed in "Needs acute experience" / "Reachable soon";
               # this section is only the new things he can act on today.
               new=[p for p in new_open if group(p) == "now"],
               watch=watch, soon=soon,
               active=active_applications(ledger),
               finished=finished_applications(ledger),
               review=[p for p in review
                       if not C.title_is_grade_ii(getattr(p, "title", ""))],
               hidden=hidden, now=now,
               sources=load_sources(), quick=quick)

    html = render(d)

    # The repo is public and served by GitHub Pages, so the same HTML goes
    # to index.html: Pages serves index.html at the site root, and without
    # it the bare URL 404s and you have to remember to type /digest.html.
    # Written as a copy rather than a redirect so both paths keep working —
    # digest.html is what earlier commits and any saved bookmark point at.
    #
    # index.html is now the PHONE page. The desktop digest remains at
    # digest.html, unchanged and still linked from everywhere it was: the
    # site root is the thing he opens from a phone on a break, so the root
    # should be the page built for that, not a dense three-column table he
    # has to pinch-zoom.
    with open("digest.html", "w") as f:
        f.write(html)

    mobile_rows = [{
        "key": p.key,
        "title": p.title,
        "employer": p.employer,
        "location": p.location,
        "drive": p.drive_time_bucket or "",
        "details": getattr(p, "details", ""),
        "setting": getattr(p, "setting", "") or "",
        "evidence": (p.evidence or "")[:300],
        "url": p.url,
        "tier": ledger[p.key]["Tier"],
        "stale": getattr(p, "stale", "") or "",
        "age_days": _age_days(ledger[p.key].get("Posted", "")),
        # Days since the TRACKER first saw it. Drives the NEW badge.
        "seen_days": _age_days(ledger[p.key].get("First seen", "")),
    } for p in open_shown]
    # Ranking runs over the same rows the page renders, so the score and
    # the card can never disagree. It only reorders jobs he is already
    # eligible for; it never decides what he may apply to.
    ranking.rank(mobile_rows)
    with open("index.html", "w") as f:
        f.write(mobile_page.render_page(mobile_rows, now[:16].replace("T", " "),
                                        applications=page_applications(ledger)))

    # DIGEST.md still matters: GitHub renders Markdown on mobile without
    # waiting for a Pages build, and it is what the commit history shows as
    # a readable diff between scans. Pages is the nicer read; DIGEST.md is
    # the one that always works.
    with open("DIGEST.md", "w") as f:
        f.write(render_md(d))

    for p in shown:
        seen.setdefault(p.key, now)
    save_seen(seen)
    return shown, new


def render_md(d):
    def row(p):
        drive = p.drive_time_bucket or "?"
        ev = (p.evidence or "").replace("|", "/").replace("\n", " ")[:150]
        # The detail line rides in the Role cell rather than in a column of
        # its own: the table already carries six, and GitHub renders <br>
        # inside a cell on both the mobile and the desktop view.
        detail = (getattr(p, "details", "") or "").replace("|", "/")
        # The title needs the same treatment as the detail line and the
        # evidence, and did not have it. Adventist titles its postings
        # "RN | Full Time Regular | Dayshift | Telemetry 1", which put
        # three extra cells into the row and broke 13 rows of the digest
        # table into unreadable fragments.
        role = (f"[{(p.title or '').replace('|', '/')}]({p.url})"
                + (f"<br>{detail}" if detail else ""))
        return (f"| {drive} | {role} | {p.employer} | "
                f"{p.location} | {BUCKET_LABEL.get(p.bucket, p.bucket)} | {ev} |")

    head = ("| Drive | Role | Employer | Location | Requirements | Evidence |\n"
            "|---|---|---|---|---|---|")

    def table(items, empty):
        if not items:
            return f"_{empty}_"
        return head + "\n" + "\n".join(row(p) for p in items)

    def app_row(r):
        detail = (r.get("Details") or "").replace("|", "/")
        title = (r.get("Title") or "").replace("|", "/")
        role = (f"[{title}]({r.get('URL')})"
                + (f"<br>{detail}" if detail else ""))
        since = applied_on(r) or "—"
        # Whether the posting is still up is real information about an
        # application in flight: a listing that comes down is usually the
        # role being filled or frozen.
        last = (r.get("Last seen") or "")[:10]
        listing = ("still listed" if still_listed(r, d.now)
                   else f"not listed since {last}" if last else "not listed")
        return (f"| **{normalize_status(r.get('Status'))}** | {since} | {role} | "
                f"{r.get('Employer')} | {r.get('Location')} | {listing} |")

    def app_table(rows, empty):
        if not rows:
            return f"_{empty}_"
        return ("| Status | Since | Role | Employer | Location | Listing |\n"
                "|---|---|---|---|---|---|\n"
                + "\n".join(app_row(r) for r in rows))

    finished_line = "\n".join(
        f"- **{normalize_status(r.get('Status'))}** — [{r.get('Title')}]"
        f"({r.get('URL')}), {r.get('Employer')}"
        + (f" ({applied_on(r)})" if applied_on(r) else "")
        for r in d.finished[:20]) or "_Nothing closed out yet._"

    total_sources = len(d.sources)
    ok_sources = sum(1 for s in d.sources.values() if s.get("status") == "ok")
    failed_employers = sorted(s.get("employer", "?") for s in d.sources.values()
                               if s.get("status") == "failed")
    # Degraded is its own line, not folded into failed: a source that read
    # nine of eleven agencies is still telling you about nine, and calling
    # that "failed" would train you to ignore the word. What matters is
    # which employers went unread, so name them rather than the adapter.
    degraded = sorted({e for s in d.sources.values()
                       for e in (s.get("missed") or [])})
    sources_line = f"_Sources: {ok_sources}/{total_sources} ok_"
    if failed_employers:
        sources_line += f" — failed: {', '.join(failed_employers)}"
    if degraded:
        sources_line += f" — not read this scan: {', '.join(degraded)}"

    return f"""# Staff RN openings within two hours of Oakland

_Scanned {d.now.replace('T', ' ')[:16]} UTC. {len(d.shown)} shown._
{sources_line}

**{len(d.top)} you can apply to now** — Level I, new grad or residency, no
experience required, or basic experience that is not acute care, and not
already in your pile. {len(d.soon)} more are reachable soon (6 to 12 months
of general experience). {len(d.watch)} need acute experience or more years;
they are at the bottom, to watch, not to apply to.
{f"You have {len(d.active)} application{'s' if len(d.active) != 1 else ''} in progress."
 if d.active else "Nothing sent yet."}

## Worth applying to now — {len(d.top)}

Open to you today. Hospital roles come first; skilled nursing sits below
them, and postings that state no requirement come last.

{table(d.top, 'Nothing open to you right now.')}

## In progress — {len(d.active)}

Applications you have marked. These are kept here whatever happens to the
posting, and they no longer appear in the other lists.

{app_table(d.active, 'Nothing sent yet. Set Status to applied in applications.csv.')}

## New since last scan — {len(d.new)}

{table(d.new, 'Nothing new this run.')}

## Reachable soon — {len(d.soon)}

These ask for 6 to 12 months of general (not acute) nursing experience.
You reach a year in 2027, so they are close, but not today's list.

{table(d.soon, 'Nothing in reach soon.')}

## Needs acute experience — {len(d.watch)}

Acute or specialty-unit experience, a Level II or higher grade, or years
of experience. Kept here so every posting is recorded, not to apply to.

{table(d.watch, 'Nothing waiting.')}

## Closed out — {len(d.finished)}

{finished_line}

## Location needs checking — {len(d.review)}

{chr(10).join(f'- {p.title} — {p.employer}, {p.location}' for p in d.review[:20])
 or '_Every location resolved._'}

---

Each row shows the requirement sentence its verdict rests on. If a quote does
not support its label, the rule is wrong — that has happened six times in this
project. Read the quote before trusting the label.

**To track an application**, change its **Status** column in
`applications.csv`:

| Set it to | What happens |
|---|---|
| `applied`, `pending`, `interviewing`, `offer` | Moves to **In progress** and off every other list |
| `rejected`, `declined`, `withdrawn` | Moves to **Closed out** |
| `unapplied` | Comes back to the main lists |

The scanner never writes Status, Applied On or Notes. **Since** shows your
Applied On when you filled it in, and otherwise the date this scanner first
saw the row marked. A posting that stops appearing is marked `closed` only
if you had not applied to it — your applications are never overwritten.
"""


def render(d):
    shown, new, review, now, quick = d.shown, d.new, d.review, d.now, d.quick
    hidden = d.hidden

    def esc(s):
        return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))

    def card(p):
        cls = p.bucket.lower()
        flag = '<span class="new">new</span>' if getattr(p, "is_new", False) else ""
        drive = f'{esc(p.drive_time_bucket)} min' if p.drive_time_bucket else "&mdash;"
        return f"""
      <li class="job {cls}">
        <div class="meta"><span class="drive">{drive}</span>{flag}</div>
        <h3><a href="{esc(p.url)}">{esc(p.title)}</a></h3>
        {f'<p class="detail">{esc(getattr(p, "details", ""))}</p>' if getattr(p, "details", "") else ""}
        <p class="where">{esc(p.employer)} &middot; {esc(p.location)}</p>
        <p class="verdict">{esc(BUCKET_LABEL.get(p.bucket, p.bucket))}</p>
        <blockquote>{esc((p.evidence or '')[:260])}</blockquote>
      </li>"""

    def acard(r):
        """A card for a ledger row rather than a live posting."""
        status = normalize_status(r.get("Status"))
        last = (r.get("Last seen") or "")[:10]
        listing = ("still listed" if still_listed(r, now)
                   else f"not listed since {last}" if last else "not listed")
        since = applied_on(r)
        return f"""
      <li class="job app">
        <div class="meta"><span class="status">{esc(status)}</span>
          {f'<span class="since">since {esc(since)}</span>' if since else ""}
          <span class="listing">{esc(listing)}</span></div>
        <h3><a href="{esc(r.get('URL'))}">{esc(r.get('Title'))}</a></h3>
        {f'<p class="detail">{esc(r.get("Details"))}</p>' if r.get("Details") else ""}
        <p class="where">{esc(r.get('Employer'))} &middot; {esc(r.get('Location'))}</p>
        {f'<p class="notes">{esc(r.get("Notes"))}</p>' if r.get("Notes") else ""}
      </li>"""

    counts = {}
    for p in shown:
        counts[p.bucket] = counts.get(p.bucket, 0) + 1
    tally = " ".join(
        f'<span class="tally {b.lower()}">{n} {esc(BUCKET_LABEL[b].lower())}</span>'
        for b, n in sorted(counts.items(), key=lambda kv: C.RANK.get(kv[0], 9)))

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RN scan &mdash; {esc(now[:10])}</title>
<style>
  :root {{
    --ink:#12232e; --dim:#5a6b76; --line:#dfe5e8; --bg:#fbfcfc;
    --signal:#0b7285;          /* reserved: entry-level only */
    --watch:#8a6d1f;           /* unclear */
  }}
  *{{box-sizing:border-box}}
  body{{margin:0;background:var(--bg);color:var(--ink);
       font:16px/1.5 "Charter","Iowan Old Style",Georgia,serif;
       -webkit-font-smoothing:antialiased}}
  .wrap{{max-width:44rem;margin:0 auto;padding:2rem 1.25rem 5rem}}
  header{{border-bottom:2px solid var(--ink);padding-bottom:1rem;margin-bottom:1.5rem}}
  h1{{font-size:1.6rem;margin:0 0 .35rem;letter-spacing:-.01em}}
  .sub{{color:var(--dim);font-size:.9rem;margin:0}}
  .tallies{{margin:.9rem 0 0;font-size:.8rem;line-height:2}}
  .tally{{padding:.15rem .5rem;border:1px solid var(--line);border-radius:2px;
         background:#fff;color:var(--dim);white-space:nowrap}}
  .tally.staff_nurse_i,.tally.no_experience{{color:var(--signal);
         border-color:var(--signal)}}
  h2{{font-size:1rem;font-weight:600;margin:2.25rem 0 .75rem;
     padding-bottom:.35rem;border-bottom:1px solid var(--line)}}
  ul{{list-style:none;margin:0;padding:0}}
  .job{{padding:1rem 0 1.1rem;border-bottom:1px solid var(--line)}}
  .job h3{{font-size:1.05rem;margin:.15rem 0 .2rem;font-weight:600}}
  .job a{{color:inherit;text-decoration:none;
         border-bottom:1px solid rgba(18,35,46,.25)}}
  .job a:hover,.job a:focus{{border-bottom-color:var(--ink)}}
  .meta{{display:flex;gap:.6rem;align-items:baseline;font-size:.78rem;
        color:var(--dim);font-family:system-ui,sans-serif}}
  .drive{{font-variant-numeric:tabular-nums}}
  .new{{color:var(--signal);font-weight:600}}
  .detail{{margin:.15rem 0 .1rem;font-size:.86rem;color:var(--ink);
          font-family:system-ui,sans-serif}}
  .where{{margin:0;color:var(--dim);font-size:.88rem}}
  .verdict{{margin:.45rem 0 .3rem;font-size:.82rem;
           font-family:system-ui,sans-serif;color:var(--dim)}}
  .staff_nurse_i .verdict,.no_experience .verdict{{color:var(--signal);font-weight:600}}
  .unclear .verdict{{color:var(--watch)}}
  blockquote{{margin:.3rem 0 0;padding-left:.85rem;
             border-left:2px solid var(--line);color:var(--dim);
             font-size:.85rem}}
  .empty{{color:var(--dim);font-size:.9rem;padding:.5rem 0}}
  .note{{color:var(--dim);font-size:.85rem;margin:-.4rem 0 .6rem}}
  .job.app{{border-left:3px solid var(--signal);padding-left:.8rem}}
  .status{{color:var(--signal);font-weight:600;text-transform:uppercase;
          letter-spacing:.04em}}
  .since,.listing{{color:var(--dim)}}
  .notes{{margin:.35rem 0 0;font-size:.85rem;color:var(--ink)}}
  footer{{margin-top:3rem;padding-top:1rem;border-top:1px solid var(--line);
         color:var(--dim);font-size:.8rem}}
  a:focus-visible{{outline:2px solid var(--signal);outline-offset:3px}}
</style></head><body><div class="wrap">
<header>
  <h1>Staff RN openings within two hours of Oakland</h1>
  <p class="sub">Scanned {esc(now.replace('T',' ')[:16])} UTC &middot;
     {len(shown)} shown
     {f' &middot; {len(d.active)} application' + ('s' if len(d.active) != 1 else '') + ' in progress' if d.active else ''}
     {' &middot; quick mode, requirements not analysed' if quick else ''}</p>
  <p class="sub"><strong>{len(d.top)}</strong> to apply to now &middot;
     {len(d.soon)} reachable soon &middot; {len(d.watch)} need acute
     experience</p>
  <p class="tallies">{tally}</p>
</header>

<h2>Worth applying to now &mdash; {len(d.top)}</h2>
<p class="note">Open to you today. Hospital roles first, then skilled
nursing, then postings that state no requirement.</p>
<ul>{''.join(card(p) for p in d.top) or '<li class="empty">Nothing open to you right now.</li>'}</ul>

<h2>In progress &mdash; {len(d.active)}</h2>
<p class="note">Applications you have marked. Kept here whatever happens to
the posting, and gone from every other list.</p>
<ul>{''.join(acard(r) for r in d.active) or '<li class="empty">Nothing sent yet. Set Status in applications.csv once you apply.</li>'}</ul>

<h2>New since last scan &mdash; {len(new)}</h2>
<ul>{''.join(card(p) for p in new) or '<li class="empty">Nothing new this run.</li>'}</ul>

<h2>Reachable soon &mdash; {len(d.soon)}</h2>
<p class="note">These ask for 6 to 12 months of general (not acute) nursing
experience. You reach a year in 2027, so they are close, but not today&rsquo;s
list.</p>
<ul>{''.join(card(p) for p in d.soon) or '<li class="empty">Nothing in reach soon.</li>'}</ul>

<h2>Needs acute experience &mdash; {len(d.watch)}</h2>
<p class="note">Acute or specialty-unit experience, a Level II or higher
grade, or years of experience. Kept here so every posting is recorded, not
to apply to.</p>
<ul>{''.join(card(p) for p in d.watch) or '<li class="empty">Nothing waiting.</li>'}</ul>

<h2>Closed out &mdash; {len(d.finished)}</h2>
<ul>{''.join(acard(r) for r in d.finished[:20]) or '<li class="empty">Nothing closed out yet.</li>'}</ul>

<h2>Location needs checking &mdash; {len(review)}</h2>
<ul>{''.join(f'<li class="job"><h3>{esc(p.title)}</h3><p class="where">{esc(p.employer)} &middot; {esc(p.location)}</p></li>' for p in review[:20]) or '<li class="empty">Every location resolved.</li>'}</ul>

<footer>Set <strong>Status</strong> in applications.csv to
<code>applied</code>, <code>pending</code>, <code>interviewing</code> or
<code>offer</code> and the job moves to <strong>In progress</strong> and off
every other list; <code>rejected</code>, <code>declined</code> or
<code>withdrawn</code> moves it to <strong>Closed out</strong>;
<code>unapplied</code> brings it back. The scanner never writes Status,
Applied On or Notes. <em>Since</em> is your Applied On where you filled it
in, otherwise the date this scanner first saw the row marked. A posting that
disappears is marked closed only if you had not applied to it.<br><br>
Each posting shows the requirement sentence the verdict rests on.
If a quote does not support its label, the rule is wrong &mdash; the classifier
has been wrong before.</footer>
</div></body></html>"""


if __name__ == "__main__":
    if "--version" in sys.argv:
        print(f"nurse-job-tracker {__version__}")
        sys.exit(0)
    quick = "--quick" in sys.argv
    print(f"Scanning{' (quick)' if quick else ''}...")
    rows, review = scan(fetch_details=not quick)
    shown, new = build(rows, review, quick)
    print(f"\n{len(shown)} shown, {len(new)} new, "
          f"{len(rows) - len(shown)} hidden")
    print("wrote DIGEST.md, digest.html, index.html, applications.csv, "
          "state/seen.json")
