"""Source selection must never create facts, broaden permissions or count a page twice."""

from types import SimpleNamespace

import pytest

from dynamism.services.agents.runtime import (
    ManifestError,
    _needs_citation_repair,
    _restore_evidence_aliases,
    _scan_excerpts,
    _selected_report,
)


def test_scan_selection_preserves_exact_lines_and_resolves_only_selected_ids():
    north = "North did not deliver 120 units"
    south = "South delivered 80 units"
    page = f"{north}\n{south}"
    evidence = [
        {"evidence_kind": kind, "text": text}
        for kind, text in [("QUOTE", page), ("OCR_TEXT", north), ("OCR_TEXT", south), ("OCR_TEXT", page)]
    ]
    evidence.append({"evidence_kind": "METADATA", "text": "Page size"})
    ctx = SimpleNamespace(state={"evidence": evidence}, instruction="Report\nLanguage: en (English)")
    lines = _scan_excerpts(ctx)
    assert lines == {"E2": north, "E3": south}
    report = _selected_report({"summary": "E2", "findings": ["E3", "E2", "E3"]}, lines)
    _restore_evidence_aliases(report, {"E2": "north_id", "E3": "south_id"})
    blocks = [block for section in report["sections"][:2] for block in section["blocks"]]
    assert [(b["text"], b["evidence_ids"]) for b in blocks] == [(north, ["north_id"]), (south, ["south_id"])]
    sources = {"north_id": north, "south_id": south}
    assert not _needs_citation_repair(report, set(sources), sources)
    blocks[0]["text"] = south
    assert _needs_citation_repair(report, set(sources), sources)
    blocks[0]["text"] = "North delivered 120 units"
    assert _needs_citation_repair(report, set(sources), sources)
    ctx.instruction = "Report\nLanguage: hi (Hindi)"
    assert not _scan_excerpts(ctx)
    ctx.instruction = "Report\nLanguage: en (English)"
    evidence[0]["text"] += "\nAn additional qualification"
    assert not _scan_excerpts(ctx)


@pytest.mark.parametrize("findings", [["E1"], ["E3"], [], ["E2", "Invented text"]])
def test_scan_selection_rejects_missing_unknown_and_unusable_references(findings):
    with pytest.raises(ManifestError):
        _selected_report({"summary": "E1", "findings": findings}, {"E1": "One", "E2": "Two"})


def test_diagram_node_ids_are_not_citations():
    diagram = {"type": "diagram", "kind": "source_derived_claim", "evidence_ids": ["n1"]}
    assert _needs_citation_repair(diagram, {"evd_1"}, {})



@pytest.mark.parametrize("definition", ["writ.executive_brief", "writ.research_summary"])
def test_summary_recovery_keeps_original_contract(definition):
    lines = {"E1": "No approval was granted.", "E2": "Delivery is conditional."}
    content = _selected_report({"summary": "E2", "findings": ["E1"]}, lines, definition)
    assert content["definition_id"] == definition
    assert [section["id"] for section in content["sections"]] == ["summary", "key_points"]
    assert content["sections"][1]["blocks"][0]["text"] == lines["E1"]
    assert content["sections"][1]["blocks"][0]["evidence_ids"] == ["E1"]


def test_scan_recovery_does_not_mix_pages():
    evidence = [
        {"evidence_kind": "OCR_TEXT", "text": f"Page {page}", "location": {"page_number": page}}
        for page in [1, 2]
    ]
    ctx = SimpleNamespace(state={"evidence": evidence}, instruction="Report\nLanguage: en (English)")
    assert not _scan_excerpts(ctx)



def test_briefing_selection_cannot_turn_findings_into_advice():
    selection = {"summary": "E1", "findings": ["E2"], "analysis": [], "recommendations": ["E2"], "next_steps": ["E3"]}
    lines = {"E1": "Orders were delayed.", "E2": "The cause is unknown.", "E3": "Review orders on Friday."}
    content = _selected_report(selection, lines, "pres.technical_briefing")
    assert [s["id"] for s in content["sections"]] == ["context", "findings", "next_steps"]
    assert content["sections"][-1]["blocks"][0]["text"] == lines["E3"]
    selection["analysis"] = ["E4"]
    with pytest.raises(ManifestError):
        _selected_report(selection, lines, "pres.technical_briefing")
