"""
The page he reads on his phone.

Published to GitHub Pages by every scan, so it is never older than the
last run. That is the whole point: the good interface used to be a file
on his Mac, generated from a frozen snapshot, and it went stale the moment
he walked away from the desk.

Why the tier is computed HERE and not downstream
------------------------------------------------
Reading order — "apply to this today" vs "not yet" — is the judgement the
page exists to deliver. It was computed once by a throwaway script and
then guessed at from the ledger's `Bucket` column, which does not carry
enough information: tried against real data that guess agreed only 264
times in 419, promoting a Nurse Midwife and an RN Float Pool (Leadership)
role into "apply now" while hiding nine ED jobs he is eligible for.

At this point in the scan the Posting object is still in scope, with its
bucket, its evidence sentence and its setting. Nothing has been thrown
away yet, so the judgement is cheap and correct. Anything that needs the
tier later reads it from the ledger's Tier column, which this fills.

Self-contained output: no CDN, no web font, no framework, no build step.
It is opened on a phone on hospital wifi, and it is installable to the
home screen, so it must work as one file.
"""
from __future__ import annotations

import html
import re

# ranking owns the "can he have this job" bands. mobile_page imports
# ranking and never the reverse, so there is no cycle: ranking knows
# nothing about HTML.
import classifier
import ranking

# Tier order is reading order, and it follows one rule: how sure the
# posting's own words are that he qualifies TODAY.
#
# The bands he can act on come first, strongest evidence first, and a
# posting that states nothing ("Unclear") sits below every posting that
# states he is welcome. Silence is not an invitation, and it used to
# outrank two tiers where the posting explicitly says experience is only
# preferred — which is exactly the mix-up he reported.
#
# Then "reachable soon" (a stated bar he clears in 2027), then the jobs
# he is not yet eligible for, kept behind a toggle rather than dropped —
# "why did that job vanish" costs more than a hidden section.
TIER_HEADING = {
    # He qualifies now, by the posting's own sentence.
    "A_open":       "You meet the requirement",
    "A_newgrad":    "Open to new grads",
    "A_pref":       "Acute preferred — not required",
    "A_spec_entry": "Entry grade, specialty unit",
    "B_bridge":     "Skilled nursing — lateral, but it counts",
    # The posting says nothing either way.
    "C_unclear":    "Unclear — worth a look",
    # A stated bar, cleared later.
    "B_soon":       "Reachable soon (1 yr RN in 2027)",
    # Not yet eligible.
    "D_specialty":  "Specialty unit, wants experience",
    "E_acute_req":  "Acute experience required",
    "F_tenure":     "Wants multiple years",
    # 2026-11-03, Jayde: "the tenet healthcare jobs in Modesto require unit
    # specific experience. This is the kind of noise I am trying to
    # eliminate." A specialty floor whose posting gives no sign it takes
    # new grads, and a posting that says outright it does not.
    "D_unit":       "Specialty unit, no sign it takes new grads",
    "G_no_newgrads": "Says no new grads",
    # A posting with no requirement sentence at all is not a verdict: an
    # empty quote usually means the detail page never loaded (Workday's
    # 429s) or the posting states nothing. It was sitting in the list of
    # jobs to apply to until 2026-12-31 — the alert email that morning
    # offered a "RN Case Manger II" whose evidence cell was blank.
    "H_noquote":    "No requirement quoted — open it before applying",
}
TIER_ORDER = list(TIER_HEADING)
TIER_RANK = {t: i for i, t in enumerate(TIER_ORDER)}
# The three groups every page and the alert share. One rule, in one place:
# the digest, the phone page and the email all read these sets, so they
# can never disagree about how many jobs there are to apply to.
#
# 2026-10-31, Jayde's call: a posting asking for 6-12 months of general
# (non-acute) experience is "Reachable soon", its own group, and NOT part
# of the count of jobs to apply to today. It used to be counted in
# ELIGIBLE, which is why the phone page said 137.
APPLY_NOW = frozenset({"A_open", "A_newgrad", "A_pref", "A_spec_entry",
                       "B_bridge", "C_unclear"})
REACHABLE_SOON = frozenset({"B_soon"})
NOT_YET = frozenset({"D_specialty", "E_acute_req", "F_tenure",
                     "D_unit", "G_no_newgrads", "H_noquote"})
# Kept under its old name: "eligible" has always meant "apply to today".
ELIGIBLE = APPLY_NOW


def group_for(tier: str) -> str:
    """'now', 'soon' or 'notyet' — which of the three groups a tier is in.

    An unknown tier is 'notyet': a posting the rule cannot place is never
    promoted into the list of jobs to apply to.
    """
    if tier in APPLY_NOW:
        return "now"
    if tier in REACHABLE_SOON:
        return "soon"
    return "notyet"
DRIVE_RANK = {"<30": 0, "30-60": 1, "60-90": 2, "90-120": 3}

# A posting that says in so many words that it wants no experience. The
# top tier is a promise — "you already meet this" — so it is only earned
# by the posting's own sentence, never by a bucket label alone.
_NO_BAR = re.compile(
    r"no (?:prior |previous )?(?:experience|rn experience)[^.]{0,40}"
    r"(?:required|necessary)"
    r"|experience:?\s*(?:none|not required)"
    r"|new grad(?:uate)?s? (?:are )?(?:welcome|encouraged|accepted)"
    r"|open to new grad", re.I)

# Named specialty units. An entry grade in one of these is a training
# role, not an open door; it reads differently and sorts lower.
_SPECIALTY = re.compile(
    r"\bicu\b|intensive care|critical care|\bccu\b|\bcvicu\b|\bsicu\b"
    r"|emergency|trauma|\bed\b|\ber\b|l&d|labor and delivery|\bnicu\b"
    r"|\bpicu\b|pediatric|oncolog|cath lab|operating room|periop|\bpacu\b"
    r"|endoscopy|dialysis|infusion|telemetry|step.?down|\bpcu\b|psych"
    r"|wound", re.I)

# How much experience the posting asks for, in months.
#
# This is the difference between "needs one year, he has it in May 2027"
# and "needs five years, which is not this job hunt" — and it is the one
# thing the Bucket column cannot carry. Both land in
# "Experience required, not acute", so a tier derived from the bucket
# alone put 22 multi-year postings into his reachable-soon list.
_YEARS = re.compile(
    r"(?:(\d+)\s*(?:\+|plus)?\s*(?:-|to|\u2013)?\s*(\d+)?)\s*"
    r"(year|yr|month|mo)", re.I)
_WORD_YEARS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
               "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
# "Two or more years" and "One to two years" are the same figures as "2+"
# and "1-2" written out. Without the middle words the first was invisible
# and the second read as two years, when the smallest number is the bar.
_NUM_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine|ten)"
_WORD_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\s*"
    r"(?:\(\d+\)\s*)?"
    r"(?:(?:to|-|\u2013|or)\s*" + _NUM_WORD + r"\s*(?:\(\d+\)\s*)?"
    r"|(?:\+|or more|plus)\s*)?"
    r"(year|yr|month|mo)", re.I)

# Sutter writes the tenure without the word "years": "TYPICAL EXPERIENCE:
# 2 recent relevant experience". Every other Sutter posting says "2 years of
# recent relevant experience" and lands in F_tenure; this one parsed as no
# requirement at all and was offered as apply-now (2026-12-26). The number
# is the years either way.
_BARE_RELEVANT = re.compile(
    r"\b(\d+|" + _NUM_WORD + r")\s+(?:recent\s+)?relevant\s+experience\b", re.I)


def required_months(evidence: str) -> int | None:
    """
    Smallest experience requirement the evidence states, in months.

    Returns None when the posting only *prefers* experience. "Prefer two
    years pre/post-op" is not a bar — treating it as one moved a job he
    can apply to today into "wants multiple years", which is the opposite
    of helping.
    """
    text = _strip_non_requirements(evidence or "")
    # "2 years or more experience preferably in a long-term care facility"
    # prefers WHERE the years were earned, not the years. Reading the
    # "prefer" in "preferably" as softening the whole sentence listed
    # fifteen PACS postings wanting two years as jobs to apply to today.
    if (_PREFERRED_ONLY.search(_SETTING_PREFERENCE.sub(" ", text))
            and not _states_a_hard_requirement(text)):
        return None
    found = []
    for m in _YEARS.finditer(text):
        lo = m.group(1)
        if not lo:
            continue
        n = int(lo)
        found.append(n if m.group(3).lower().startswith("mo") else n * 12)
    for m in _WORD_RE.finditer(text):
        n = _WORD_YEARS[m.group(1).lower()]
        found.append(n if m.group(2).lower().startswith("mo") else n * 12)
    for m in _BARE_RELEVANT.finditer(text):
        raw = m.group(1).lower()
        n = int(raw) if raw.isdigit() else _WORD_YEARS.get(raw, 0)
        if n:
            found.append(n * 12)
    # The smallest number wins: a posting saying "1 year required, 3
    # preferred" is open to him at one year, and reading the larger figure
    # would hide a job he can take.
    return min(found) if found else None


# Durations that are not experience requirements. "Six months from hire to
# obtain ACLS" is a deadline the employer gives *his*, and reading it as a
# requirement hid a job whose only real bar was a certificate he can sit
# for. Likewise a grace period or a probationary term.
#
# Evidence sentences are often clipped mid-flight by the scanner, so the
# terminator has to be "a period or the end of the text" — requiring a
# period made this silently do nothing on exactly the rows that matter.
_NOT_A_REQUIREMENT = re.compile(
    r"[^.]*?\b(?:from|within|after|of)\s+(?:date of\s+)?hire[^.]*(?:\.|$)"
    r"|[^.]*?\bto obtain\b[^.]*(?:\.|$)"
    r"|[^.]*?\bprobation(?:ary)?\b[^.]*(?:\.|$)"
    # An age is not experience. "Must be at least 18 years of age" parsed
    # as 216 months of nursing and hid a real job; the phrase reads as the
    # largest requirement in the posting when it is not a requirement he
    # can fail to meet.
    r"|[^.]*?\byears?\s+of\s+age\b[^.]*(?:\.|$)"
    r"|[^.]*?\bage\s+of\s+\d+[^.]*(?:\.|$)"
    r"|[^.]*?\beligible lists?\b[^.]*(?:\.|$)"
    # A ceiling is not a floor. Dameron defines its entry rung as "An RN I
    # is an RN who has less than 6 months acute care experience" — that
    # sentence says who the job is FOR, and he clears it with nothing at
    # all: he has zero acute months. Read as a requirement it did the
    # exact opposite of what it says, parsing 6 months of demanded acute
    # experience and filing three entry-grade ER and Med-Surg jobs under
    # "wants acute experience he does not have".
    #
    # Bounded to the sentence, and only where the comparison is explicitly
    # an upper bound, so "minimum of less than..." nonsense cannot match
    # and a genuine floor in a neighbouring sentence still stands.
    r"|[^.]*?\b(?:less|fewer)\s+than\s+\d+[^.]*(?:\.|$)"
    r"|[^.]*?\bno\s+more\s+than\s+\d+[^.]*(?:\.|$)"
    r"|[^.]*?\bup\s+to\s+\d+\s*(?:months?|years?)[^.]*(?:\.|$)"
    # The adapter labels a job board's structured field "Job board lists
    # (not stated as required): Minimum 2 Years." precisely because it is
    # NOT the employer's bar -- St. Rose ED 334 and 335 carry identical
    # qualification prose ("two-years ED experience preferred") and this
    # field reads 2 Years on one, 1 Year on the other. The label has to
    # mean something: without this the sentence still parsed as a hard
    # 24-month requirement and kept a $89.51-$113.38/hr ED job in
    # F_tenure, which is the whole failure the label was added to stop.
    r"|[^.]*?\bnot stated as required\b[^.]*(?:\.|$)", re.I)


def _strip_non_requirements(text: str) -> str:
    return _NOT_A_REQUIREMENT.sub(" ", text or "")


# "Preferred" is not a requirement, and the distinction is the entire
# premise of this search — most postings he can actually get say the
# experience is preferred.
_PREFERRED_ONLY = re.compile(r"prefer", re.I)
# A preference about the setting, not the experience: "preferably in
# skilled nursing", "(SNF preferred)". The years in that sentence are
# still the requirement.
_SETTING_PREFERENCE = re.compile(
    r"\bpreferabl[ey]\s+(?:in|at|within|with|from)\b"
    r"|\([^()]{0,40}\bprefer(?:red)?\)", re.I)
# A negated requirement is the opposite of a requirement. "Preferred, not
# required" contains the word "required" and must not read as one — that
# sentence is the single most common way a posting says he qualifies.
_NEGATED = re.compile(r"\bnot\s+(?:strictly\s+|necessarily\s+)?"
                      r"(?:required|necessary|mandatory)\b", re.I)
_HARD_REQUIRED = re.compile(r"\brequire|\bmust have|\bminimum\b", re.I)
# "Minimum" is weaker evidence than a trailing "preferred". A sentence
# like "Minimum 2 years of dialysis experience preferred." states a
# preferred floor, not a bar — the word that governs is the last one.
# "Required" and "must have" are not softened this way; only "minimum".
#
# But "preferably" often qualifies the SETTING, not the years: "Minimum 2
# years of nursing experience, preferably in a Skilled Nursing Facility"
# requires the two years and merely prefers where they were earned. Only
# a preference attached to the experience itself softens the minimum.
_SOFT_MINIMUM = re.compile(
    r"\bminimum\b[^.]*\bexperience\s+(?:is\s+)?prefer(?:red)?\b"
    r"|\bminimum\b[^.]*\bprefer(?:red)?\s+(?:but|though|however)\b", re.I)


def _states_a_hard_requirement(text: str) -> bool:
    t = _NEGATED.sub(" ", _drop_headings(text or ""))
    # Drop a "minimum ... preferred" clause before looking for a bar, so
    # the soft "minimum" inside it cannot stand in for one. A genuine
    # "required" or "must have" elsewhere in the text still counts.
    t = _SOFT_MINIMUM.sub(" ", t)
    return bool(_HARD_REQUIRED.search(t))


# A section heading is not the requirement sentence. Postings label a
# block "Experience Required:" and then list things under it as
# preferred — "Experience Required: Minimum 2 years of dialysis
# experience preferred." The heading made that read as a hard bar and
# rejected a job whose own sentence says otherwise. Preferred is never a
# bar; that rule is the premise of this whole search and a colon should
# not defeat it.
_HEADING = re.compile(r"\b[A-Za-z][A-Za-z /&-]{0,40}required\s*:", re.I)


def _drop_headings(text: str) -> str:
    return _HEADING.sub(" ", text or "")


# He reaches one year of RN experience in May 2027. A posting wanting
# meaningfully more than that is not reachable soon, whatever its bucket.
_REACHABLE_MONTHS = 12

# Experience he cannot accrue where he works. A year of general nursing
# arrives on its own in May 2027; a year of ICU does not, because the
# subacute floor is not an ICU. The classifier's ACUTE_REQUIRED bucket
# catches most of these, but a Level I title with an acute requirement in
# the body slips through as "open to new grads".
_ACUTE_UNIT = re.compile(
    r"\bicu\b|intensive care|critical care|\bccu\b|\bcvicu\b|\bsicu\b"
    r"|\bpicu\b|\bnicu\b|emergency (?:department|room|nursing|experience)"
    r"|\bed\b experience|telemetry experience|step.?down experience"
    r"|acute care (?:hospital )?experience|hospital experience", re.I)


def _acute_unit_experience(evidence: str) -> bool:
    return bool(_ACUTE_UNIT.search(evidence or ""))


# Experience *in a named unit*, as opposed to nursing in general. The
# distinction the size of the number cannot make: "six months of OR RN
# experience" is smaller than a year and still a door he cannot open,
# while "12 months of general nursing" is larger and opens by itself in
# May 2027.
#
# Matched only next to an experience word, so a job TITLED "Infusion RN"
# whose posting asks for general nursing is not demoted by its own name.
_SPECIALTY_EXP = re.compile(
    r"(?:\bicu\b|intensive care|critical care|\bccu\b|\bcvicu\b|\bsicu\b"
    r"|\bpicu\b|\bnicu\b|\bor\b|operating room|periop|\bpacu\b|cath ?lab"
    r"|emergency|trauma|l&d|labor and delivery|telemetry|step.?down"
    r"|\bpcu\b|dialysis|infusion|oncolog|hematolog|endoscop|psych"
    r"|acute care|hospital)"
    r"[^.]{0,40}?\bexperience\b"
    r"|\bexperience\b[^.]{0,30}?"
    r"(?:\bicu\b|intensive care|critical care|operating room|\bor\b rn"
    r"|emergency department|acute care)", re.I)


def _specialty_experience(evidence: str) -> bool:
    """Does the posting want experience in a unit he does not work in?"""
    text = _strip_non_requirements(evidence or "")
    # "Preferred" is not a bar, here as everywhere else.
    if _PREFERRED_ONLY.search(text) and not _states_a_hard_requirement(text):
        return False
    # Subacute and post-acute are the floor he works on now. A posting
    # asking for "one year sub/post-acute experience" is asking for what
    # he already has — it is the closest thing to a sure bet in the whole
    # list, and the word "acute" inside "sub-acute" was hiding it.
    if _HER_OWN_SETTING.search(text):
        return False
    return bool(_SPECIALTY_EXP.search(text))


# The setting he works in today. "sub-acute", "post-acute", "skilled
# nursing", "long-term care" — experience he has, not experience he
# lacks.
_HER_OWN_SETTING = re.compile(
    r"sub.?acute|post.?acute|skilled nursing|long.?term care|\bSNF\b|\bLTC\b",
    re.I)

# A move sideways: same kind of floor, same kind of experience. Worth
# listing (it may pay more) but never worth ranking above a hospital job.
_LATERAL_SETTING = re.compile(
    r"skilled nursing|\bSNF\b|sub.?acute|post.?acute|long.?term care"
    r"|\bLTC\b|nursing home|rehabilitation (?:center|facility)", re.I)

# Long-term ACUTE care is a hospital, not a nursing home — the one
# "long-term" phrase that must never be demoted. Kentfield is an LTACH,
# and it is the single best bridge job in the list.
_LTAC = re.compile(r"long.?term acute|\bLTACH?\b|acute (?:care )?hospital", re.I)

# A promoted grade in the title. II is one step up, III and IV are two and
# three; none are open to a nurse in his first year, whatever a long
# posting says elsewhere about new graduates.
#
# Matched on the title only, and anchored to the nurse noun so that a unit
# number ("Emergency 338", "RN - CATH LAB 31") is not read as a grade.
_SENIOR_GRADE = re.compile(
    r"\b(?:nurse|rn|clinical nurse|staff nurse)\s*"
    r"(?:I{2,3}|IV|2|3|4)\b"
    r"|\blevel\s*(?:I{2,3}|IV|2|3|4)\b"
    r"|\bsenior\b|\bcharge nurse\b", re.I)


def tier_for(bucket: str, *, setting: str = "", evidence: str = "",
             title: str = "") -> str:
    """Which section of the list this posting belongs in."""
    tier = _tier_from_bucket(bucket, setting=setting, evidence=evidence,
                             title=title)
    if tier not in APPLY_NOW:
        return tier
    ev = evidence or ""
    title = title or ""
    # A posting that says it does not want new grads is not one to apply
    # to today, whatever else it says. PACS San Jose: "NO NEW GRADS AT THIS
    # TIME ... experienced RN only".
    if _NO_NEW_GRADS.search(ev):
        return "G_no_newgrads"
    # A specialty floor is open to Jayde only when the posting gives some
    # sign it trains new grads: an entry grade in the title, a new-grad or
    # residency title, or a sentence welcoming them. Without one it is the
    # noise Jayde reported on 2026-11-03. Skilled nursing is kept either
    # way: it is the lateral move, judged on its own sentence above.
    if tier != "B_bridge" and _unit_without_entry_path(title, ev):
        return "D_unit"
    return tier


# Specialty floors that hire for unit experience. Narrower than _SPECIALTY
# on purpose: telemetry, step-down and psych floors routinely take new
# grads, so a title naming one is not by itself a closed door.
_UNIT_TITLE = re.compile(
    r"\bicu\b|intensive care|critical care|\bccu\b|\bcvicu\b|\bsicu\b"
    r"|emergency|trauma|\bed\b|\ber\b|l&d|labor and delivery|obstetric"
    r"|\bob\b|\bnicu\b|\bpicu\b|pediatric|oncolog|cath lab|operating room"
    r"|periop|\bpacu\b|endoscopy|dialysis|infusion|anesthesia|wound", re.I)

# A title that is itself the new-grad path.
_NEW_GRAD_TITLE = re.compile(
    r"new grad|graduate|residen|fellowship|transition to practice|trainee",
    re.I)

# A sentence that welcomes new grads. A certification deadline that names
# them ("ACLS within 6 months of hire for new grads only") is not one:
# that sentence put five Tenet Modesto ER and ICU jobs, which want one to
# two years of ED or ICU, in the list as open to new grads. Nor is "will
# accept nurse residency program as experience", which still asks for
# experience.
_NEW_GRAD_WELCOME = re.compile(
    r"new grad(?:uate)?s?\s+(?:rn\s+|nurse\s+)?"
    r"(?:qualifications|requirements|program|residency|applicants"
    r"|position|may apply|are eligible|will be considered)"
    r"|encourage new (?:rn|nurse|grad)", re.I)

# The posting says it does not want new grads.
_NO_NEW_GRADS = re.compile(
    r"\bno new grad(?:uate)?s?\b"
    r"|\bnew grad(?:uate)?s?\s+(?:are\s+|will\s+)?not\s+(?:be\s+)?"
    r"(?:accepted|considered|eligible)"
    r"|\bnot (?:open to|accepting|hiring) new grad"
    r"|\bexperienced (?:rn|nurse|registered nurse)s?\s+only\b", re.I)


def _unit_without_entry_path(title: str, evidence: str) -> bool:
    if not _UNIT_TITLE.search(title):
        return False
    if (_NEW_GRAD_TITLE.search(title)
            or classifier.TITLE_LEVEL_I.search(title)
            or classifier.TITLE_LEVEL_I_COMBINED.search(title)):
        return False
    if _NO_BAR.search(evidence) or _NEW_GRAD_WELCOME.search(evidence):
        return False
    return True


def _tier_from_bucket(bucket: str, *, setting: str = "", evidence: str = "",
                      title: str = "") -> str:
    """The section the classifier's bucket and the evidence point to."""
    bucket = (bucket or "").strip()
    setting = (setting or "").lower()
    title = title or ""
    ev = evidence or ""

    months = required_months(ev)
    # Experience he cannot accrue on a subacute floor. "Six months of OR
    # RN experience" is a smaller number than a year and still a closed
    # door, so the size of the requirement is irrelevant once it names a
    # unit he does not work in.
    specialist = _specialty_experience(ev)

    # A stated bar he cannot clear outranks the setting demotion.
    #
    # This check used to sit BELOW the lateral-setting branch, which meant
    # a skilled-nursing posting was filed as a reachable bridge job before
    # anyone read its requirement sentence. Four PACS Group postings
    # demanding "minimum 2 years of nursing experience" were offered as
    # actionable; he has months. Demoting for setting is about ranking,
    # and it must never be allowed to answer the eligibility question.
    #
    # The reason still matters, though: "wants multiple years" and "wants
    # acute experience" are different doors, and the page names them
    # separately. Only the specialty case is an acute-experience wall.
    # A specialty demand is a closed door at ANY size — "1 year of ICU"
    # is not something he can accrue on a subacute floor, and unlike a
    # general year it does not come true by waiting. Checked before the
    # size test, which only governs general experience.
    #
    # The bucket counts as a specialty signal in its own right: "2 years
    # acute care required" never says the word "experience", so the regex
    # misses it, but the classifier already read the posting and filed it
    # under an acute-care bar. Trust that rather than re-deriving it.
    if specialist or bucket == "Acute care required":
        return "E_acute_req"
    if months and months > _REACHABLE_MONTHS:
        return "F_tenure"

    # SNF outranks the bucket. A skilled-nursing posting with no
    # experience bar is still a lateral move from the job he has, and the
    # entire point of the search is acute-care experience. It stays in the
    # list because it pays more than his current role, but it must never
    # sit above a hospital posting he can actually apply to.
    #
    # LTAC is deliberately NOT demoted: a long-term acute care hospital is
    # an acute setting and counts as acute experience on a résumé. It is
    # the bridge role this whole search exists to find, so the check below
    # must not confuse "post acute" with "long-term ACUTE care".
    if _LATERAL_SETTING.search(setting) and not _LTAC.search(setting):
        return "B_bridge"

    if bucket == "No experience required":
        if _NO_BAR.search(ev):
            return "A_open"
        if _SPECIALTY.search(title):
            return "A_spec_entry"
        return "A_pref"
    if bucket == "Level I / new grad":
        # A senior grade in the title beats a new-grad hint in the body.
        # "Clinical Nurse III - Operating Room" mentions new graduates
        # somewhere in a long posting, but a III is two promotions above
        # his; the grade is the requirement.
        if _SENIOR_GRADE.search(title):
            return "E_acute_req"
        # A stated requirement beats the grade in the title. "Registered
        # Nurse (RN) - Neuro ICU" is a Level I title whose posting demands
        # ICU experience; offering it as open to new grads sends him to a
        # wall.
        if months or specialist:
            if specialist or (months or 0) > _REACHABLE_MONTHS:
                return "E_acute_req"
            return "B_soon"
        if _NO_BAR.search(ev):
            return "A_open"
        # An entry-grade post on a specialty floor is a real chance but a
        # longer shot than an open general one, so it sits below it rather
        # than crowding the top of the list.
        return "A_spec_entry" if _SPECIALTY.search(title) else "A_newgrad"
    if bucket == "Requirements unclear":
        # With a quote it is worth a look; with no quote at all there is no
        # verdict to act on — see H_noquote.
        return "C_unclear" if ev.strip() else "H_noquote"
    if bucket == "Experience required, not acute":
        if specialist:
            return "D_specialty"
        if months is not None and months > _REACHABLE_MONTHS:
            return "F_tenure"
        # A reachable general requirement outranks the unit in the title.
        # "RN - Emergency, needs 12 months general nursing" is a job he
        # can hold in May 2027; demoting it for the word "Emergency"
        # buried six of them.
        if months is not None:
            return "B_soon"
        return "D_specialty" if _SPECIALTY.search(title) else "B_soon"
    if bucket in ("Acute care required", "Level II role"):
        return "E_acute_req"
    return "C_unclear"


def esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


# A job is "New" when the tracker first saw it within the last three days:
# today, yesterday or the day before. Read from the ledger's First seen
# column, not the employer's Posted date. Employers repost and backdate,
# and "new to you" is the question he is asking when he opens the page.
NEW_WITHIN_DAYS = 2


def is_new(j: dict) -> bool:
    """First seen by the tracker in the last three days."""
    d = j.get("seen_days")
    return d is not None and 0 <= d <= NEW_WITHIN_DAYS


def _apps_box(applications) -> str:
    """
    "Your applications": employer and role only.

    The repo and this page are public, so this box says where he applied
    and nothing else: no dates, no exam ranks, no notes. It is built from
    the ledger's in-flight rows plus other_applications.json, which holds
    applications the scan cannot see (civil-service lists, state jobs).
    """
    if not applications:
        return ""
    items = "".join(
        f'<li><b>{esc(a.get("employer"))}</b> &middot; {esc(a.get("role"))}</li>'
        for a in applications)
    return ('<div class="apps"><div class="gh">Your applications</div>'
            f'<ul>{items}</ul></div>')


_CSS = """
*{box-sizing:border-box}
body{font:15px/1.5 -apple-system,BlinkMacSystemFont,system-ui,sans-serif;
  margin:0;background:#f4f5f7;color:#16202a;-webkit-text-size-adjust:100%}
header{background:#fff;border-bottom:1px solid #dde2e6;padding:12px 16px;
  position:sticky;top:0;z-index:9}
h1{margin:0;font-size:18px;letter-spacing:-.2px}
.sub{color:#63727e;font-size:12.5px;margin-top:2px}
.f{margin-top:10px;display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.f button{border:1px solid #ccd3d9;background:#fff;border-radius:99px;
  padding:6px 12px;font-size:13px;cursor:pointer;color:#16202a;
  -webkit-tap-highlight-color:transparent}
.f button.on{background:#0a7;color:#fff;border-color:#0a7}
input{border:1px solid #ccd3d9;border-radius:8px;padding:8px 10px;
  font-size:16px;flex:1;min-width:140px}
main{padding:12px 16px;max-width:880px;margin:0 auto}
.gh{font-size:12px;font-weight:700;color:#4b5a66;margin:22px 0 8px;
  text-transform:uppercase;letter-spacing:.6px}
.gh.hid{display:none}
.c{background:#fff;border:1px solid #e3e7ea;border-radius:11px;
  padding:13px 15px;margin-bottom:9px}
.c.hid{display:none}
.c.done{opacity:.42}
.h a{font-weight:640;color:#0b5fbe;text-decoration:none;font-size:15.5px}
.rw{font-size:12px;color:#7fd4a8;margin:6px 0 0;line-height:1.45}
.gh.best{color:#ffd479;border-color:#3a3f2a}
.c.pin{border-left:3px solid #ffd479}
.ref{font-size:11px;color:#6b7c8f;font-weight:400}
.v{background:#0a7;color:#fff;font-size:10px;padding:2px 6px;
  border-radius:4px;margin-left:7px;vertical-align:2px;letter-spacing:.4px}
.m{color:#526270;font-size:13px;margin-top:4px}
.det{color:#7a8894;font-size:12px;margin-top:3px}
.w{font-size:13px;margin-top:7px;color:#2b3a47;border-left:3px solid #e3e7ea;
  padding-left:9px}
.b{margin-top:10px;display:flex;gap:7px}
.b button{border:1px solid #ccd3d9;background:#fafbfc;border-radius:7px;
  padding:6px 12px;font-size:12.5px;cursor:pointer;color:#16202a;
  -webkit-tap-highlight-color:transparent}
.b button:active{background:#eef1f3}
.empty{color:#63727e;font-size:14px;padding:22px 0;text-align:center}
.n{background:#d9480f;color:#fff;font-size:10px;padding:2px 6px;
  border-radius:4px;margin-left:7px;vertical-align:2px;letter-spacing:.4px}
.apps{background:#fff;border:1px solid #e3e7ea;border-left:3px solid #0a7;
  border-radius:11px;padding:11px 15px;margin-top:12px}
.apps .gh{margin:0 0 6px}
.apps ul{margin:0;padding-left:18px;font-size:13.5px}
.apps li{margin:2px 0}
footer{color:#8996a2;font-size:11.5px;padding:24px 16px;text-align:center}
@media(prefers-color-scheme:dark){
  body{background:#11171d;color:#e6ecf1}
  header,.c,.apps{background:#1a222b;border-color:#2b3945}
  .f button,.b button{background:#222c37;border-color:#33434f;color:#e6ecf1}
  input{background:#222c37;border-color:#33434f;color:#e6ecf1}
  .h a{color:#6cb0ff} .w{color:#c3ced8;border-left-color:#2b3945}
  .m{color:#9dabb8} .det,.sub,.gh{color:#8996a2}
}
"""

# Marks are keyed on the posting key and kept in localStorage, so they
# survive every rebuild. Changing this key silently wipes them.
_JS = """
const K='rnjobs.marks.v2';
let M={},D='',H=true,L=false,N=false;
try{M=JSON.parse(localStorage.getItem(K)||'{}')}catch(e){M={}}
function sv(){try{localStorage.setItem(K,JSON.stringify(M))}catch(e){}}
function mk(k,s){M[k]=M[k]===s?undefined:s;if(!M[k])delete M[k];sv();ap()}
function fd(b,d){D=d;document.querySelectorAll('.fd').forEach(x=>
  x.classList.remove('on'));b.classList.add('on');ap()}
function th(b){H=!H;b.classList.toggle('on',H);ap()}
function tl(b){L=!L;b.classList.toggle('on',L);
  b.textContent=L?'Hide not-yet-eligible':'Show not-yet-eligible';ap()}
function tn(b){N=!N;b.classList.toggle('on',N);ap()}
function rs(){if(confirm('Clear all Applied/Pass marks?')){M={};sv();ap()}}
// Marks live in this device's localStorage, which means the ledger never
// learns what he ticked. This hands them back: download rn-marks.json,
// then `python3 sync_marks.py rn-marks.json` folds them into
// applications.csv (only touching rows still open).
function ex(){
  const n=Object.keys(M).length;
  if(!n){alert('No marks to export yet.');return}
  const b=new Blob([JSON.stringify(M,null,1)],{type:'application/json'});
  const u=URL.createObjectURL(b),a=document.createElement('a');
  a.href=u;a.download='rn-marks.json';a.click();
  setTimeout(()=>URL.revokeObjectURL(u),1000);
}
function ap(){
  const q=(document.getElementById('q').value||'').toLowerCase();
  let shown=0,any=0;
  document.querySelectorAll('.c').forEach(c=>{
    const mark=M[c.dataset.k];
    let vis=true;
    if(c.dataset.elig==='0'&&!L)vis=false;
    if(D&&c.dataset.d!==D)vis=false;
    if(q&&c.dataset.s.indexOf(q)<0)vis=false;
    if(H&&mark)vis=false;
    if(N&&c.dataset.n!=='1')vis=false;
    c.classList.toggle('hid',!vis);
    c.classList.toggle('done',!!mark);
    // A Best-bets card is a second copy of a job that also appears in its
    // own tier below. Counting both would report 119 jobs where there are
    // 111, so the pinned copy is shown but never counted.
    if(vis&&c.dataset.elig==='1'&&!c.classList.contains('pin'))shown++;
    if(vis)any++;
  });
  document.querySelectorAll('.gh').forEach(h=>{
    const g=h.dataset.gh;
    h.classList.toggle('hid',![...document.querySelectorAll('.c')].some(
      c=>c.dataset.g===g&&!c.classList.contains('hid')));
  });
  const e=document.getElementById('empty');
  if(e)e.style.display=any?'none':'block';
  const n=document.getElementById('cnt');
  if(n)n.textContent=shown;
}
ap();
"""


def _echoes_title(evidence: str, title: str) -> bool:
    """
    Is this "evidence" just the job title repeated back?

    `Staff Nurse II, Neuro ICU` appears as its own requirement sentence on
    a number of Level II postings. It looks like a quote and carries no
    information, so the card should say what is actually known instead of
    pretending the title is a citation.
    """
    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()

    e, t = norm(evidence), norm(title)
    if not e or not t:
        return False
    # Equal, or the evidence is the title plus a word or two of packaging.
    return e == t or (t in e and len(e) <= len(t) + 12)


def _card(j: dict, pinned: bool = False) -> str:
    # "1" counts as a job to apply to; "s" is Reachable soon, always shown
    # but never counted; "0" is not yet eligible, behind the toggle.
    elig = {"now": "1", "soon": "s"}.get(group_for(j["tier"]), "0")
    blob = f"{j['title']} {j['employer']} {j['location']} {j.get('key','')}".lower()
    badge = '<span class="v">VERIFIED</span>' if j["tier"] == "A_open" else ""
    # A row carried forward from a source this scan could not read: say so,
    # with the date it was last confirmed, so it is not mistaken for fresh.
    if j.get("stale"):
        badge += f'<span class="v">LAST SEEN {esc(str(j["stale"]))}</span>'
    new = is_new(j)
    if new:
        badge += '<span class="n">NEW</span>'
    det = f'<div class="det">{esc(j["details"])}</div>' if j.get("details") else ""
    # A posting that states no requirement says so. The evidence ships with
    # the verdict, always — if the quote does not support the label, the
    # rule is wrong, and he can see that at a glance.
    #
    # But an "evidence" line that only repeats the title is not evidence,
    # and it occupies the most valuable space on the card. Several Level
    # II postings carry exactly that: `Staff Nurse II, Neuro ICU` quoted
    # back as its own requirement. Say what is actually known instead.
    why = j.get("evidence") or ""
    if _echoes_title(why, j.get("title", "")):
        # What the silence means depends on the grade in the title. An
        # entry grade with nothing else stated is an opening; a promoted
        # grade IS the requirement. Saying "the grade is the bar" under
        # "Infusion RN I" reads as a warning about a job open to him.
        if _SENIOR_GRADE.search(j.get("title", "")):
            why = "No requirement quoted — the grade in the title is the bar."
        else:
            why = "No experience requirement stated anywhere in the posting."
    elif not why.strip():
        why = "This posting states no requirement."
    # Big employers post the same title six times for six different units,
    # and the cards are then indistinguishable: he cannot tell which one
    # he already opened. The posting number is the only thing that
    # differs, so it goes on the card.
    ref = j["key"].rsplit("::", 1)[-1] if "::" in j.get("key", "") else ""
    ref_html = f' <span class="ref">#{esc(ref)}</span>' if ref else ""
    # Why this ranks where it does. A ranking he cannot interrogate is
    # one he has to take on trust, and nothing this repo does elsewhere
    # asks that of him — every verdict already ships with its evidence.
    rank_why = ""
    if j.get("why_ranked"):
        rank_why = (f'<div class="rw">{esc(" &middot; ".join(j["why_ranked"]))}</div>'
                    .replace("&amp;middot;", "&middot;"))
    # A pinned copy appears in Best bets AND in its own tier; the key must
    # stay identical so that marking either one marks both, but the DOM id
    # must not collide.
    cls = "c pin" if pinned else "c"
    return (
        f'<div class="{cls}" data-g="{esc("__best" if pinned else j["tier"])}"'
        f' data-d="{esc(j["drive"])}"'
        f' data-k="{esc(j["key"])}" data-elig="{elig}" data-s="{esc(blob)}"'
        f' data-n="{"1" if new else "0"}">'
        f'<div class="h"><a href="{esc(j["url"])}" target="_blank"'
        f' rel="noopener">{esc(j["title"])}</a>{badge}{ref_html}</div>'
        f'<div class="m">{esc(j["employer"])} &middot; {esc(j["location"])}'
        + (f' &middot; <b>{esc(j["drive"])} min</b>' if j.get("drive") else "")
        + f'</div>{det}{rank_why}<div class="w">{esc(why)}</div>'
        f'<div class="b">'
        f'<button onclick="mk(\'{esc(j["key"])}\',\'a\')">Applied</button>'
        f'<button onclick="mk(\'{esc(j["key"])}\',\'p\')">Pass</button>'
        f'</div></div>')


def render_page(jobs: list, scanned_at: str, applications=None) -> str:
    """`jobs` is a list of plain dicts — see build_rows() in run_scan.

    `applications` is a list of {"employer", "role"} dicts for the
    "Your applications" box at the top. Employer and role only: the page
    is public.
    """
    jobs = sorted(jobs, key=lambda j: (TIER_RANK.get(j["tier"], 99),
                                       -float(j.get("score") or 0),
                                       DRIVE_RANK.get(j.get("drive", ""), 9),
                                       j.get("employer", "")))
    elig = [j for j in jobs if j["tier"] in ELIGIBLE]
    soon = [j for j in jobs if j["tier"] in REACHABLE_SOON]
    near = sum(1 for j in elig if DRIVE_RANK.get(j.get("drive", ""), 9) <= 2)
    fresh = sum(1 for j in elig if is_new(j))

    out = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1,'
        'viewport-fit=cover">',
        '<title>RN Jobs</title>',
        # Installable to the iOS home screen with no app, no store, no
        # provisioning profile: this is the whole "app" story.
        '<meta name="apple-mobile-web-app-capable" content="yes">',
        '<meta name="apple-mobile-web-app-title" content="RN Jobs">',
        '<meta name="theme-color" content="#0a7">',
        f'<style>{_CSS}</style></head><body>',
        '<header><h1>RN Jobs</h1>',
        f'<div class="sub"><b id="cnt">{len(elig)}</b> to apply to &middot; '
        f'{fresh} new &middot; '
        f'{len(soon)} reachable soon &middot; '
        f'{near} within 90 min &middot; scanned {esc(scanned_at)}</div>',
        '<div class="f">',
        '<button class="fd on" onclick="fd(this,\'\')">All</button>',
        '<button class="fd" onclick="fd(this,\'&lt;30\')">&lt;30 min</button>',
        '<button class="fd" onclick="fd(this,\'30-60\')">30-60</button>',
        '<button class="fd" onclick="fd(this,\'60-90\')">60-90</button>',
        '<button onclick="tn(this)">New only</button>',
        '<button class="on" onclick="th(this)">Hide handled</button>',
        '<button onclick="tl(this)">Show not-yet-eligible</button>',
        '<input id="q" placeholder="search title, employer, city" '
        'oninput="ap()">',
        '<button onclick="ex()">Export marks</button>',
        '<button onclick="rs()">Reset</button>',
        '</div></header><main>',
        _apps_box(applications),
    ]

    # Best bets: the highest-scoring jobs he can actually apply to today.
    #
    # Tiers answer "may he apply"; they cannot answer "which of these 111
    # is worth his Saturday". But the shortlist must not answer the second
    # question while ignoring the first: ranking on job quality alone put
    # five postings demanding a year of RN experience at the top of it.
    #
    # So the shortlist is drawn only from the bands where the posting's
    # own words say he qualifies now, or say nothing at all. "Reachable
    # soon" is excluded here and keeps its own section below — it is real,
    # but it is not what he opens on a Saturday.
    #
    # Capped at eight. A shortlist of thirty is just the list again.
    best = [j for j in sorted(elig, key=lambda x: -float(x.get("score") or 0))
            if j.get("band") in ranking.SHORTLIST_BANDS][:8]
    if best:
        out.append('<div class="gh best" data-gh="__best">'
                   '&#9733; Best bets &mdash; worth opening first</div>')
        for j in best:
            out.append(_card(j, pinned=True))

    seen = None
    for j in jobs:
        if j["tier"] != seen:
            out.append(f'<div class="gh" data-gh="{esc(j["tier"])}">'
                       f'{esc(TIER_HEADING.get(j["tier"], j["tier"]))}</div>')
            seen = j["tier"]
        out.append(_card(j))
    out.append('<div class="empty" id="empty" style="display:none">'
               'Nothing matches those filters.</div></main>')
    out.append(f'<footer>{len(jobs)} postings &middot; '
               f'Applied/Pass taps are saved on this device. To record one '
               f'everywhere, tell Claude in your job-tracker chat, or use '
               f'Export marks</footer>')
    out.append(f'<script>{_JS}</script></body></html>')
    return "".join(out)
