"""Moteur longitudinal RÉEL (T3 -> T5 -> T6) sur une base PostgreSQL jetable : seule la phase 1B s'en sert.

Rien n'est réécrit ici : les observations entrent par core.observation_service, core.pedagogical_orchestrator recalcule l'état et
core.adaptation_state le relit. Chaque essai a son propre utilisateur ; aucun ne voit les observations d'un autre.

La base est détruite et recréée : tests/pg_guard.py refuse toute base distante, ou sans le commentaire des bases jetables.
"""
import os

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from core import pedagogical_orchestrator
from core.adaptation_state import load_adaptation_state
from core.db import normalize_database_url
from core.pedagogy.taxonomy_bootstrap import activate_taxonomy_v1, bootstrap_taxonomy_v1

DATABASE = "ORYX_TEST_DATABASE_URL"
LADDER = ("non_etabli", "discovery", "comprehension", "application", "mastery")
_WORK = {"operations_left_to_user": ["Raisonnement propre."], "materially_used_support_refs": [], "summary": "Lecture scellée."}


class EngineUnavailable(Exception):
    """Pas de base jetable utilisable : aucun effet sur le profil ne peut être établi."""


class Moteur:
    def __init__(self, url: str | None = None):
        from tests.pg_guard import UnsafeTestDatabase, validate_test_database_url
        from tests.test_migration_0005_cognitive_support_traces import _upgrade_head_with_users
        url = normalize_database_url(url or os.environ.get(DATABASE, ""))
        try:
            validate_test_database_url(url)
            self._engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
            _upgrade_head_with_users(url, self._engine)
        except (UnsafeTestDatabase, sa.exc.SQLAlchemyError) as exc:
            raise EngineUnavailable(f"base jetable refusée ou absente ({type(exc).__name__})") from None  # jamais l'URL
        self._sessions, self._users = sessionmaker(bind=self._engine, autocommit=False, autoflush=False), 0
        with self._sessions() as session:
            self._release = bootstrap_taxonomy_v1(session).release_id
            activate_taxonomy_v1(session)
            session.commit()
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(
                "SELECT d.capability_code, m.id, d.id FROM capability_taxonomy_memberships m JOIN core_capability_definitions d "
                "ON d.id = m.capability_definition_id WHERE m.taxonomy_release_id = :r"), {"r": self._release}).all()
        self._member, self._code = {c: m for c, m, _ in rows}, {d: c for c, _, d in rows}

    def close(self) -> None:
        self._engine.dispose()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def play(self, *turns: list) -> list:
        """États successifs du profil d'un nouvel utilisateur, après chaque message (liste d'observations finales du banc)."""
        self._users += 1
        user = f"parcours-{self._users}"
        with self._engine.begin() as conn:
            conn.execute(sa.text("INSERT INTO users (id, level) VALUES (:u, 'debutant')"), {"u": user})
        states = []
        for observations in turns:
            if observations:
                self._record(user, observations)
            blocked = [r for r in pedagogical_orchestrator.refresh_user_competencies(self._sessions, user_id=user) if r.outcome == "blocked"]
            if blocked:
                raise EngineUnavailable(f"moteur bloqué sur {', '.join(r.competency_code for r in blocked)}")
            states.append(self._state(user))
        return states

    def _record(self, user: str, observations: list) -> None:
        from tests.test_longitudinal_service import _t3
        specs = []
        for o in observations:
            spec = {k: o[k] for k in ("competency_code", "observation_role", "task_kind", "primary_user_action", "contributive_user_actions",
                                      "elicitation_mode", "support_level", "residual_cognitive_work", "polarity", "evidence_strength",
                                      "local_stage", "contradiction_scope", "error_type", "observation_text", "capability_localization")}
            specs.append({**spec, "source_contribution_refs": [{"contribution_token": t} for t in o["source_contribution_tokens"]],
                          "caps": [self._member[c.split("@")[0]] for c in o["capabilities"]]})
        _t3(self._sessions, self._release, *specs, user_id=user)

    def _state(self, user: str) -> dict:
        """{compétence: {stage, capabilities: {capacité: plus haut stade affirmé}}}."""
        with self._sessions() as session:
            found = {}
            for c in load_adaptation_state(session, user_id=user).competencies:
                held = {}
                for claim in c.claims:
                    for definition in claim.represented_capability_definition_ids:
                        code = self._code[definition]
                        held[code] = max(held.get(code, "non_etabli"), claim.stage, key=LADDER.index)
                found[c.competency_code] = {"stage": c.current_stage, "capabilities": dict(sorted(held.items()))}
        return found


def observation(*, competency: str, stage: str | None, support: str, capabilities, polarity: str = "supportive", scope: str | None = None,
                role: str = "primary", strength: str = "strong") -> dict:
    """Observation finale équivalente à une lecture scellée ou à un acquis connu."""
    return {"competency_code": competency, "observation_role": role, "task_kind": "analysis",
            "primary_user_action": {"action": "explain", "contribution_token": "contribution_1"}, "contributive_user_actions": [],
            "elicitation_mode": "prompted", "support_level": support,
            "residual_cognitive_work": _WORK,
            "polarity": polarity, "evidence_strength": strength, "local_stage": stage, "contradiction_scope": scope,
            "error_type": None if polarity == "supportive" else "conceptual", "source_contribution_tokens": ["contribution_1"],
            "observation_text": "Lecture scellée.", "capability_localization": "localized" if capabilities else "competency_only",
            "capabilities": [f"{c}@r1" for c in capabilities]}


def acquired(profile: dict) -> list:
    """Messages qui donnent au moteur les acquis d'un profil synthétique : une démonstration forte par compétence et par stade."""
    groups = {}
    for code, stage in sorted(profile.items()):
        groups.setdefault((stage, code.split("_")[0]), []).append(code)
    return [[observation(competency=c, stage=s, support="none", capabilities=codes)] for (s, c), codes in sorted(groups.items())]
