"""Registry of every experiment: its rule, evidence, variants tried and verdict, in experiments.toml.

    python experiments.py                 # summary: verdicts, evidence behind live strategies, multiple-testing view
    python experiments.py --check         # verify every recorded rule fingerprint (exit 1 on a mismatch)
    python experiments.py --fingerprint research/kalshi_gas.py --start "RULE (fixed" --end "END RULE"

Why: verdicts lived only in CLAUDE.md prose, nothing caught an edit to a frozen rule outside the few constants that
tests pin, and nobody could say how many variants had been tried across studies (the multiple-testing problem).

Fingerprints. A rule is identified by a hash of part of its source file, recorded when the rule was fixed (`since =
"fixed"`, re-verified here) or when this registry was created (`since = "registry"`, Dec 4 2026: proves nothing about
earlier edits, only catches later ones). The scripts used several conventions, so the registry stores the recipe:
  scope  "doc" (the module docstring as written), "doc_clean" (inspect-cleaned docstring) or "file" (the whole file)
  start / end  optional markers: hash from the start marker up to (not including) the end marker, or to the end
  algo   "sha256" or "sha1"; value = the first 8 hex characters
A deliberate change to a frozen rule is recorded under the experiment's `changes` (date, from, to, reason) and
`rule.value` moves to the new hash. The test suite fails on any mismatch, so nothing changes silently.

Evidence levels, weakest to strongest; never pool them: historical_backtest, descriptive, simulated_fill (logged
books, simulated fills), price_log (forward logged quotes), paper, shadow, real.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import math
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT / "experiments.toml"

EVIDENCE = ("historical_backtest", "descriptive", "simulated_fill", "price_log", "paper", "shadow", "real")
STATUS = (
    "pass",              # passed its fixed rule
    "fail",              # failed its fixed rule
    "not_supported",     # the study's question answered no (fixed rule or clear descriptive result)
    "collecting",        # running; no verdict yet
    "lead",              # promising, never tested on fresh data
    "pass_not_replicated",  # passed on history, failed to replicate forward
    "retracted",         # result withdrawn (an artifact)
    "void",              # the verdict itself was invalid
    "stopped",           # a live / paper run stopped by its stops or by a decision
    "descriptive",       # measurement, no trade verdict
    "unrecorded",        # a verdict was due but isn't written down
)
SCOPES, ALGOS = ("doc", "doc_clean", "file"), ("sha256", "sha1")


@dataclass
class Rule:
    path: str
    value: str
    scope: str = "doc"
    algo: str = "sha256"
    start: str | None = None
    end: str | None = None
    since: str = "registry"


@dataclass
class Experiment:
    id: str
    title: str
    status: str
    evidence: str
    summary: str
    markets: list[str] = field(default_factory=list)
    fixed: str | None = None            # date the rule was fixed (ISO)
    verdict_date: str | None = None
    variants: int | None = None         # variants / cells compared before a pick (None = not recorded)
    live: str | None = None             # what runs on it now: "real", "shadow", "paper", "logging" or None
    rule: Rule | None = None
    changes: list[dict] = field(default_factory=list)
    notes: str = ""


def fingerprint(path: str | Path, scope: str = "doc", algo: str = "sha256", start: str | None = None,
                end: str | None = None) -> str:
    src = (ROOT / path).read_text() if not Path(path).is_absolute() else Path(path).read_text()
    if scope == "file":
        text = src
    else:
        text = ast.get_docstring(ast.parse(src), clean=(scope == "doc_clean"))
        if text is None:
            raise ValueError(f"{path} has no module docstring")
    if start is not None:
        i = text.index(start)
        j = text.index(end, i) if end is not None else len(text)
        text = text[i:j]
    return hashlib.new(algo, text.encode()).hexdigest()[:8]


def load(path: str | Path = REGISTRY) -> list[Experiment]:
    data = tomllib.loads(Path(path).read_text())
    out = []
    for e in data.get("experiment", []):
        e = dict(e)
        r = e.pop("rule", None)
        out.append(Experiment(**e, rule=Rule(**r) if r else None))
    return out


def validate(exps: list[Experiment]) -> list[str]:
    """Problems with the registry's content (not fingerprints)."""
    errs, seen = [], set()
    for e in exps:
        where = f"{e.id}:"
        if e.id in seen:
            errs.append(f"{where} duplicate id")
        seen.add(e.id)
        if e.status not in STATUS:
            errs.append(f"{where} status {e.status!r} not in {STATUS}")
        if e.evidence not in EVIDENCE:
            errs.append(f"{where} evidence {e.evidence!r} not in {EVIDENCE}")
        if e.live not in (None, "real", "shadow", "paper", "logging"):
            errs.append(f"{where} live {e.live!r}")
        for d in (e.fixed, e.verdict_date):
            if d is not None:
                try:
                    date.fromisoformat(d)
                except ValueError:
                    errs.append(f"{where} bad date {d!r}")
        if e.variants is not None and e.variants < 1:
            errs.append(f"{where} variants must be >= 1 (or left out when unknown)")
        if not e.summary.strip():
            errs.append(f"{where} empty summary")
        if e.rule:
            r = e.rule
            if r.scope not in SCOPES or r.algo not in ALGOS or r.since not in ("fixed", "registry"):
                errs.append(f"{where} bad rule recipe")
            if not (ROOT / r.path).exists():
                errs.append(f"{where} rule file {r.path} missing")
            if len(r.value) != 8:
                errs.append(f"{where} rule value must be 8 hex characters")
        for c in e.changes:
            if not {"date", "from", "to", "reason"} <= set(c):
                errs.append(f"{where} a change needs date, from, to and reason")
    return errs


def check(exps: list[Experiment]) -> list[str]:
    """Fingerprint mismatches: frozen rules whose text no longer hashes to the recorded value."""
    bad = []
    for e in exps:
        if not e.rule:
            continue
        r = e.rule
        try:
            got = fingerprint(r.path, r.scope, r.algo, r.start, r.end)
        except (ValueError, OSError) as exc:
            bad.append(f"{e.id}: {r.path}: {exc}")
            continue
        if got != r.value:
            bad.append(f"{e.id}: {r.path} hashes to {got}, registry says {r.value} (record a change if this was deliberate)")
    return bad


def summary(exps: list[Experiment]) -> str:
    out = [f"{len(exps)} experiments, {sum(1 for e in exps if e.rule)} with a fingerprinted rule "
           f"({sum(1 for e in exps if e.rule and e.rule.since == 'fixed')} verified from when the rule was fixed)"]
    out.append("\nBy status:")
    for s in STATUS:
        n = [e for e in exps if e.status == s]
        if n:
            out.append(f"  {s:<20} {len(n):>3}")
    out.append("\nBy evidence level:")
    for v in EVIDENCE:
        n = [e for e in exps if e.evidence == v]
        if n:
            out.append(f"  {v:<20} {len(n):>3}")
    live = [e for e in exps if e.live]
    if live:
        out.append("\nWhat runs now, and the evidence under it:")
        for e in sorted(live, key=lambda e: ("real", "shadow", "paper", "logging").index(e.live)):
            out.append(f"  [{e.live}] {e.id}: {e.status} ({e.evidence}) - {e.summary}")
    known = [e for e in exps if e.variants]
    tried = sum(e.variants for e in known)
    passes = [e for e in exps if e.status in ("pass", "pass_not_replicated")]
    out.append(f"\nMultiple testing: {tried} variants recorded on {len(known)} experiments "
               f"({len(exps) - len(known)} more with no count). At a 5% false-positive rate per variant, chance alone gives "
               f"~{0.05 * tried:.0f} 'significant' variants; a family-wide 5% (Bonferroni over {tried}) needs "
               f"p < {0.05 / max(tried, 1):.1e} (|t| > {bonferroni_t(tried):.1f}).")
    out.append(f"Passes on record ({len(passes)}): " + ", ".join(f"{e.id} [{e.evidence}]" for e in passes))
    open_ = [e for e in exps if e.status in ("collecting", "unrecorded")]
    if open_:
        out.append("\nOpen (collecting or verdict not written down): " + ", ".join(e.id for e in open_))
    return "\n".join(out)


def bonferroni_t(n: int, alpha: float = 0.05) -> float:
    """Two-sided normal critical value for alpha / n (bisection; no scipy)."""
    target = alpha / max(n, 1)
    lo, hi = 0.0, 40.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if math.erfc(mid / math.sqrt(2)) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--registry", default=str(REGISTRY))
    ap.add_argument("--check", action="store_true", help="verify fingerprints and registry content")
    ap.add_argument("--fingerprint", metavar="PATH", help="print a file's fingerprint (with --scope/--algo/--start/--end)")
    ap.add_argument("--scope", default="doc", choices=SCOPES)
    ap.add_argument("--algo", default="sha256", choices=ALGOS)
    ap.add_argument("--start")
    ap.add_argument("--end")
    a = ap.parse_args(argv)
    if a.fingerprint:
        print(fingerprint(a.fingerprint, a.scope, a.algo, a.start, a.end))
        return 0
    exps = load(a.registry)
    problems = validate(exps) + check(exps)
    if a.check:
        print("\n".join(problems) if problems else f"ok: {len(exps)} experiments, every fingerprint matches")
        return 1 if problems else 0
    print(summary(exps))
    if problems:
        print("\nPROBLEMS:\n" + "\n".join(problems))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
