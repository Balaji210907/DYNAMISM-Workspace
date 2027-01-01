"""Release checks covering the three local conversion catalogs and flashcard citations."""

import base64
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import UploadFile

from dynamism.api.v1.conversions import _run_conversion_tool
from dynamism.errors import DynamismError
from dynamism.services.agents import runtime
from dynamism.services.conversion import everyday, hub, toolkit


@pytest.mark.parametrize(("module", "count"), [(hub, 54), (toolkit, 38), (everyday, 21)])
def test_catalog_matches_dispatch(module, count):
    catalog = module.catalog_payload()
    ids = [item["id"] for item in catalog["tools"]]
    assert len(ids) == catalog["count"] == len(set(ids)) == count
    assert set(ids) == set(module._HANDLERS)
    with pytest.raises(DynamismError) as exc:
        module.run_tool("unknown-tool", [], {})
    assert exc.value.status == 404


def test_upload_limits_are_enforced_before_dispatch(monkeypatch):
    run = Mock()
    monkeypatch.setattr(hub, "MAX_TOTAL_BYTES", 4)
    stream = BytesIO(b"abcdef")
    items = [UploadFile(BytesIO(b"123"), size=3), UploadFile(stream)]
    with pytest.raises(DynamismError) as exc:
        _run_conversion_tool(run, "file-hash", items, "{}")
    assert exc.value.status == 413
    assert stream.tell() == 2
    for files, options in [(items * 21, "{}"), ([], "[]"), ([], "{")]:
        with pytest.raises(DynamismError) as exc:
            _run_conversion_tool(run, "file-hash", files, options)
        assert exc.value.status == 422
    run.assert_not_called()


def test_static_html_email_and_markdown(monkeypatch):
    markup = '<style>p{color:red}</style><p class="sample">Report</p><img src="external.png">'
    renderer = Mock(return_value=b"pdf")
    monkeypatch.setattr(hub, "_html_to_pdf", renderer)
    hub.run_tool("html-to-pdf", [hub.Uploaded("file.html", markup.encode())], {})
    email = hub._email_to_outputs(headers={}, body_text="", body_html=markup, attachments=[])
    for result in [renderer.call_args.args[0], email[0].data.decode(), everyday._markdown_to_html(markup)]:
        assert "<p>Report</p>" in result
        assert "external.png" not in result and "p{color:red}" not in result


def test_local_conversions():
    result = _run_conversion_tool(
        hub.run_tool, "file-hash", [UploadFile(BytesIO(b"abc"), filename="a.txt")], "{}"
    )
    assert b"ba7816bf8f01cfea" in base64.b64decode(result["outputs"][0]["data_base64"]).lower()
    result = everyday.run_tool("text-cleaner", [], {"text": "   local   text "})
    assert b"local text" in base64.b64decode(result["outputs"][0]["data_base64"])
    result = toolkit.run_tool("uuid-generator", [], {})
    assert result["count"] and result["outputs"][0]["size_bytes"] > 0


def test_flashcards_do_not_inherit_unrelated_sources():
    block = {"type": "diagram", "kind": "source_derived_claim", "evidence_ids": []}
    context = SimpleNamespace(
        state={"result": {"blocks": [block]}, "evidence": [{"id": "unrelated"}]},
        skill_loaded=SimpleNamespace(manifest=SimpleNamespace(input_schema={}, output_schema={})),
        instruction="Deliverable definition: vis.flashcards",
        check_cancelled=Mock(),
        append_warning=Mock(),
        agent=SimpleNamespace(quality=SimpleNamespace(require_citations=True)),
    )
    with pytest.raises(runtime.ExecutionFailed):
        runtime._citation_attach(context)
    assert block["evidence_ids"] == []
