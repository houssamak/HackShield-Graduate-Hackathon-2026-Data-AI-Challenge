# VeriClaim

VeriClaim traite des dossiers synthétiques de sinistre automobile. Pour chaque dossier, il lit le formulaire JSON et le devis de réparation au format texte, retrouve les clauses utiles, puis explique la décision et le routage.

## Installation et exécution

Prérequis **Python 3.11**. Depuis la racine du dépôt sous PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m vericlaim run CLM-SYN-001 --evidence-out results/evidence.json
```

Sous Linux ou macOS, utilise `.venv/bin/python` pour les deux dernières commandes. Le programme fonctionne localement avec les données du dépôt. La décision JSON s'affiche dans le terminal et `--evidence-out` écrit les preuves et leurs sources dans un fichier.

Pour traiter un formulaire JSON individuel, indique son chemin avec `--claims`. La commande accepte également `--policies` et `--contract` pour utiliser un autre registre de polices et un autre contrat structuré comme celui du kit.

### Interface de démonstration

```powershell
.\.venv\Scripts\python.exe -m vericlaim serve
```

Ouvre [VeriClaim en local](http://127.0.0.1:8000). Choisis un cas fourni ou importe un formulaire JSON individuel et son devis TXT dans l’onglet **Importer**. Clique sur **Analyser le dossier**, puis ouvre les preuves et les clauses dans le résultat. Le traitement utilise le moteur de la commande `run` et le registre de polices synthétiques fourni. Pour arrêter le serveur, appuie sur `Ctrl+C` dans le terminal.

## Approche

1. Pydantic valide le formulaire et la police. Le lecteur du devis extrait la référence, la date et le montant TTC.
2. Le programme retrouve les clauses à partir des sections du contrat avec TF-IDF. Il conserve le texte et l'identifiant de chaque clause retrouvée dans l'`EvidenceStore`, avec les données extraites et les contrôles du dossier.
3. Deux règles expliquent le score de risque. Un devis antérieur au sinistre ajoute 0,6. Un écart de montant supérieur à 250 EUR et à 20 % du montant déclaré ajoute 0,4. À partir de 0,6, un dossier collision soumis à ces contrôles part en revue fraude. Un écart de montant seul déclenche une revue humaine. Le score est un indicateur et la confiance affichée est une valeur de routage par règle.
4. L'arbitre lit seulement l'`EvidenceStore`. Il applique les conditions de couverture et calcule le montant admissible pour une décision couverte. Un contrôle vérifie les références de preuve et les clauses de la sortie. Une sortie invalide déclenche une erreur explicite et un routage humain.

Le schéma de référence appelle `pdf` le type de source du document. Le devis traité dans ce projet est le fichier texte fourni et son attribut `format` vaut `text/plain`.

## Tests et démonstration

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m vericlaim evaluate
.\.venv\Scripts\python.exe -m vericlaim run CLM-SYN-003
```

- Présenter `CLM-SYN-001`. Le devis vaut 1 850 EUR, la franchise vaut 300 EUR et la décision affiche 1 550 EUR de montant admissible.
- Présenter `CLM-SYN-003`. Le devis référencé est daté d'avant le sinistre déclaré et son montant diffère du formulaire. Montrer les deux signaux et le routage en revue fraude.
- Les quatre cas officiels sont comparés au fichier de référence après exécution. [Évaluation](results/evaluation.json) · [Exemple de décision](results/example-decision.json) · [Exemple de preuves](results/example-evidence-store.json)

## Données et limites

Les dossiers, polices et clauses viennent du [jeu synthétique officiel](data/synthetic-dataset/README.md). Le devis est repris du [dossier de démonstration](data/sample-claim/repair-estimate.txt). Le prototype couvre les règles automobiles de collision et de panne mécanique de ce corpus. L'extraction s'appuie sur le format du devis fourni et transmet un dossier à examiner si une pièce requise manque ou est illisible. Les quatre cas servent à vérifier le comportement attendu sur ce corpus. Les seuils de risque et les temps mesurés demanderaient une validation sur un corpus indépendant plus vaste.
