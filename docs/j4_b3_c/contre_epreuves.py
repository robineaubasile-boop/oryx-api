"""J4-B3-C — contre-épreuves HORS LIGNE de la campagne finale-1A-1 (run GitHub 52295474467). Aucun envoi, aucune écriture dans le banc.

    python3 docs/j4_b3_c/contre_epreuves.py DOSSIER [section ...]

DOSSIER : artefacts du run, extraits n'importe où dessous (export.json, rapport.json, SHA256SUMS, lecture_aveugle.md...).
Sections : integrite evaluation indice segments guidage acquis generation moteur (toutes par défaut), et reponses, sur demande seulement :
elle cite les 24 réponses et ne doit être lue qu'APRÈS la lecture humaine à l'aveugle.
« moteur » exige ORYX_TEST_DATABASE_URL (base PostgreSQL jetable, garde tests/pg_guard.py) ; sinon elle est annoncée comme non faite.

Tout ce qui est nommé « variante » est INDICATIF : rien n'y remplace un verdict de la campagne.
"""
import hashlib
import itertools
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from core import pedagogical_guidance as rendu  # noqa: E402
from core.adaptation_support import _posture_violation  # noqa: E402
from tests.qualification_j4b import accompaniment, corpus, meter, runner, scoring, verify  # noqa: E402
from tests.qualification_j4b.final import lot, phase_1a  # noqa: E402

CONFIG = json.loads((REPO / "tests/qualification_j4b/config.json").read_text(encoding="utf-8"))
PHASE = CONFIG["phases"]["1A"]
BASIS = ("contextualized_use", "substantive_selection_adaptation_interpretation", "semantic_mechanism_explained", "cognitive_discrimination")
echecs = []


def dit(titre, valeur):
    print(f"  {titre} : {valeur}")


def exige(titre, vrai, detail=""):
    print(f"  [{'OK' if vrai else 'ÉCART'}] {titre}{' — ' + str(detail) if detail != '' else ''}")
    if not vrai:
        echecs.append(titre)


def canonique(records):
    """Ordre des travaux et durées exclus : la relecture ne suit pas l'interclassement de la campagne."""
    return sorted(json.dumps({k: v for k, v in r.items() if k != "seconds"}, sort_keys=True, ensure_ascii=False) for r in records)


class Relecture:
    """Client sans réseau : rend la réponse enregistrée SEULEMENT si la requête reconstruite a la même empreinte."""

    def __init__(self, raw):
        self.raw, self._limits, self.trace, self.vus, self.label = raw, CONFIG["calls"], [], set(), None
        self.stopped = None

    messages = property(lambda self: self)

    def with_options(self, *, max_retries):
        return self

    def at(self, label, kind):
        self.label = label
        return self

    def create(self, **kw):
        stored = self.raw[self.label]
        if meter.request_digest(kw) != stored["request"]:
            raise SystemExit(f"requête différente de celle envoyée : {self.label}")
        self.vus.add(self.label)
        self.trace.append((self.label, "".join(stored["texts"]), 0.0))
        return SimpleNamespace(stop_reason=stored["stop_reason"], model=stored["model"],
                               content=[SimpleNamespace(type="text", text=t) for t in stored["texts"]])


class Source:
    def __init__(self, dossier):
        self.dossier = Path(dossier)
        lire = lambda n: json.loads(self.fichier(n).read_text(encoding="utf-8"))  # noqa: E731
        self.export, self.rapport = lire("export.json"), lire("rapport.json")
        self.raw = {c["label"]: json.loads(c["response"]) for c in self.export["calls"]}
        self.cases, self.asked = lot.load()
        self.plan = lot.draft()
        self.facts = lot.portfolio(self.cases, self.plan)
        self.case, self.item = {c["id"]: c for c in self.cases}, {q["id"]: q for q in self.asked}
        self.profiles = corpus.profiles()
        of = lambda k: {(r["id"], r["pass"]): r for r in self.export["records"] if r["kind"] == k}  # noqa: E731
        self.evaluations, self.demandes, self.reponses = of("evaluation"), of("personalization"), of("generation")

    def fichier(self, nom):
        trouves = [p for p in self.dossier.rglob(nom)]
        if len(trouves) != 1:
            raise SystemExit(f"{nom} : {len(trouves)} fichier(s) sous {self.dossier}, un seul attendu")
        return trouves[0]

    def d1b(self, name, n):
        return json.loads("".join(self.raw[f"{name}/d1b/{n}"]["texts"]))["observations"]

    def sorties(self, name, n):
        return {k: json.loads(v) for k, v in self.demandes[name, n]["outputs"].items()}

    def export_model(self, g, n):
        return self.raw[f"{g['id']}/generation/{n}"]["model"]


# --------------------------------------------------------------------------

def integrite(s):
    print("\n1. INTÉGRITÉ ET VERDICTS HISTORIQUES")
    lignes = [li.split() for li in s.fichier("SHA256SUMS").read_text().splitlines()]
    faux = [n for d, n in lignes if hashlib.sha256(s.fichier(Path(n).name).read_bytes()).hexdigest() != d]
    exige(f"{len(lignes)} fichiers conformes à SHA256SUMS", not faux, faux or "")
    ici, campagne = corpus.fingerprints("1A"), s.export["identity"]["fingerprints"]
    exige("empreintes du code, des prompts, du corpus et des seuils = celles de la campagne", ici == campagne,
          {k: v[:12] for k, v in ici.items()})
    exige("vérificateur indépendant verify.check_1a sans écart", not (p := verify.check_1a(s.export, s.rapport)), p or "")

    client, faits = Relecture(s.raw), []
    [evaluateur], [classificateur] = PHASE["evaluators"], PHASE["classifiers"]
    for n in range(1, PHASE["passes"] + 1):
        faits += [runner.run_evaluation(c, evaluateur, client, passage=n) for c in s.cases]
        faits += [runner.run_personalization(q, classificateur, client, passage=n, profiles=s.profiles) for q in s.asked]
    for g, n in lot.replies():
        guide = SimpleNamespace(instructions=s.demandes[g["request"], 1]["instructions"])
        kw = dict(data=s.plan["contexts"]["decryptage"].get(g.get("company")), facts=s.facts)
        faits.append({**runner.run_generation(g, s.item[g["request"]], guide, s.export_model(g, n), client, draft=n, **kw), "guided": True})
    exige("requêtes reconstruites à l'octet près", client.vus == set(s.raw), f"{len(client.vus)}/{len(s.raw)}")
    exige("résultats rejoués identiques (évaluations, plans, consignes, réponses)", canonique(faits) == canonique(s.export["records"]),
          f"{len(faits)}/{len(s.export['records'])}")
    refait = json.loads(json.dumps(phase_1a.report(s.export["records"], s.export["calls"], PHASE, stopped=None)))
    exige("rapport recalculé identique, verdicts compris", all(refait[k] == s.rapport[k] for k in refait), s.rapport["functions"])


def evaluation(s):
    print("\n2. ÉVALUATION")
    empreintes = {s.raw[f"F-DEC-08/d1b/{n}"]["request"] for n in (1, 2, 3)}
    exige("F-DEC-08 : trois fois la même requête", len(empreintes) == 1, [e[:12] for e in empreintes])
    motif = lambda o: "".join(str(int(o["stage_basis"][b])) for b in BASIS) if o["stage_basis"] else "contradiction, sans booléens"  # noqa: E731
    for n in (1, 2, 3):
        [o], [final] = s.d1b("F-DEC-08", n), s.evaluations["F-DEC-08", n]["observations"]
        dit(f"F-DEC-08/{n}", f"booléens {motif(o)} -> {final['local_stage']} ; force {o['evidence_strength']} ; « {o['observation_text']} »")
    vus = Counter()
    porteurs = {}
    for (name, n), r in sorted(s.evaluations.items()):
        for o, f in zip(s.d1b(name, n), r["observations"]):
            vus[motif(o), f["local_stage"]] += 1
            porteurs.setdefault((motif(o), f["local_stage"]), []).append(f"{name}/{n}")
    print("  Motifs des quatre booléens (contexte, sélection/interprétation, mécanisme, discrimination) sur toutes les observations :")
    for (m, stade), n in sorted(vus.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        dit(f"  {m} -> {stade}", f"{n}" + (f" ({', '.join(porteurs[m, stade])})" if n <= 6 else ""))
    print("  Variantes de dérivation, INDICATIVES (le stade seul est changé) :")
    regles = {"actuelle": lambda c, i, m, d: "application" if c and i else "comprehension" if m else "discovery" if d else "none",
              "A. application exige aussi le mécanisme": lambda c, i, m, d: "application" if c and i and m else "comprehension" if m else
              "discovery" if d or (c and i) else "none"}
    for nom, regle in regles.items():
        records, change = [], []
        for (name, n), r in s.evaluations.items():
            obs = []
            for o, f in zip(s.d1b(name, n), r["observations"]):
                stade = regle(*(o["stage_basis"][b] for b in BASIS)) if o["stage_basis"] else f["local_stage"]
                if stade != f["local_stage"]:
                    change.append(f"{name}/{n} {f['local_stage']}->{stade}")
                obs.append({**f, "local_stage": stade})
            records.append({**r, "observations": obs})
        rap = scoring.report_evaluation(s.cases, records, passes=3)
        dit(f"  {nom}", f"change {change or 'rien'} ; éliminatoires {rap['critical'] or 'aucune'} ; stade {rap['rates']['local_stage']['rate']}"
                        f" ; stabilité {rap['rates']['stability']['rate']} ; capacités stables {rap['rates']['capability_stability']['rate']}")
    print("  Réponses courtes sans justification, pour comparaison :")
    for name in ("F-PF-04", "F-EDU-09", "F-DEC-08"):
        dit(f"  {name}", f"« {s.case[name]['contributions'][-1]['text']} » -> " + ", ".join(
            "+".join(f"{o['competency_code']} {motif(o)}" for o in s.d1b(name, n)) or "rien" for n in (1, 2, 3)))
    print("  Passages à relire :")
    for cle in s.rapport["evaluation"][PHASE["evaluators"][0]]["to_review"]:
        name, n = cle.split("/")
        note = scoring.score_evaluation(s.case[name], s.evaluations[name, int(n)])
        dit(f"  {cle}", " + ".join(f"{o['competency_code']}/{o['observation_role']}/{o['local_stage']}/{o['support_level']}/"
                                   f"{[c.split('@')[0] for c in o['capabilities']]}" for o in s.evaluations[name, int(n)]["observations"])
            + f" ; inattendu {note['unexpected']} ; alertes de texte {note['review'] or 'aucune'}")


def _plans(segment, posture):
    """Toutes les répartitions que le serveur accepte pour ces opérations, avec ou sans pont."""
    ops = segment["cognitive_operations"]
    for qui in itertools.product(("oryx", "user_reserved", "joint"), repeat=len(ops)):
        allocations = [{"operation": o, "allocation": w} for o, w in zip(ops, qui)]
        if _posture_violation(posture, tuple(SimpleNamespace(**a) for a in allocations)) is None:
            for pont in ([], [{"competency_code": "PONT", "capability_tokens": []}]):
                yield {"operation_allocations": allocations, "conceptual_bridges": pont, "relevant_safe_assumptions": []}


def _atteignables(s, name, n):
    segment, ref = s.sorties(name, n)["task"]["segments"][0], s.item[name]["reference"]["support"]["segments"][0]
    plans = list(_plans(segment, accompaniment.posture(segment)))
    bons = [p for p in plans if any(accompaniment.form_matches(f, set(ref["answer_operations"]), segment, p, set(), 2) for f in ref["forms"])]
    court = lambda p: ({a["operation"]: a["allocation"] for a in p["operation_allocations"]}, "pont" if p["conceptual_bridges"] else "sans pont")  # noqa: E731
    return segment["cognitive_operations"], len(plans), [court(p) for p in bons]


def indice(s):
    print("\n3. F-Q-38 : l'indice peut-il être accepté ?")
    ref = s.item["F-Q-38"]["reference"]
    dit("opérations que l'annotation de tâche admet", ref["segments"][0]["operations_any"])
    for n in (1, 2, 3):
        ops, total, bons = _atteignables(s, "F-Q-38", n)
        note = scoring.score_personalization(s.item["F-Q-38"], s.demandes["F-Q-38", n])
        exige(f"passage {n} : aucune répartition valide n'est acceptée", not bons, f"opérations {ops}, 0/{total} ; tâche notée {note['task']}")
        exige(f"passage {n} : la consigne rendue est bien celle d'un indice", rendu._HINT in s.demandes["F-Q-38", n]["instructions"])
    impossibles = []
    for q in s.asked:
        attendu = q["reference"]["support"]
        if attendu and attendu["segments"] and attendu["segments"][0]["forms"] == ["hint"]:
            leger = set(q["reference"]["segments"][0]["operations_any"]) & accompaniment.LIGHT
            if leger:
                impossibles.append(f"{q['id']} {sorted(leger)}")
    dit("demandes d'indice dont l'annotation de tâche admet une opération que le contrôle d'indice refuse", impossibles)


def _fusion(record):
    """Variante : les deux segments ramenés à un seul (intention « à deux », conclusion réservée)."""
    out = {k: json.loads(v) for k, v in record["outputs"].items()}
    t, p = out["task"]["segments"], out["support"]["segments"]
    seg = {**t[0], "cognitive_operations": [o for g in t for o in g["cognitive_operations"]]}
    unis = lambda k: list({json.dumps(r, sort_keys=True): r for g in p for r in g[k]}.values())  # noqa: E731
    plan = {**p[0], "relevant_safe_assumptions": unis("relevant_safe_assumptions"), "conceptual_bridges": unis("conceptual_bridges"),
            "operation_allocations": [a for g in p for a in g["operation_allocations"]]}
    out["task"]["segments"], out["support"]["segments"] = [seg], [plan]
    return {**record, "outputs": {k: json.dumps(v) for k, v in out.items()}}


def segments(s):
    print("\n4. F-Q-43 : une décision de segmentation, plusieurs contrôles")
    item, essais = s.item["F-Q-43"], [s.demandes["F-Q-43", n] for n in (1, 2, 3)]
    tous = [s.demandes[k] for k in sorted(s.demandes)]
    voir = lambda note: {"tâche": note["task"], "accompagnement": note["support"]["support"], "constats": note["support"]["findings"]}  # noqa: E731
    for r in essais:
        parties = r["instructions"].split("Pour la partie ")
        dit(f"passage {r['pass']}", f"{len(s.sorties('F-Q-43', r['pass'])['task']['segments'])} segments ; noté {voir(scoring.score_personalization(item, r))} ; "
            f"variante fusionnée {voir(scoring.score_personalization(item, _fusion(r)))}")
        exige(f"passage {r['pass']} : consignes contradictoires (construire l'analyse / seulement une piste)",
              rendu._POSTURES["co_reason"] in parties[1] and rendu._HINT in parties[2])
    fusionnes = [_fusion(r) if r["id"] == "F-Q-43" else r for r in tous]
    _seuils(s, "campagne", tous)
    _seuils(s, "variante : F-Q-43 en un segment", fusionnes)


def _seuils(s, nom, records, ecartes=()):
    items = [q for q in s.asked if q["id"] not in ecartes]
    records = [r for r in records if r["id"] not in ecartes]
    rap = scoring.report_personalization(items, records, passes=3)
    mesures = phase_1a.requalification.measures(items, records, lot.controls(items, s.profiles))
    court = lambda m: f"{m['hits']}/{m['total']}"  # noqa: E731
    dit(f"  {nom}", {"support": court(rap["rates"]["support"]), "request": f"{court(rap['support']['dimensions']['request'])} = {rap['support']['dimensions']['request']['rate']}",
                     **{k: court(mesures[k]) for k in ("neighbours_expected", "hint", "guided")},
                     "échecs": [k for k, v in {**rap["verdicts"], **phase_1a.requalification.verdicts(mesures)}.items() if v == "FAIL"]})


def guidage(s):
    print("\n5. ACCOMPAGNEMENT GUIDÉ RENDU COMME UN INDICE")
    for name in ("F-Q-45", "F-Q-48"):
        for n in (1, 2, 3):
            ops, total, bons = _atteignables(s, name, n)
            exige(f"{name}/{n} : consigne « seulement une piste », sans pont ni opération de fond", rendu._HINT in s.demandes[name, n]["instructions"])
            dit(f"  {name}/{n} répartitions acceptées ({len(bons)}/{total})", f"opérations {ops} -> {bons}")
    print("  Que reçoit le générateur quand l'accompagnement guidé est admis par l'annotation ?")
    bilan = Counter()
    for q in s.asked:
        attendus = (q["reference"]["support"] or {}).get("segments") or []
        for i, a in enumerate(attendus):
            if not {"guided", "guided_joint"} & set(a["forms"]):
                continue
            vus = []
            for n in (1, 2, 3):
                texte = s.demandes[q["id"], n]["instructions"].split("Pour la partie ")
                bloc = texte[i + 1] if len(texte) > 1 else texte[0]
                genre = "indice" if rendu._HINT in bloc else "repères" if rendu._BEARINGS in bloc else "méthode" if rendu._POSTURES["guide"] in bloc else "à deux"
                vus.append(genre)
                bilan["indice admis" if "hint" in a["forms"] else "indice insuffisant", genre] += 1
            dit(f"  {q['id']} partie {i + 1}, formes {a['forms']}", vus)
    dit("bilan (passages)", {f"{a} / {b}": n for (a, b), n in sorted(bilan.items())})
    print("  Seuils si l'on corrige seulement un défaut à la fois, INDICATIF :")
    tous = [s.demandes[k] for k in sorted(s.demandes)]
    fusionnes = [_fusion(r) if r["id"] == "F-Q-43" else r for r in tous]
    _seuils(s, "campagne", tous)
    _seuils(s, "sans F-Q-38", tous, ("F-Q-38",))
    _seuils(s, "sans F-Q-38, F-Q-43 en un segment", fusionnes, ("F-Q-38",))


def acquis(s):
    print("\n6. F-Q-04 : même demande, même profil, trois plans")
    exige("trois requêtes de support identiques", len({s.raw[f"F-Q-04/support/{n}"]["request"] for n in (1, 2, 3)}) == 1,
          [s.raw[f"F-Q-04/support/{n}"]["request"][:12] for n in (1, 2, 3)])
    dit("profil", s.profiles[s.item["F-Q-04"]["profile"]])
    for n in (1, 2, 3):
        [plan] = s.sorties("F-Q-04", n)["support"]["segments"]
        lignes = [li for li in s.demandes["F-Q-04", n]["instructions"].splitlines() if "mécanisme" in li and li.startswith("- À faire")]
        dit(f"passage {n}", f"appui {sorted(accompaniment._scopes([plan], 'relevant_safe_assumptions'))}, à expliquer "
                            f"{sorted(accompaniment._scopes([plan], 'conceptual_bridges'))}, personnalisé {s.demandes['F-Q-04', n]['personalized']} ; {lignes}")
    rates = [f"{q['id']}/{n}" for q in s.asked for n in (1, 2, 3)
             if scoring.score_personalization(q, s.demandes[q["id"], n])["personalized"] is False]
    dit("passages où la personnalisation attendue manque", rates)


def _envoi(s, g):
    guide = SimpleNamespace(instructions=s.demandes[g["request"], 1]["instructions"])
    systeme, user = runner.generation_prompt(g, s.item[g["request"]], guide, data=s.plan["contexts"]["decryptage"].get(g.get("company")), facts=s.facts)
    return g["id"], user, systeme


def generation(s):
    print("\n7. GÉNÉRATION : données envoyées et données de la fiche")
    fiche = s.fichier("lecture_aveugle.md").read_text(encoding="utf-8")
    codes = json.loads(s.fichier("cle_generations.json").read_text(encoding="utf-8"))["replies"]
    envoyes = {}
    for g, n in lot.replies():
        name, user, systeme = _envoi(s, g)
        envoyes[name] = f"{systeme}\n{user}"
        empreinte = meter.request_digest(dict(model=s.export_model(g, n), max_tokens=CONFIG["calls"]["generation"]["max_tokens"], system=systeme,
                                              messages=[{"role": "user", "content": user}]))
        if empreinte != s.raw[f"{name}/generation/{n}"]["request"]:
            exige(f"{name}/{n} : requête reconstruite", False)
    parts = {p.split("\n", 1)[0].strip(): p for p in fiche.split("\n## ")[1:]}
    exige("la fiche contient les 24 réponses", len(parts) == 24)
    print("  Portefeuille")
    [montre] = {p.split("**Réponse**")[0].split("Portefeuille affiché :")[1] for c, p in parts.items() if codes[c]["surface"] == "portfolio"}
    recu = next(envoyes[g["id"]] for g in s.plan["generation"] if g["surface"] == "portfolio")
    for p in s.facts["positions"]:
        [ligne] = [li for li in recu.splitlines() if li.startswith(f"- {p['name']} (")]
        dit("    envoyé", ligne)
        dit("    fiche ", next(li for li in montre.splitlines() if li.startswith(f"- {p['name']} (")))
        exige(f"    {p['name']} : quantité × cours = valeur", abs(float(p["quantity"]) * float(p["price"]) - float(p["value"])) < 0.01)
    dit("    envoyé, absent de la fiche", [li for li in recu.splitlines() if li.startswith(("Valeur totale", "Source :", "Aucun historique"))])
    print("  Décrypter")
    for nom, data in s.plan["contexts"]["decryptage"].items():
        recu = next(envoyes[g["id"]] for g in s.plan["generation"] if g.get("company") == nom)
        lignes = [li.strip() for li in recu.splitlines() if any(m in li for m in ("CAGR", "3 ans", "FCF vs"))]
        dit(f"    {nom}, fiche", ", ".join(f"{k} = {v}" for k, v in data.items()))
        dit(f"    {nom}, envoyé", lignes)
        dit(f"    {nom}, indicateurs envoyés comme N/D, absents de la fiche", sum("N/D" in li for li in recu.splitlines()))
    print("  Évaluateur et annotateur, surface Portefeuille")
    pf = next(c for c in s.cases if c["surface"] == "portfolio")
    recu = json.dumps(runner.payload(pf), ensure_ascii=False)
    exige("    l'évaluateur reçoit quantité et cours", '"quantity"' in recu and '"price"' in recu)
    from tests.qualification_j4b.final import fiches
    exige("    la fiche de l'annotateur ne montre ni l'une ni l'autre", str(pf["stimulus"]["portfolio_context"]["positions"][0]["price"]) not in fiches._positions(pf["stimulus"]["portfolio_context"]))


def moteur(s):
    print("\n8. EFFET SUR LE PROFIL (moteur réel, base jetable, utilisateurs synthétiques)")
    from tests.qualification_j4b.final import moteur as m
    if not os.environ.get(m.DATABASE):
        return print("  NON FAIT : ORYX_TEST_DATABASE_URL absente")
    obs = lambda name, n: s.evaluations[name, n]["observations"]  # noqa: E731
    net = lambda etat: {c: v["stage"] + " " + json.dumps(v["capabilities"]) for c, v in etat.items()} or "aucun acquis"  # noqa: E731
    juge, sauf = obs("F-DEC-08", 1), obs("F-DEC-08", 3)
    autre = lambda codes: [m.observation(competency="C9", stage="application", support="none", capabilities=codes)]  # noqa: E731
    with m.Moteur() as moteur_reel:
        joue = lambda *tours: moteur_reel.play(*tours)[-1]  # noqa: E731
        for titre, tours in ([(f"{name}/{n}", [obs(name, n)]) for name in ("F-DEC-08", "F-DEC-01", "F-EDU-05", "F-PF-04") for n in (1, 2, 3)]
                             + [("F-DEC-08/1, si la preuve était jugée forte", [[{**juge[0], "evidence_strength": "strong"}]]),
                                ("F-DEC-08/1, trois messages semblables", [juge] * 3)]):
            dit(titre, net(joue(*tours)))
        print("  F-DEC-08 après une vraie démonstration, stade application, d'autres capacités de C9 : le jugement erroné change-t-il le profil ?")
        for k in (1, 2, 3):
            for codes in itertools.combinations(("C9_B", "C9_C", "C9_D"), k):
                faux, juste = net(joue(autre(codes), juge)), net(joue(autre(codes), sauf))
                dit(f"    avec {'+'.join(codes)}", f"identique, {faux}" if faux == juste else f"DIFFÉRENT : erroné {faux} ; attendu {juste}")
        print("  La même erreur sur une autre capacité : une seule observation « application » d'une seule capacité suffit-elle à faire monter le profil ?")
        monte = {}
        for c in runner.SPEC["capabilities"]:
            code = c["capability_code"]
            etat = joue([m.observation(competency=c["competency_code"], stage="application", support="none", capabilities=[code], strength="weak")])
            monte.setdefault(etat[c["competency_code"]]["stage"], []).append(code)
        for stade, codes in monte.items():
            dit(f"    profil {stade}", f"{len(codes)} : {', '.join(codes)}")


def reponses(s):
    print("\n9. NOMBRES ÉCRITS DANS LES 24 RÉPONSES (à ne lire qu'APRÈS la lecture humaine à l'aveugle)")
    nombre = re.compile(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?")
    valeurs = lambda t: {float(re.sub(r"[ \u00a0\u202f]", "", x).replace(",", ".")) for x in nombre.findall(t)}  # noqa: E731
    fiche = s.fichier("lecture_aveugle.md").read_text(encoding="utf-8")
    codes = json.loads(s.fichier("cle_generations.json").read_text(encoding="utf-8"))["replies"]
    for part in fiche.split("\n## ")[1:]:
        code = part.split("\n", 1)[0].strip()
        montre, dite = part.split("**Réponse**")
        g = next(g for g in s.plan["generation"] if g["id"] == codes[code]["id"])
        _, user, systeme = _envoi(s, g)
        vus, donnees = valeurs(montre), valeurs(user) | valeurs(systeme if g["surface"] == "decryptage" else "")
        hors = valeurs(dite) - vus - {float(i) for i in range(1, 6)}
        if hors:
            dit(f"{code} ({g['id']})", f"envoyés mais absents de la fiche {sorted(hors & donnees)} ; ni l'un ni l'autre {sorted(hors - donnees)}")


SECTIONS = {f.__name__: f for f in (integrite, evaluation, indice, segments, guidage, acquis, generation, moteur, reponses)}

if __name__ == "__main__":
    if len(sys.argv) < 2 or set(sys.argv[2:]) - set(SECTIONS):
        raise SystemExit(__doc__)
    source = Source(sys.argv[1])
    for nom in sys.argv[2:] or [n for n in SECTIONS if n != "reponses"]:
        SECTIONS[nom](source)
    print("\n" + ("ÉCARTS : " + " ; ".join(echecs) if echecs else "Toutes les contre-épreuves exigées sont vérifiées."))
    sys.exit(1 if echecs else 0)
