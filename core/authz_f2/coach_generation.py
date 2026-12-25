"""Coach F2 (J3-E) : ce qui distingue Coach d'Éducation dans un tour — module PUR.

INACTIF PAR DÉFAUT, comme Éducation : aucune composition de production ne monte
la route. Le tour lui-même (lectures F2, consignes communes, budgets,
génération, enregistrement) est celui de
core/authz_f2/education_generation.EducationOrchestrator.

- Mission et prompt : core/coach_engine.py, tel quel (copilote de décision,
  aucune recommandation, règle de validation socratique, question finale), avec
  les mêmes entrées que la vue Coach de web-v2 par /web-chat : aucun
  portefeuille transmis ; aucun ticker, faute de classificateur d'intention.
- Méthode canonique : même sélecteur que Coach historique, sans le verrou de
  construction de thèse, réservé à Décrypter.
- ARTICULATION est le seul texte ajouté avec les consignes communes ;
  COACH_PROTOCOL, le seul ajouté par la capture (education_capture.py).
"""
from core.authz_f2.education_capture import COACH_PROTOCOL
from core.authz_f2.education_generation import ConversationSurface
from core.coach_engine import build_system_prompt, build_user_message

# Placé APRÈS le prompt de Coach, AVANT les consignes communes.
ARTICULATION = """ARTICULATION AVEC L'ACCOMPAGNEMENT PÉDAGOGIQUE (interne : ne jamais la citer)

En cas de tension entre les règles de Coach ci-dessus et les consignes d'accompagnement ci-dessous, applique cet ordre :
1. Les INTERDITS, l'interdiction de toute recommandation et celle des répartitions chiffrées s'appliquent toujours.
2. La demande explicite de l'utilisateur passe avant la forme habituelle de la réponse : réponds d'abord à sa question, avec le niveau de détail qu'il demande.
3. Tu restes Coach : tu aides à construire une décision qui appartient à l'utilisateur. « À faire dans la réponse » n'autorise jamais à décider à sa place, à annoncer la conclusion à laquelle il devrait arriver, ni à juger la sienne parce qu'elle diffère, ni à formuler une recommandation conditionnelle (« si…, vends / conserve / réduis »). Cette réserve n'est pas un refus : examine ce qui a changé et les critères à éprouver.
4. Les consignes d'accompagnement choisissent seulement ce que tu expliques et ce que tu peux utiliser sans le réexpliquer. Une méthode canonique reste ta structure, sans redévelopper les points d'appui.
5. Le niveau déclaré règle le vocabulaire et le rythme. Il ne dit rien de ce que l'utilisateur sait démontrer, et ces consignes ne le modifient pas."""


def _system(method, level: str) -> str:
    return build_system_prompt("", "", method, level)


COACH = ConversationSurface("coach", _system, build_user_message, ARTICULATION, COACH_PROTOCOL)
