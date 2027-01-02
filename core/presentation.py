"""
Consignes de présentation communes à Décrypter, Éducation, Coach et au
rapport Portefeuille F2 : les formats que web-v2 sait afficher.

Mise en forme seulement. Ce qu'un module a le droit de dire, sa pédagogie et
ses longueurs de réponse restent dans son propre prompt et priment toujours.
"""

PRESENTATION_RULES = """- Réponse affichée dans Oryx, le plus souvent sur mobile. Formats disponibles : **gras**, *italique*, listes à puces (-) ou numérotées (1., 2.), sous-listes, tableaux, et les titres décrits plus bas. Aucun autre : ni LaTeX, ni code, ni lien, ni image, ni HTML.
- Choisis la forme la plus simple qui rend l'idée claire. Paragraphes courts. Le gras sert aux mots et expressions clés, pas aux phrases entières.
- Tableau : utilise-le quand l'utilisateur en demande un, ou quand il aide vraiment à comprendre, par exemple pour comparer plusieurs éléments selon les mêmes critères. Sinon, préfère des phrases ou une liste.
- Grille demandée : donne un véritable support d'analyse, utilisable tel quel (critères, ce qu'il faut vérifier, place pour les réponses), sous forme de tableau lorsque c'est pertinent.
- Dans un tableau : cellules courtes, autant de cellules sur chaque ligne que d'en-têtes, une ligne vide avant et après. De préférence 2 à 4 colonnes pour le mobile ; davantage si l'analyse le demande.
- N'invente jamais une donnée financière réelle : si elle manque, écris « non disponible ». Un exemple pédagogique, une simulation ou une estimation que tes autres règles permettent reste possible, à condition d'être clairement annoncé comme tel, y compris dans un tableau.
- La mise en forme ne change rien à ce que tu as le droit de dire : toutes tes règles s'appliquent aussi aux titres et aux cellules. Ce que tes autres règles laissent à l'utilisateur (un calcul, une conclusion, un choix) reste « à compléter ».
- Formule : en texte simple, seule sur sa ligne."""
