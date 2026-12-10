import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from vericlaim.__main__ import CLAIMS, CONTRACT, POLICIES, ROOT
from vericlaim.inputs import read_json
from vericlaim.web import create_server


@pytest.fixture
def server_url():
    with create_server(CLAIMS, POLICIES, CONTRACT, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def analyze(server_url, payload):
    request = Request(server_url + "/api/analyze", data=json.dumps(payload).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def test_demo_interface_returns_real_decision_and_proofs(server_url):
    with urlopen(server_url, timeout=5) as page:
        assert "Dossiers de sinistre" in page.read().decode("utf-8")
    with urlopen(server_url + "/api/cases", timeout=5) as cases:
        assert len(json.load(cases)["cases"]) == 4
    result = analyze(server_url, {"case_id": "CLM-SYN-001"})
    assert result["decision"]["eligible_amount_eur"] == 1550
    assert result["evidence"]["claim_id"] == "CLM-SYN-001"


def test_import_uses_selected_devis_and_handles_its_absence(server_url):
    form = read_json(CLAIMS)[0]
    estimate = (ROOT / "data/sample-claim/repair-estimate.txt").read_text(encoding="utf-8")
    result = analyze(server_url, {"form": form, "estimate": estimate})
    assert result["decision"]["eligible_amount_eur"] == 1550
    result = analyze(server_url, {"form": form, "estimate": None})
    assert result["decision"]["route"] == "human_review"
    assert result["evidence"]["consistency"]["issues"] == ["Devis texte manquant."]


def test_import_rejects_a_list_of_forms(server_url):
    with pytest.raises(HTTPError) as error:
        analyze(server_url, {"form": read_json(CLAIMS)})
    assert error.value.code == 400
