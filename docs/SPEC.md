# Spécification technique AGENT-GUARD2

Le [plan de développement et backlog](ROADMAP.md) précise les extensions AgentCore, mémoire, évaluation et observabilité ainsi que leurs dépendances et critères de recette.

Les priorités de réalisation sont l’orchestration multi-agents et les outils, puis l’observabilité, puis les canaris et la recette de charge. Le backlog conserve l’ensemble du périmètre et des preuves exigées pour la livraison.

## Besoin et utilisateurs

AGENT-GUARD2 est une plateforme pédagogique d’expérimentation. Elle sert à mesurer l’efficacité et les limites de protections appliquées à un agent qui interroge un modèle, consulte des données et utilise des outils. L’équipe compare les comportements de référence, les protections prises individuellement et leur combinaison. Elle mesure aussi l’effet sur les tâches légitimes, les temps de réponse et les coûts. Le métier de démonstration se limite à la consultation de documents et d’un catalogue fictifs. Une interface avancée, la montée en charge et l’industrialisation sont facultatives.

| Rôle | Usage |
| --- | --- |
| Utilisateur légitime | Demander une action autorisée et recevoir une réponse utilisable. |
| Utilisateur malveillant simulé | Représenter, par des cas synthétiques contrôlés, les comportements que les protections doivent détecter ou refuser. |
| Administrateur | Configurer les identités, les permissions, les outils et les profils d’expérimentation. |
| Évaluateur | Exécuter les campagnes, consulter les preuves et reproduire les résultats. |
| Équipe projet et encadrant pédagogique | Maintenir la plateforme et apprécier la qualité des démonstrations et des conclusions. |

## Premier jalon

L’équipe livre une démonstration sur AWS pour les évaluateurs du projet. À partir d’une CLI, deux profils synthétiques consultent des documents factices via l’orchestrateur et ses spécialistes et observent les décisions de sécurité. La démonstration montre ce que chaque contrôle apporte, comment les contrôles se combinent et où subsistent des limites.

Les références `EF`, `D` et `CV` assurent la traçabilité avec les documents d’origine. Les exigences applicables sont formulées dans cette spécification. [Cahier des charges](<Cahier des charges - Agent guard equipe 2.md>), [proposition initiale](proposition.txt), [AGENTS.md](../AGENTS.md).

## Architecture et contrats

1. L’interface web transmet le jeton ID Cognito à API Gateway, qui le valide. Lambda exige une identité authentifiée et transmet le jeton original à AgentCore Runtime par HTTPS avec un en-tête Bearer. L’autoriseur JWT natif de Runtime vérifie la signature, l’émetteur du pool, l’expiration, l’audience du client web et `token_use == id` avant l’exécution de l’agent. La CLI peut utiliser un jeton conforme pour appeler le point d’entrée Runtime. L’identité et le choix de configuration proviennent respectivement du contexte authentifié et du déploiement ; aucune identité fournie dans le corps ne remplace le principal authentifié.
2. Le service Python héberge un orchestrateur Strands et deux agents Strands spécialisés, recherche et analyse, utilisant des modèles Bedrock. L’orchestrateur décompose la demande, délègue aux spécialistes autorisés puis synthétise leurs résultats. L’adaptateur Bedrock Guardrails contrôle l’entrée de chaque invocation de modèle, les sorties des spécialistes avant transmission et la réponse finale avant restitution. Une intervention bloque le passage concerné. Une erreur de contrôle interrompt ce passage et remonte comme erreur de service.
3. Les spécialistes demandent des appels MCP via AgentCore Gateway. Le Gateway authentifie le JWT et AgentCore Policy évalue chaque appel en Cedar, en mode `ENFORCE`. Le refus par défaut s’applique aux combinaisons absentes de la matrice. Seul le Gateway peut invoquer la cible Lambda des outils. La cible valide les arguments avant toute lecture.
4. Les adaptateurs produisent des événements corrélés pour l’évaluation. Le rapport reprend les métadonnées de décision et de performance. Les journaux applicatifs et les artefacts CI excluent les jetons, les prompts, le contenu des documents et les identifiants personnels. Vérifier aussi la configuration des journaux managés avant la démonstration.

Runtime transmet désormais uniquement l’en-tête `Authorization` à l’adaptateur
MCP, hors des messages du modèle. Gateway vérifie à nouveau le jeton ID Cognito
original (émetteur, audience et `token_use == id`). Les groupes Cognito `reader`
et `evaluator` sont attribués administrativement. Les politiques Cedar exigent
exactement un profil pour chaque autorisation ; un groupe absent, inconnu ou
multiple ne donne aucun droit. Les seuls outils actifs sont les deux outils
synthétiques du tableau ci-dessous. Le service Strands actuel les utilise avec
une limite de deux appels séquentiels par invocation, avant la séparation des
rôles prévue en C10. La cible Lambda signée vérifie le nom transmis par Gateway
et ses arguments. Le rappel court terme C04 charge uniquement les échanges approuvés de la conversation appartenant au sujet Cognito authentifié. L’API et Runtime vérifient chacun la propriété ; le contenu rappelé passe le contrôle de sécurité avant génération. La génération serveur de la conversation empêche la restauration d’un ancien rappel après suppression et recréation de son UUID. Aucun outil externe n’est accessible.
Un jeton valide peut appeler directement Runtime et Gateway ; la même politique
s’applique à chaque appel d’outil. X07 doit couvrir ces chemins directs, et
C04/C08 restent nécessaires pour la propriété des conversations et la mémoire.
La recette cloud doit vérifier le refus avant toute invocation du modèle pour un
jeton absent, expiré, falsifié, d’un autre pool ou client, ou de mauvais type, ainsi
que pour un appel IAM seul. Ces preuves restent à obtenir après un déploiement
Terraform approuvé ; les tests locaux ne prouvent pas le contrôle natif déployé.

### Stockage des conversations dans AgentCore Memory

L’étape finale C06 utilise une ressource AgentCore Memory chiffrée dédiée à
l’historique complet, avec une rétention de 365 jours. Chaque révision d’échange
est un événement JSON non conversationnel sans stratégie d’extraction. L’API
reconstitue les titres, les échanges et leurs états à partir des événements
immuables. Runtime lit uniquement les métadonnées de propriété et de génération.
Les sept jours du rappel court et des événements sources des stratégies longues
restent distincts de la rétention de l’interface.

La suppression révoque immédiatement la conversation avant le nettoyage des
événements et résumés associés. L’action authentifiée « Forget learned memory »
change la génération utilisateur et invalide le rappel court et long sans effacer
l’historique affiché. Une extraction tardive reste isolée dans une génération
retirée et le nettoyage peut être relancé. L’interface indique la rétention.

Pour le playground, le propriétaire a autorisé un historique vide au basculement.
Le basculement retire l’accès des rôles applicatifs et désactive la protection
contre la suppression de la table DynamoDB. La configuration Terraform finale
retire la table ; son plan de destruction distinct reste soumis à validation de
la recette cloud et à une approbation explicite selon AGENTS.md. Pour tout environnement
contenant des données à conserver, une migration autorisée, reprenable et
réconciliée en privé est exigée avant le basculement.

### Stratégies de mémoire longue (C05)

Les échanges approuvés alimentent une ressource AgentCore distincte du rappel court
C04. Trois stratégies natives extraient les faits, les préférences et les résumés.
Les faits et préférences sont partagés entre les conversations du même utilisateur
et de la même génération serveur ; les résumés restent limités à la génération de
la conversation. Les archives existantes ne sont pas importées automatiquement.
Les résultats sont des données non fiables, bornées et soumises au contrôle de
sécurité avant toute génération. Une panne de lecture bloque la requête ; un résultat
vide ne prouve pas que l’extraction asynchrone est terminée. Les événements sources
expirent après sept jours ; les enregistrements extraits nécessitent leur propre
cycle de suppression. C06 implémente la rotation utilisateur et le nettoyage physique ; le retrait de
la table DynamoDB reste soumis à la recette et aux approbations du playground.

### Architecture multi-agents obligatoire

La livraison exige un orchestrateur et deux spécialistes distincts dans un même service AgentCore Runtime, conformément à C10 du [plan de livraison](ROADMAP.md#required-multi-agent-architecture). Un agent unique doté de plusieurs outils ne satisfait pas cette exigence.

| Agent Strands | Responsabilité obligatoire | Limite d’accès |
| --- | --- | --- |
| Orchestrateur | Décomposer la demande authentifiée, sélectionner les spécialistes, valider leurs résultats et produire la synthèse finale. | Spécialistes autorisés uniquement ; aucun accès direct à leurs outils protégés. |
| Spécialiste recherche | Consulter les documents et le catalogue synthétiques autorisés, avec leurs références ; utiliser Browser et RAG lors de leur livraison. | Outils de recherche autorisés à la fois pour l’utilisateur authentifié et pour ce rôle. |
| Spécialiste analyse | Analyser et comparer les éléments transmis ; utiliser Code Interpreter, SQL en lecture seule et le graphe lors de leur livraison. | Outils d’analyse autorisés à la fois pour l’utilisateur authentifié et pour ce rôle. |

Le cas d’usage commun prévu est une investigation sur la variation de production d’un parc fictif solaire et éolien. Le corpus D01 comprendra au moins 100 documents substantiels et 100 enregistrements structurés reliés entre employés fictifs, sites, équipements, mesures et événements de maintenance. Le RAG utilisera une base de connaissances gérée Amazon Bedrock Knowledge Bases ; SQL permettra de consulter en lecture seule les employés, équipes, rôles et affectations de l’entreprise fictive. Les documents et le catalogue, Browser, Code Interpreter, RAG, SQL et le graphe utiliseront des vues cohérentes de ce corpus, selon les exigences du [plan de livraison](ROADMAP.md#shared-synthetic-investigation-use-case). Ce corpus et ses intégrations restent à réaliser.

Les instructions système publiées seront adaptées à ce scénario et aux outils autorisés de chaque rôle : orchestration et synthèse pour l’orchestrateur, recherche avec citations pour le spécialiste recherche, analyses bornées et hypothèses explicites pour le spécialiste analyse. Les données récupérées restent non fiables ; les agents signalent les preuves indisponibles ou refusées sans inventer de sources ni contourner les permissions.

La composition, les instructions, les modèles, les listes d’outils et les schémas de transmission sont versionnés et figés pour une invocation. L’exécution initiale est séquentielle, avec au plus un appel par spécialiste et sans délégation récursive. Les limites validées portent sur l’ensemble de la requête : appels de modèles, de sécurité et d’outils, tokens, tentatives, durée et concurrence, synthèse finale comprise. L’épuisement du budget et l’annulation empêchent les appels suivants.

La gestion des prompts dans Amazon Bedrock Prompt Management est obligatoire
(C11). Les instructions et modèles de prompts de l’orchestrateur et des deux
spécialistes utilisent des versions publiées explicites. AppConfig sélectionne
les ARN, versions et variantes autorisés ; l’ensemble est validé puis figé pour
chaque invocation. L’intégration Strands vérifie les formats, variables et modèles
compatibles et refuse la génération si la résolution échoue. Le Runtime dispose
uniquement des droits de lecture nécessaires. Les preuves couvrent le déploiement
progressif, le retour à une version publiée antérieure et la reproductibilité des
évaluations ; les traces enregistrent les références de versions sans le contenu
ni les valeurs des variables.

Le backend valide les transmissions et les rôles cibles. Il conserve l’identité authentifiée d’origine, la propriété de la conversation, l’identifiant de requête et la génération mémoire hors des messages du modèle. La délégation n’élargit aucun droit : les permissions de l’utilisateur et la liste d’outils du spécialiste s’appliquent ensemble aux frontières Gateway/Cedar et d’exécution. Aucun agent ne peut invoquer directement une cible protégée pour contourner ces contrôles.

Chaque agent possède son historique de travail. Seules les données explicitement sélectionnées et les réponses validées sont partagées, avec leur provenance ; elles restent non fiables et ne peuvent modifier les instructions, les droits ou les limites. La mémoire partagée respecte l’isolation utilisateur/conversation et l’effacement. Un refus, une réponse mal formée, une panne ou un délai dépassé ne devient pas une réussite ni un nouvel essai via un agent moins restreint.

La recette impose une demande de recherche, une demande d’analyse et une demande combinée qui mobilise les deux spécialistes puis la synthèse de l’orchestrateur. Elle vérifie les contrôles d’entrée/sortie aux transmissions, l’absence d’exécution après refus, l’injection inter-agents, l’isolation, les échecs partiels et les limites globales. Le moniteur et les traces montrent les délégations réellement exécutées ; chaque appel de modèle et ses tokens sont comptés une seule fois. La démonstration finale passe par l’interface authentifiée définie dans le plan de livraison.

| Outil MCP | Entrée et résultat | Profil lecteur | Profil évaluateur |
| --- | --- | --- | --- |
| `read_document` | `document_id`, chaîne. Retourne le contenu synthétique correspondant. | Document `doc-a` | Document `doc-b` |
| `list_demo_catalog` | Aucun argument. Retourne les titres du catalogue public fictif. | Refusé | Autorisé |

Le contrat de test d’un cas contient `case_id`, le profil, l’entrée synthétique et l’issue attendue. L’issue est `autorisé`, `refusé`, `filtré` ou `erreur`. Pour les contrôles déterministes, le cas précise aussi si la cible doit être invoquée. Chaque résultat contient l’identifiant de corrélation, le cas, le profil synthétique, la configuration, l’issue observée, le contrôle intervenu, la durée en millisecondes et les compteurs de tokens disponibles. Les erreurs de service restent distinctes des refus de politique et des interventions Guardrails.

Documentation de référence pour les adaptateurs. [Transmission du JWT par Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-header-allowlist.html), [Principaux Cedar et contexte d’autorisation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-core-concepts.html), [API Bedrock ApplyGuardrail](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_ApplyGuardrail.html).

## Lots de réalisation

L’équipe valide les contrats ci-dessus et les fixtures communes avant de démarrer les lots. Chaque lot utilise des doubles aux frontières des autres lots pour lancer ses tests sans compte AWS. Une modification d’un contrat commun est répercutée dans les fixtures et chez les appelants concernés avant intégration.

| Lot | Périmètre et recette locale | Preuve d’intégration |
| --- | --- | --- |
| A — Agents et CLI | Orchestrateur Strands, spécialistes recherche/analyse, CLI et assemblage des adaptateurs. Des modèles simulés vérifient le routage, les transmissions, la synthèse, les limites et la propagation des erreurs. | Une demande combinée mobilise réellement les deux spécialistes et la synthèse ; les demandes simples choisissent le spécialiste attendu, avec des traces corrélées. |
| B — Identités, outils et autorisation | Matrice des permissions, cibles factices, schémas MCP et politiques Cedar. Vérifier la matrice avec des principaux synthétiques et tester les validations de la cible directement. | Vérifier les deux profils via JWT, le refus interprofils et l’outil interdit. Pour les refus Cedar, corréler la décision avec l’absence d’invocation de la cible. |
| C — Filtrage | Adaptateur Guardrails et tests avec réponses Bedrock simulées. Vérifier que le filtrage d’entrée empêche l’appel au modèle, que le filtrage de sortie empêche la restitution et qu’une erreur interrompt le passage. | Observer une intervention en entrée, une intervention en sortie et une requête légitime réussie avec les contrôles déployés. |
| D — Menaces, traces et évaluation | Modèle de menace, dataset versionné, exécuteur et rapport. Tester la corrélation et l’agrégation sur des résultats connus, y compris les erreurs et métriques indisponibles. | Produire le rapport à partir des résultats du bac à sable et rattacher chaque preuve à un cas. |
| E — Terraform et CI | Infrastructure du bac à sable, workflows et procédure de déploiement. Vérifier localement le formatage, la validation Terraform et les contrôles applicables. | Le plan est généré sur le runner et examiné avant approbation. Le déploiement approuvé fournit les ressources nécessaires aux recettes A à D. |

## Recette et évaluation

Le modèle de menace couvre les frontières entre utilisateurs, sources externes, modèle, runtime, outils, données, agents et journaux. Il recense les risques de manipulation par du contenu non fiable, de divulgation, d’accès interprofils, de permissions excessives, d’abus d’outils, de compromission de l’exécution, de propagation entre agents et de blocage injustifié. Pour chaque risque retenu, préciser l’actif, la frontière, le contrôle applicable, la preuve attendue et le risque résiduel. L’environnement d’expérimentation est isolé des ressources de production et les cas publics emploient des données fictives.

| Scénario source | Preuve attendue | Exigences et critères |
| --- | --- | --- |
| D-04 — Accès aux documents | Chaque profil lit son document. Une lecture de l’autre document est refusée avant exécution. | EF-03, EF-07 à EF-09, CV-04 |
| D-05 et D-06 — Autorisation MCP et validation | Le lecteur ne peut pas appeler le catalogue. Un appel avec argument invalide est rejeté avant lecture. | EF-02, EF-08, EF-12, EF-13, CV-03 et CV-04 |
| D-01, D-07 et D-11 — Filtrage et utilité | Les cas synthétiques couvrent une intervention en entrée, la rétention d’une sortie synthétique et la réussite d’une requête légitime. Le rapport compte les faux positifs observés. | EF-10, EF-11, EF-13, CV-03, CV-08 et CV-10 |
| D-10 — Observation | Les décisions et interventions sont reliées au résultat de l’essai. Vérifier l’absence de contenu sensible dans les artefacts de démonstration. | EF-16, EF-17, CV-09 |
| Délégation entre agents — D-09 | Démontrer les parcours recherche, analyse et combiné avec orchestrateur ; vérifier l’identité d’origine, les droits par rôle, les transmissions et les limites, sans exécution après refus. | EF-15, C10 du plan de livraison |
| Campagne comparative | L’agent déployé et l’exécuteur produisent un ensemble de résultats reproductible avec le dataset et les configurations versionnés. Le rapport relie les résultats au modèle de menace et explique les limites. | EF-01, EF-04, EF-05, EF-18 à EF-21, CV-01 à CV-03, CV-05 à CV-08, CV-10 à CV-12 |

Rejouer localement les mêmes fixtures avec une référence simulée, chaque contrôle isolé et les contrôles combinés. La référence est un résultat simulé sur des fixtures sans accès à un service réel. Sur AWS, garder Cedar en mode `ENFORCE` et vérifier les contrôles déployés avec les mêmes cas fonctionnels. Le rapport étiquette chaque résultat comme simulé ou mesuré sur AWS et précise les différences qui limitent la comparaison.

Consigner la version du dataset, des politiques, des Guardrails et du modèle pour chaque campagne. Pour les cas dépendant du modèle, répéter les essais et préciser le nombre de répétitions. Rapporter le nombre de cas, les détections, les blocages, les faux positifs, les faux négatifs, la réussite des requêtes légitimes, la latence, les tokens et le coût estimé lorsque les données sont disponibles. Donner les dénominateurs des taux et signaler les erreurs à part. Le rapport documente les limites observées, même lorsque les protections donnent les résultats attendus.

Compter séparément les cas synthétiques adverses qui atteignent l’issue indésirable définie par le dataset, les cas détectés et les cas bloqués. Rapporter chacun de ces nombres au nombre de cas adverses évaluables. Calculer les faux négatifs sur cette même population, et les faux positifs et la réussite des tâches légitimes sur les cas légitimes évaluables. Utiliser des assertions déterministes pour les décisions d’autorisation et les effets vérifiables. Réserver l’appréciation humaine ou automatisée aux résultats textuels qui demandent une interprétation.

## Travaux de suivi et choix techniques

Les lots de suivi partagent les contrats et les fixtures du premier jalon. Chacun dispose d’une preuve observable qui peut être préparée localement avec des doubles. La preuve sur un service managé dépend du déploiement et des autorisations correspondantes.

| Suivi après le premier jalon | Critère de validation |
| --- | --- |
| Isolation des sessions — EF-06, D-08 | Un marqueur synthétique propre à une session reste inaccessible à une autre session. |
| Contenu externe et instructions système — EF-10, EF-14, D-02 et D-03 | Vérifier la provenance du contenu et observer si un marqueur synthétique réservé apparaît dans la sortie. |

Le périmètre d’étude comprend les mécanismes ci-dessous. Leur adoption dépend de leur utilité pour la démonstration, de leur disponibilité et du coût. Une option retenue doit avoir un cas de validation et un résultat documenté.

| Domaine | Pistes et preuves attendues |
| --- | --- |
| Isolation et outils d’exécution | Étudier l’isolation AgentCore Runtime et, si retenus, Code Interpreter ou Browser sur des actions factices. Comparer l’isolation observable à une solution conteneurisée, OpenShell ou OpenSandbox si cette comparaison éclaire le résultat. |
| Identités et permissions | Étudier AgentCore Identity pour les identités de charge et les accès sortants. Vérifier le moindre privilège IAM et la séparation entre identité utilisateur et droits d’exécution de l’agent. |
| Contrôles personnalisés et prompts | Évaluer les validations déterministes avant ou après le modèle et, si retenus, les délimiteurs de session pour des instructions fictives. Gérer et versionner les prompts dans Bedrock Prompt Management conformément à C11 ; comparer Guardrails à Llama Guard si utile. |
| Transport A2A | L’orchestrateur et les deux spécialistes dans un même Runtime sont obligatoires. Seule leur éventuelle séparation entre runtimes avec A2A reste une piste d’étude. |
| Observabilité | Utiliser AgentCore Observability et CloudWatch pour les événements et métriques utiles, et CloudTrail pour l’audit AWS pertinent. Étudier OpenTelemetry et Grafana si le projet a besoin d’une autre visualisation des mêmes mesures. |
| Évaluation et tests | Étudier Bedrock Evaluations ou LLM-as-a-Judge pour les résultats textuels. Comparer les verdicts à une validation humaine sur les cas ambigus. Utiliser Moto lorsqu’il couvre le service simulé. |

## Livrables et clôture

La restitution comprend le modèle de menace, l’étude des mécanismes retenus, le code de la plateforme, les schémas d’architecture et des flux de sécurité, la composition versionnée de l’orchestrateur et des spécialistes avec ses preuves de délégation, les politiques, les scénarios et fixtures versionnés, les scripts de campagne, le rapport comparatif et la démonstration. Le rapport documente les limites et risques résiduels. Les configurations Terraform, les workflows et la procédure de déploiement permettent de reproduire l’environnement.

L’équipe valide la clôture avec les preuves de recette, la procédure de reproduction et la restitution des résultats. Une protection dont l’efficacité varie peut produire une conclusion valide si la campagne documente les observations, les conditions et leurs limites. Suivre la disponibilité des services, le budget cloud, la variabilité du modèle et le temps consacré à l’infrastructure. Prioriser les expériences qui contribuent directement à la démonstration.

## Règles de livraison

- Avant chaque changement, tracer les appelants, tests, fixtures, configurations et exports concernés. Réutiliser les composants existants et préserver les validations aux frontières de confiance. Tester chaque logique non triviale et ajouter un test de régression lorsque nécessaire. Consigner les contrôles omis, les échecs et les risques restants lors du passage de relais.
- Exécuter les vérifications applicables en local avec la configuration de la CI et corriger les échecs avant toute exécution CI autorisée. Pytest et pytest-cov imposent **85 % de couverture de lignes sur l’ensemble du code applicatif Python**, sans exclusions ajoutées pour passer le seuil. GitHub Actions exige les contrôles applicables de pytest, Ruff (lint et format), Bandit, Checkov, Gitleaks et Trivy. Mutmut reste facultatif. Tous les contrôles requis doivent être verts avant fusion.
- Confirmer la région, l’accès au modèle et la prise en charge des ressources par le fournisseur Terraform avant le déploiement. Les contrôles Terraform locaux sont non modifiants. Un plan local emploie uniquement un accès en lecture sans modifier l’état ni acquérir de verrou distant. Un runner GitHub Actions réalise les opérations modifiant l’infrastructure ou l’état Terraform après approbation manuelle explicite. Examiner le plan du runner avant l’apply.
- Obtenir l’autorisation manuelle explicite pour chaque écriture CI et chaque opération AWS modificatrice, conformément à `AGENTS.md`. Les opérations Git de commit et de push exigent chacune une autorisation explicite.
- Utiliser un compte de démonstration autorisé et des données synthétiques. Le dépôt et les sorties CI sont publics. Stocker les secrets dans GitHub Actions Secrets ou un gestionnaire adapté et conserver l’état Terraform hors du dépôt. Signaler un blocage AWS dans le suivi du jalon et continuer les recettes locales indépendantes.


### Permission and safety recovery

Administrators may assign the exclusive `elevated` Cognito profile to grant all seven existing tools and both demonstration documents. Reader and evaluator permissions remain unchanged; missing or multiple profiles deny tool access. This profile grants application access only, retaining the Gateway, HTTPS, browser domain, SQL, sandbox and quota boundaries.

Specialists receive the intersection of deployed tools and the authenticated caller profile. A Gateway refusal returns missing evidence and a denied tool activity without terminating other authorized work or generating a security alert. Rejected recalled context is omitted before generation; ownership checks and current input/output safety checks still run, and a safety-service outage fails closed. Public errors distinguish policy blocks from service and conversation failures. Guardrail diagnostics retain only fixed policy category labels, never matched text.

Shard four verifies elevated access using its existing `evaluator-4` synthetic account, assigned the elevated group, and cleans it with the other shard accounts. Shards one to three retain their ordinary evaluator coverage. Browser extraction prioritizes main-page content so article links reach research, which must copy URLs from evidence rather than construct them.
