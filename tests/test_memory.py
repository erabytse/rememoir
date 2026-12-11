import json
import sqlite3
import warnings

import pytest

from erabytse_rememoir import EmbedderError, HashEmbedder, Memory, RememoirDB
from erabytse_rememoir.cli import main as cli_main


@pytest.fixture
def mem(tmp_path):
    m = Memory(str(tmp_path / "t.db"))
    yield m
    m.close()


@pytest.fixture
def vmem(tmp_path):
    m = Memory(str(tmp_path / "v.db"), embedder=HashEmbedder())
    yield m
    m.close()


def test_keyword_search_is_accent_and_plural_insensitive(mem):
    mem.add("Facture d'électricité EDF de janvier : 145 euros", kind="invoice")
    mem.add("Recette du gâteau au chocolat", kind="note")
    hits = mem.search("factures electricite")
    assert len(hits) == 1
    assert "EDF" in hits[0].record.content
    assert hits[0].matched_by == ["keyword"]


def test_structured_filters(mem):
    mem.add("Plage en Italie", kind="photo", people=["Léo", "Sara"], tags=["vacances"], occurred_at="2016-07-14")
    mem.add("Noël chez mamie", kind="photo", people=["Sara"], occurred_at="2016-12-25T18:30:00")
    mem.add("Rentrée scolaire", kind="photo", people=["Léo"], occurred_at="2017-09-04")
    mem.add("Bulletin T1", kind="school", people=["Léo"], occurred_at="2016-12-01")

    in_2016 = mem.search(kind="photo", since="2016", until="2016")
    assert [h.record.content for h in in_2016] == ["Noël chez mamie", "Plage en Italie"]  # newest first
    leo = mem.search(kinds=["photo"], people_any=["leo"])  # accent-insensitive
    assert {h.record.content for h in leo} == {"Plage en Italie", "Rentrée scolaire"}
    both = mem.search(people_all=["Léo", "Sara"])
    assert [h.record.content for h in both] == ["Plage en Italie"]
    assert mem.count(tags_any=["VACANCES"]) == 1
    page2 = mem.search(kind="photo", limit=2, offset=2)
    assert [h.record.content for h in page2] == ["Plage en Italie"]
    july = mem.search(since="2016-07", until="2016-07")
    assert len(july) == 1


def test_namespace_isolation_and_no_sql_injection(mem):
    mem.add("Alice secret", namespace="alice")
    mem.add("Bob secret", namespace="bob")
    assert [h.record.content for h in mem.search("secret", namespace="alice")] == ["Alice secret"]
    # The 0.1.x code built SQL with an f-string: this value would have leaked every user.
    evil = "x' OR '1'='1"
    assert mem.search("secret", namespace=evil) == []
    assert mem.search("secret' OR 1=1 --", namespace="bob")[0].record.content == "Bob secret"


def test_vector_search_and_fusion(vmem):
    vmem.add("le chat dort sur le canapé")
    vmem.add("facture internet orange")
    hits = vmem.search("canapé chat")
    assert hits[0].record.content.startswith("le chat")
    assert set(hits[0].matched_by) == {"keyword", "vector"}
    assert vmem.stats()["vectors"] == 2


def test_forget_is_real(tmp_path):
    path = str(tmp_path / "f.db")
    m = Memory(path, embedder=HashEmbedder())
    rid = m.add("mot de passe du wifi: girafe42", tags=["wifi"])
    assert m.forget(rid) is True
    assert m.forget(rid) is False
    assert m.search("girafe42") == []
    m.close()
    con = sqlite3.connect(path)
    for table in ("records", "records_fts", "vectors", "record_tags"):
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    con.close()


def test_forget_where_requires_a_filter(mem):
    mem.add("a", namespace="kid")
    mem.add("b", namespace="kid")
    mem.add("c", namespace="parent")
    with pytest.raises(ValueError):
        mem.forget_where()
    assert mem.forget_where(namespace="kid") == 2
    assert mem.count() == 1


def test_expiry_and_prune(mem):
    mem.add("rappel cantine", kind="reminder", expires_at="2020-01-01")
    mem.add("souvenir durable")
    assert mem.count() == 1  # expired memories are hidden immediately
    assert mem.prune() == 1
    assert mem.count(include_expired=True) == 1


def test_reinforce_changes_ranking(mem):
    a = mem.add("réunion parents professeurs lundi")
    b = mem.add("réunion parents professeurs mardi")
    first = mem.search("réunion parents")[0].record.id
    other = b if first == a else a
    mem.reinforce(other, 3)
    assert mem.search("réunion parents")[0].record.id == other
    assert mem.reinforce(other, 10) == 5.0  # clamped
    with pytest.raises(KeyError):
        mem.reinforce("nope")


def test_update_reindexes(vmem):
    rid = vmem.add("brouillon", tags=["old"])
    vmem.update(rid, content="bulletin de Sara trimestre 2", tags=["ecole"], meta={"grade": 15})
    assert vmem.search("brouillon", min_similarity=0.2) == []  # vectors always have a nearest neighbour
    hit = vmem.search("bulletin Sara")[0]
    assert hit.record.id == rid and hit.record.tags == ["ecole"] and hit.record.meta == {"grade": 15}
    vmem.update(rid, meta={"term": 2})
    assert vmem.get(rid).meta == {"grade": 15, "term": 2}
    with pytest.raises(TypeError):
        vmem.update(rid, colour="red")


def test_embedder_failure_keeps_memory_then_reindex(tmp_path):
    class Flaky(HashEmbedder):
        down = True

        def embed(self, texts):
            if self.down:
                raise EmbedderError("ollama down")
            return super().embed(texts)

    emb = Flaky()
    m = Memory(str(tmp_path / "x.db"), embedder=emb)
    m.add("souvenir important")
    assert m.stats()["pending_vectors"] == 1
    assert m.search("souvenir")[0].matched_by == ["keyword"]  # still found
    emb.down = False
    assert m.reindex() == 1
    assert m.stats()["pending_vectors"] == 0
    m.close()


def test_export_import_roundtrip(tmp_path, mem):
    mem.add("Photo plage", kind="photo", people=["Léo"], occurred_at="2016-07-14", meta={"path": "a.jpg"})
    out = tmp_path / "dump.jsonl"
    assert mem.export_jsonl(str(out)) == 1
    other = Memory(str(tmp_path / "o.db"))
    assert other.import_jsonl(str(out)) == 1
    assert other.import_jsonl(str(out)) == 0  # idempotent
    rec = other.search(people_any=["Léo"])[0].record
    assert rec.meta == {"path": "a.jpg"} and rec.occurred_at == "2016-07-14T00:00:00"
    other.close()


def test_facets(mem):
    mem.add("a", kind="photo", occurred_at="2016-01-01", people=["Léo"])
    mem.add("b", kind="photo", occurred_at="2016-05-01", people=["Léo", "Sara"])
    mem.add("c", kind="photo", occurred_at="2019-05-01")
    f = mem.facets(kind="photo")
    assert f["years"] == {"2016": 2, "2019": 1}
    assert f["people"] == {"leo": 2, "sara": 1}


def test_validation(mem):
    with pytest.raises(ValueError):
        mem.add("   ")
    with pytest.raises(ValueError):
        mem.add("x", occurred_at="hier")


def test_legacy_api(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        db1 = RememoirDB(user_id="alice", db_path=str(tmp_path))
        db2 = RememoirDB(user_id="bob", db_path=str(tmp_path))
    db1.add("Alice aime le open-source", context_tags=["pref"])
    db2.add("Bob aime le café")
    assert [r.content for r in db1.search("aime")] == ["Alice aime le open-source"]
    assert db1.search("aime", context_tags=["pref"])[0].tags == ["pref"]


def test_cli(tmp_path, capsys):
    db = str(tmp_path / "c.db")
    assert cli_main(["--db", db, "add", "Facture EAU mars", "--kind", "invoice", "--date", "2024-03-02"]) == 0
    capsys.readouterr()
    cli_main(["--db", db, "search", "facture", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data[0]["kind"] == "invoice"
    cli_main(["--db", db, "stats"])
    assert json.loads(capsys.readouterr().out)["records"] == 1


def test_core_imports_with_standard_library_only():
    """The README promises zero core dependencies: import with site-packages disabled."""
    import subprocess
    import sys
    from pathlib import Path

    src = str(Path(__file__).resolve().parent.parent / "src")
    code = f"import sys; sys.path.insert(0, {src!r}); import erabytse_rememoir"
    result = subprocess.run([sys.executable, "-S", "-I", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
