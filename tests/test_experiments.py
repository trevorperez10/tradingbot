"""The experiment registry: valid content, and no frozen rule changes silently."""

import ast
from pathlib import Path

import pytest

import experiments as X

ROOT = Path(X.__file__).resolve().parent

# Modules whose docstring holds a frozen rule (the live paper accounts and simulations). Each must be registered.
FROZEN_MODULES = ("pmus_score.py", "pmus_paper.py", "pmus_quick.py", "pmus_cut.py", "pmus_pre_paper.py", "mm_sim.py",
                  "mmk_sim.py")


@pytest.fixture(scope="module")
def exps():
    return X.load()


def test_registry_content_is_valid(exps):
    assert X.validate(exps) == []
    assert len(exps) >= 60


def test_every_frozen_rule_still_matches_its_fingerprint(exps):
    # A failure here means a frozen rule's text changed. If that was deliberate, record it under the experiment's
    # `changes` and update rule.value; never edit the hash alone.
    assert X.check(exps) == []


def test_every_frozen_module_is_registered(exps):
    paths = {e.rule.path for e in exps if e.rule}
    assert set(FROZEN_MODULES) <= paths


def test_research_scripts_with_a_fixed_rule_are_registered(exps):
    """A research script whose docstring says its rule was fixed must have a fingerprinted entry."""
    paths = {e.rule.path for e in exps if e.rule}
    missing = []
    for f in sorted((ROOT / "research").glob("*.py")):
        doc = ast.get_docstring(ast.parse(f.read_text())) or ""
        if "RULE (fixed" in doc or "HISTORY RULE (fixed" in doc:
            rel = f"research/{f.name}"
            if rel not in paths:
                missing.append(rel)
    assert missing == []


def test_hashes_recorded_when_rules_were_fixed_are_reproduced():
    # Values written in reports / CLAUDE.md when each rule was fixed; each script used its own recipe.
    assert X.fingerprint("research/kalshi_gas.py", start="RULE (fixed", end="END RULE") == "1273296d"
    assert X.fingerprint("research/kalshi_pmus_nonsports.py", start="HISTORY RULE") == "e5f5bd6d"
    assert X.fingerprint("research/pmus_soccer.py", scope="file") == "35421e6f"
    assert X.fingerprint("research/pmus_maker_sim.py", scope="doc_clean", algo="sha1") == "c6add367"
    assert X.fingerprint("research/kalshi_mentions.py") == "624c2383"
    assert X.fingerprint("research/funding_carry.py", start="RULE (fixed", end="END RULE") == "63478646"
    assert X.fingerprint("research/insider_buying.py", start="RULE (fixed", end="END RULE") == "0c648719"
    assert X.fingerprint("mm_forward.py", start="RULE (fixed", end="END RULE") == "aea26b1d"


def test_a_changed_rule_is_caught(tmp_path):
    rule = tmp_path / "rule.py"
    rule.write_text('"""RULE: buy at 4%."""\n')
    reg = tmp_path / "reg.toml"
    h = X.fingerprint(rule)
    reg.write_text(f'''[[experiment]]
id = "x"
title = "t"
status = "collecting"
evidence = "paper"
summary = "s"
[experiment.rule]
path = "{rule}"
value = "{h}"
''')
    e = X.load(reg)
    assert X.check(e) == []
    rule.write_text('"""RULE: buy at 3%."""\n')
    assert len(X.check(e)) == 1 and "registry says" in X.check(e)[0]


def test_bad_entries_are_rejected():
    bad = [X.Experiment(id="a", title="t", status="great", evidence="vibes", summary="", variants=0,
                        fixed="Nov 5", changes=[{"date": "2026-12-04"}]),
           X.Experiment(id="a", title="t", status="pass", evidence="real", summary="ok")]
    errs = X.validate(bad)
    for needle in ("status", "evidence", "variants", "bad date", "empty summary", "a change needs", "duplicate id"):
        assert any(needle in e for e in errs), needle


def test_summary_counts_and_bonferroni(exps):
    s = X.summary(exps)
    assert "Multiple testing:" in s and "What runs now" in s
    assert X.bonferroni_t(1) == pytest.approx(1.96, abs=0.01)
    assert X.bonferroni_t(100) == pytest.approx(3.48, abs=0.01)


def test_real_and_paper_evidence_are_separate_entries(exps):
    """Each strategy's evidence levels stay in their own entries: never pooled."""
    live = {e.live for e in exps if e.live}
    assert {"real", "shadow", "paper"} <= live
    for e in exps:
        if e.live in ("real", "shadow", "paper"):
            assert e.evidence == e.live, e.id
