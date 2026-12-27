"""J4-B3-A : le corpus final scellé est complet, intact et n'autorise rien. Aucun appel réseau."""
import json

import pytest

from tests.qualification_j4b.final import scellement


def test_the_sealed_corpus_is_intact_and_still_coherent():
    data = scellement.verify()
    assert scellement.ready() == []
    assert data["effectifs"] == scellement.counts() == {
        "evaluation": 40, "personnalisation": 50, "demandes_de_reponse": 18, "reponses": 24, "parcours": 4}
    assert set(data["corpus"]) == set(scellement.CASES) and set(data["preuves"]) == set(scellement.EVIDENCE)


def test_the_seal_keeps_the_reservations_and_authorizes_nothing():
    data = json.loads(scellement.SEAL.read_text(encoding="utf-8"))
    text = " ".join(data["reserves"])
    assert "isolement non établi" in text and "F-Q-49" in text and "avant tout appel aux évaluateurs" in text
    assert "aucun appel payant" in data["autorisation"]


def test_a_seal_is_never_rewritten_and_any_change_is_refused(tmp_path, monkeypatch):
    with pytest.raises(FileExistsError):
        scellement.seal()
    data = json.loads(scellement.SEAL.read_text(encoding="utf-8"))
    for part in ("corpus", "preuves"):
        forged = json.loads(json.dumps(data))
        forged[part][next(iter(forged[part]))] = "0" * 64
        (tmp_path / part).write_text(json.dumps(forged), encoding="utf-8")
        monkeypatch.setattr(scellement, "SEAL", tmp_path / part)
        with pytest.raises(scellement.SealError):
            scellement.verify()
