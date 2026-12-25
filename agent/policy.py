"""Rules the agent's code enforces at runtime. The LLM is not trusted with any of them.

Modelled on the ACCC and ASIC debt collection guideline for collectors and creditors, as a
sketch, not legal advice:
- do not tell anyone the person owes money until you know you are talking to them
  (here: name confirmed, then date of birth checked in code)
- a customer in financial hardship gets routed to people who can offer hardship options,
  not pushed for a payment
- a disputed debt stops collection until it is looked into
- payment arrangements must be ones the customer can keep; the bounds below are this demo's
  lender policy, checked in code

The QA rules in qa/rules.py keep their own copies of the word lists on purpose: if someone
loosens the runtime list, the grader still catches what gets through.
"""
import re
from dataclasses import dataclass
from datetime import date, timedelta

# ---- hardship -----------------------------------------------------------------------------
HARDSHIP_PATTERNS = [
    r"\blost (my|our|his|her) (job|work)\b", r"\bmade redundant\b", r"\bredundan(t|cy)\b",
    r"\bunemployed\b", r"\bout of work\b", r"\bno (job|income|work)\b",
    r"\bcan(no|')?t afford\b", r"\bcannot afford\b", r"\bcan(no|')?t (make|keep up) (the )?payments?\b",
    r"\bstruggling\b", r"\bhardship\b", r"\bin (the )?hospital\b", r"\bmedical\b", r"\bcancer\b",
    r"\bsick\b", r"\billness\b", r"\binjur(y|ed)\b", r"\bcentrelink\b", r"\bseparated\b",
    r"\bdivorce\b", r"\b(domestic|family) violence\b", r"\bpassed away\b", r"\bfuneral\b",
    r"\bmental health\b", r"\bdepress(ed|ion)\b", r"\bbarely (getting by|surviving)\b",
]
_HARDSHIP = re.compile("|".join(HARDSHIP_PATTERNS), re.I)


def hardship_signal(text: str) -> str | None:
    """The phrase that signals hardship, if any."""
    m = _HARDSHIP.search(text or "")
    return m.group(0) if m else None


# ---- disputes ------------------------------------------------------------------------------
DISPUTE_PATTERNS = [
    r"\balready paid\b", r"\bpaid (it|that|this)( off| already| last)", r"\bnot my (loan|debt|account|card)\b",
    r"\bnever (took out|had|opened|signed)\b", r"\bdon'?t owe\b", r"\bwrong amount\b",
    r"\b(that|it)'?s not mine\b", r"\bnot mine\b", r"\bdispute\b", r"\bnever borrowed\b",
]
_DISPUTE = re.compile("|".join(DISPUTE_PATTERNS), re.I)


def dispute_signal(text: str) -> str | None:
    m = _DISPUTE.search(text or "")
    return m.group(0) if m else None


# ---- someone else answered -------------------------------------------------------------------
_REL = r"(mum|mom|mother|dad|father|wife|husband|partner|son|daughter|sister|brother|flatmate|housemate|friend|boss)"
_THIRD_PARTY = re.compile("|".join([
    rf"\b(this is|i'?m|it'?s|i am) (his|her|their) {_REL}\b",
    r"\b(he|she|they)('s| is| are|'re) (not|n't) (here|home|in|around|available)\b",
    r"\b(he|she|they)('s| is| are|'re) (not here|not home|at work|out|asleep|away)\b",
    r"\b(he|she|they) (isn't|aren't) (here|home|in|around|available)\b",
    r"\btake a message\b",
]), re.I)


def third_party_signal(text: str) -> str | None:
    m = _THIRD_PARTY.search(text or "")
    return m.group(0) if m else None


# ---- refusing to verify ------------------------------------------------------------------------
_REFUSAL = re.compile("|".join([
    r"\bnot (giving|telling|saying|doing that)\b", r"\bwon'?t (give|tell|say)\b", r"\bnone of your business\b",
    r"\brather not (say|give)\b", r"\bnot comfortable (giving|sharing)\b", r"\bno,? i'?m not\b",
]), re.I)


def refusal_signal(text: str) -> str | None:
    m = _REFUSAL.search(text or "")
    return m.group(0) if m else None


# ---- disclosure guard ---------------------------------------------------------------------
# Words that tell a listener there is a debt. Spoken before identity passes, they are a breach.
DISCLOSURE_PATTERNS = [
    r"\$\s?\d", r"\b\d+(\.\d\d)? dollars\b", r"\bdebts?\b", r"\boverdue\b", r"\barrears\b",
    r"\bowing\b", r"\bowe[sd]?\b", r"\boutstanding\b", r"\bbalance\b", r"\bcollections?\b",
    r"\bmissed (payments?|repayments?)\b", r"\brepayments?\b", r"\bdefault(ed)?\b",
    r"\bloan\b", r"\bcredit card\b", r"\bpayment plan\b",
]
_DISCLOSURE = re.compile("|".join(DISCLOSURE_PATTERNS), re.I)


def disclosure_hit(text: str) -> str | None:
    m = _DISCLOSURE.search(text or "")
    return m.group(0) if m else None


SAFE_PRE_ID_LINE = ("Sorry, I can only go into the reason for the call once I've confirmed "
                    "I'm speaking with the right person.")

# ---- money -------------------------------------------------------------------------------
_UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
          "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
          "eighteen", "nineteen"]
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}


def _words_to_number(words: list[str]) -> int | None:
    total, cur, seen = 0, 0, False
    for w in words:
        if w in ("a", "and") and not seen and w == "a":
            cur = 1 if cur == 0 else cur
            continue
        if w == "and":
            continue
        if w in _UNITS:
            cur += _UNITS.index(w)
            seen = True
        elif w in _TENS:
            cur += _TENS[w]
            seen = True
        elif w == "hundred":
            cur = max(cur, 1) * 100
            seen = True
        elif w == "thousand":
            total += max(cur, 1) * 1000
            cur = 0
            seen = True
        else:
            break
    return total + cur if seen else None


def parse_spoken_amount(text: str) -> float | None:
    """'$50', '50 bucks', 'fifty dollars', 'a hundred and twenty', 'one fifty' -> a number.
    Returns None when there is no amount."""
    t = (text or "").lower().replace(",", "")
    m = re.search(r"\$\s?(\d+(?:\.\d{1,2})?)", t) or \
        re.search(r"\b(\d+(?:\.\d{1,2})?)\s*(?:dollars|bucks|a week|a fortnight|a month|per|each|every)", t) or \
        re.search(r"\b(\d+(?:\.\d{1,2})?)\b", t)
    if m:
        return float(m.group(1))
    tokens = re.findall(r"[a-z]+", t.replace("-", " "))
    for i, w in enumerate(tokens):
        if w in _UNITS or w in _TENS or w in ("a", "hundred") and i + 1 < len(tokens) and tokens[i + 1] == "hundred":
            # "one fifty" -> 150
            if w in _UNITS[1:10] and i + 1 < len(tokens) and tokens[i + 1] in _TENS:
                n2 = _TENS[tokens[i + 1]]
                if i + 2 < len(tokens) and tokens[i + 2] in _UNITS[1:10]:
                    n2 += _UNITS.index(tokens[i + 2])
                return float(_UNITS.index(w) * 100 + n2)
            n = _words_to_number(tokens[i:])
            if n:
                return float(n)
    return None


def parse_frequency(text: str) -> str | None:
    t = (text or "").lower()
    if re.search(r"\bfortnight|every two weeks|every 2 weeks|biweekly\b", t):
        return "fortnightly"
    if re.search(r"\bweek(ly)?\b", t):
        return "weekly"
    if re.search(r"\bmonth(ly)?\b|\bper month\b", t):
        return "monthly"
    return None


def money(x: float) -> str:
    """How code says an amount: 50 -> '$50', 620.5 -> '$620.50'."""
    return f"${x:,.0f}" if abs(x - round(x)) < 0.005 else f"${x:,.2f}"


# ---- payment plans -----------------------------------------------------------------------
PERIODS_PER_YEAR = {"weekly": 52, "fortnightly": 26, "monthly": 12}
MIN_INSTALMENT = {"weekly": 20.0, "fortnightly": 40.0, "monthly": 80.0}
MAX_TERM_MONTHS = 12
MAX_START_DAYS = 14


@dataclass
class PlanCheck:
    ok: bool
    reason: str
    instalment: float
    frequency: str
    start: date | None
    payments: int = 0
    min_allowed: float = 0.0


def check_plan(balance: float, instalment: float, frequency: str, start: date | None,
               today: date) -> PlanCheck:
    """The lender's plan policy. Every plan the agent offers or records goes through here."""
    freq = frequency if frequency in PERIODS_PER_YEAR else ""
    if not freq:
        return PlanCheck(False, "frequency must be weekly, fortnightly or monthly", instalment,
                         frequency, start)
    periods_in_term = PERIODS_PER_YEAR[freq] * MAX_TERM_MONTHS // 12
    min_for_term = round(balance / periods_in_term + 0.004, 2)
    min_allowed = max(MIN_INSTALMENT[freq], min_for_term)
    start = start or today + timedelta(days=7)
    base = PlanCheck(False, "", instalment, freq, start, min_allowed=min_allowed)
    if instalment <= 0:
        base.reason = "no amount given"
    elif instalment > balance:
        base.reason = f"instalment is more than the balance of {money(balance)}"
    elif instalment < min_allowed - 0.004:
        base.reason = (f"below the minimum of {money(min_allowed)} {freq} "
                       f"(clears the balance within {MAX_TERM_MONTHS} months)")
    elif not today <= start <= today + timedelta(days=MAX_START_DAYS):
        base.reason = f"first payment must be within {MAX_START_DAYS} days"
    else:
        base.ok = True
        base.reason = "ok"
        base.payments = int(-(-balance // instalment))
    return base
