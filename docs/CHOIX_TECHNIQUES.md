# AGENT-GUARD2 — Recentrage du projet et justification des choix techniques

## 1. Orientation du projet

AGENT-GUARD2 est une plateforme pédagogique d'expérimentation de la sécurité des systèmes agentiques. À la suite des échanges avec Badr, le déposant du projet, et des discussions au sein de l'équipe, nous recentrons le projet autour de cette question :

> Comment vérifier qu'un agent IA n'exécute que des actions explicitement autorisées, indépendamment du comportement du LLM ?

Notre objectif est de concevoir et de tester une chaîne qui contrôle chaque action, depuis la proposition d'un appel d'outil jusqu'à son autorisation, son refus ou son exécution. Nous ne considérons pas les décisions du LLM comme fiables : il peut proposer une opération, mais ne doit pas pouvoir s'accorder lui-même des permissions.

Nous utilisons Amazon Bedrock AgentCore comme socle d'exécution et de sécurité. Cela nous permet de limiter le travail sur l'infrastructure et de consacrer le principal de notre temps aux politiques de sécurité, aux tentatives de contournement et aux tests des protections.

Dans une première phase, le périmètre se limite à un agent unique, à des données synthétiques et à des outils prédéfinis. Nous étudions principalement les manipulations du LLM, les accès inter-utilisateurs, les abus de privilèges, les paramètres non autorisés et les tentatives de contournement de la chaîne de contrôle. Nous ne cherchons pas à couvrir de façon exhaustive la compromission complète du système hôte ou de l'environnement d'administration.

## 2. Points d'alignement avec Badr, déposant du projet

| Sujet | Orientation commune |
| --- | --- |
| Autorisation | Décisions déterministes, externes au LLM ; moindre privilège et refus par défaut. |
| Frontières de sécurité | Distinguer isolation, authentification, décision (PDP), application (PEP) et exécution. |
| Périmètre | Limiter les outils et les données ; éviter une application métier complexe. |
| Contrôles de contenu | Distinguer validation, détection des injections et autorisation des actions. |
| Observabilité | Tracer les décisions, les motifs de refus et les effets réels sur les ressources. |
| Évaluation | 20 scénarios autorisés et 20 interdits, assertions déterministes et preuves d'audit. |
| Qualité et reproductibilité | Tests locaux, automatisation et configurations versionnées. |
| Architecture agentique | Un agent unique dans la première phase ; multi-agents hors du périmètre initial. |

Ces principes figurent déjà, au moins en partie, dans la spécification technique. Nous souhaitons maintenant en faire la priorité et préciser les garanties attendues.

## 3. Points discutés et choix techniques

### 3.1. Isolation : AgentCore Runtime ou solutions open source

**Choix retenu : conserver AgentCore Runtime avec une isolation par microVM.**

Les solutions de sandbox comme OpenShell ou OpenSandbox sont particulièrement utiles pour les agents généralistes qui disposent de nombreuses autorisations sur la machine. C'est le cas de certaines configurations d'OpenClaw ou de Hermes : ces agents peuvent exécuter des commandes ou du code, manipuler des fichiers (renommer, supprimer, créer...) et accéder au réseau. Le confinement limite alors les effets des actions qu'ils peuvent proposer et exécuter.

Notre agent ne fonctionne pas selon ce modèle. Il dispose d'un ensemble restreint d'outils définis en dur dans l'application. Aucun terminal, mécanisme d'exécution arbitraire de code ou accès généraliste à la machine n'est exposé au LLM. Les outils accédant aux ressources protégées sont exécutés en dehors du runtime et doivent obligatoirement passer par une passerelle externe, avec authentification, autorisation Cedar et permissions IAM.

AgentCore Runtime et les solutions de sandbox ont toutefois une limite commune : aucun des deux ne vérifie automatiquement ce que font les appels d'outils locaux, notamment les appels de fonctions Python au sein d'un même processus. Les contrôles système et réseau d'une sandbox peuvent limiter les effets de ces appels, mais ne déterminent pas si une action métier est autorisée pour un utilisateur donné. OpenShell propose également un filtrage des appels MCP distants, mais ce contrôle opère principalement au niveau du protocole de transport (filtrage de serveurs ou signatures d'outils exposés) sans visibilité sur le contexte métier de l'utilisateur. Il ne peut alors pas remplacer l'autorisation fine déjà prévue au niveau de notre passerelle, où Cedar évalue de façon dynamique les droits selon l'identité de l'utilisateur, la ressource cible demandée ainsi que le contexte de la requête, avec un cloisonnement IAM complémentaire.

Pour les capacités accessibles à notre agent, l'isolation de la microVM, complétée par les restrictions IAM et réseau, répond au besoin de confinement identifié. Les garanties techniques ne sont pas pour autant identiques : une sandbox peut ajouter un filtrage fin au niveau système (syscalls, accès au système de fichiers local), utile pour contenir des actions malveillantes lors de l'exécution de code peu fiable. Dans notre architecture, l'agent n'expose ni exécution arbitraire de code ni terminal au LLM. Les outils accédant aux ressources protégées sont exécutés en dehors du runtime et soumis aux contrôles d'autorisation. Cette restriction découle de la conception de notre agent : Runtime pourrait permettre des accès aux fichiers et des écritures locales si nous les exposions, ce qui n'est pas le cas.

Une solution open source demanderait de déployer, durcir (hardening) et administrer un environnement compatible, avec les accès système nécessaires au confinement. Il faudrait ensuite gérer son installation, ses politiques de sécurité et ses mises à jour. Cette complexité supplémentaire ne nous semble pas justifiée sans gain de sécurité concret identifié pour notre agent.

Nous conservons donc AgentCore Runtime afin de concentrer nos efforts sur le contrôle des actions, plutôt que sur la gestion d'un environnement d'isolation supplémentaire.

**Garantie à démontrer :** aucun accès direct aux ressources protégées depuis le runtime, passage obligatoire par la passerelle pour les opérations sensibles et isolation des sessions. Ces propriétés doivent être vérifiées par les tests et la configuration effective des permissions IAM et des restrictions réseau.

### 3.2. Infrastructure as Code et CI/CD

**Choix retenu : conserver Terraform et GitHub Actions.**

Nous utilisons Terraform avant tout pour faciliter le travail en équipe : chaque membre peut comprendre, vérifier et reproduire l'infrastructure. La montée en charge et l'industrialisation ne sont pas les objectifs principaux du projet.

Décrire l'infrastructure en code donne à l'équipe une référence commune : on peut voir les ressources déployées, leur configuration, leurs liens et leurs permissions. Les changements sont suivis et peuvent être relus avant le déploiement. C'est particulièrement utile ici, car les configurations IAM et réseau participent directement à la sécurité du projet.

La CI/CD est déjà en place et fonctionne selon l'équipe ; sa configuration est documentée dans `docs/CI.md`. Terraform reste adapté à la taille de l'infrastructure envisagée. Nous n'avons donc pas besoin de consacrer une nouvelle phase du projet à l'installation de ces outils.

L'équipe a choisi Terraform pour éviter des configurations manuelles divergentes et faciliter la gestion commune de la sécurité. Thomas est le référent CI/CD et Terraform : il a présenté Terraform aux autres membres et les accompagnera si nécessaire. Le développement applicatif et les tests locaux restent indépendants du déploiement AWS.

La CI exécute les contrôles suivants sur les pull requests, selon les fichiers modifiés :

- **Frontend** : ESLint, tests Vitest, vérification des types TypeScript et compilation de l'application.
- **Backend** : tests Pytest avec au moins 85 % de couverture pour chaque service Python, Ruff pour le code et son formatage, Bandit pour la sécurité, ainsi que les tests et vérifications prévus pour les services JavaScript. Les scripts partagés sont aussi vérifiés avec Pytest, Ruff et Bandit.
- **Infrastructure** : vérification du format, validation et tests Terraform, préparation des fichiers de déploiement et analyse de sécurité avec Checkov.
- **Secrets et dépendances** : Gitleaks recherche les secrets dans les commits de chaque pull request. Trivy recherche les vulnérabilités dans les dépendances et, lorsqu'elles existent, les images des composants concernés.
- **CI** : Actionlint vérifie les workflows GitHub Actions et des tests contrôlent les scripts de la CI lorsque ces fichiers changent.

Pour les changements backend, Mutmut lance aussi des tests de mutation : il modifie temporairement le code pour voir si les tests détectent ces changements. Son rapport est séparé du contrôle principal de la CI. Les changements qui ne touchent que la documentation ne lancent pas les suites des composants ; Gitleaks reste exécuté.

Ces contrôles aident à relire les changements et à repérer les problèmes introduits par une modification, mais ne remplacent pas les tests de sécurité qui vérifient le comportement du système. Git permet de suivre les changements déclarés ; si nécessaire, les journaux d'audit AWS et la détection des écarts entre l'infrastructure prévue et celle réellement déployée complètent ce suivi.

### 3.3. Autorisation : Cedar, Verified Permissions et AgentCore Policy

**Choix retenu : politiques Cedar avec AgentCore Gateway et AgentCore Policy pour les appels MCP.**

Le point de décision de politique (PDP) examine une demande et décide si elle est autorisée. Le point d'application de politique (PEP) fait respecter cette décision avant l'exécution. Notre travail consiste à définir les identités, les actions, les ressources et les conditions, mais aussi à gérer les conflits entre règles et à vérifier que les informations utilisées sont fiables.

| Alternative | Intérêt et limites |
| --- | --- |
| Moteur Python personnalisé | Intérêt pédagogique pour comprendre les règles élémentaires ; demande de développer et de vérifier la prise de décision et son application. |
| Cedar open source | Moteur éprouvé dont le code peut être examiné ; demande de l'intégrer à l'application et de gérer le moteur et les politiques. |
| Amazon Verified Permissions | Service géré utilisant Cedar pour décider des accès dans une application ; demande un PEP qui applique ses décisions. |
| AgentCore Gateway + Policy | Interception et autorisation intégrées des appels MCP, avec contrôle du principal, de l'outil et des arguments pris en charge. |

Pour cette première phase, AgentCore Policy suffit à évaluer les appels MCP à la Gateway selon l'identité authentifiée, les attributs du token et les paramètres d'outil pris en charge (via des politiques Cedar). Nous n'ajoutons donc pas Verified Permissions : ce service distinct nécessiterait un composant chargé de l'interroger et d'appliquer sa décision. En cas de refus ou d'erreur d'autorisation, l'action doit rester bloquée.

L'intérêt pédagogique se trouve surtout dans la conception de politiques correctes et dans la vérification de leur application à un point de passage fiable. Héberger un moteur Cedar ou réécrire son fonctionnement n'est pas notre priorité. Une version minimale en Python peut toutefois servir de point de comparaison, sans devenir nécessaire au fonctionnement du système final.

La protection repose sur plusieurs contrôles complémentaires : l'identité authentifiée permet d'identifier l'utilisateur, AgentCore Policy applique les règles Cedar aux appels d'outils passant par Gateway, et IAM limite les actions possibles sur les ressources AWS. Les politiques et les permissions seront adaptées aux opérations retenues, puis testées ensemble pour vérifier que les actions interdites sont bien bloquées.

### 3.4. Identités, permissions cloud et outils

**Choix retenu : IAM comme couche de sécurité indépendante ; outils MCP limités à S3 et DynamoDB.**

Cognito vérifie l'identité de l'utilisateur et délivre un token signé cryptographiquement ; AgentCore Identity intervient dans la gestion des accès et des identifiants, selon les besoins retenus. L'identité utilisateur propagée à Gateway doit provenir d'un contexte authentifié, jamais d'un argument librement choisi par le LLM. L'identité de l'agent et les rôles AWS d'exécution doivent être distingués.

Les outils ciblent des opérations simples de lecture, modification ou suppression de documents S3, ainsi que de consultation et modification d'enregistrements DynamoDB. Cela permet d'étudier les restrictions par objet, préfixe, table, clé de partition, attribut ou tag, selon les capacités des services.

Les composants qui exécutent les outils en dehors du runtime disposent de rôles IAM limités aux actions et aux ressources dont ils ont besoin. IAM apporte ainsi une protection supplémentaire, indépendante des règles Cedar.

Il faut toutefois distinguer les droits du composant de ceux de chaque utilisateur. Si tous les utilisateurs passent par un même rôle AWS qui peut accéder à tous leurs documents, IAM ne peut pas garantir à lui seul qu'un utilisateur reste dans son propre périmètre. Pour les expériences qui nécessitent cette séparation directement dans AWS, nous devrons étudier des rôles distincts ou des sessions STS temporaires dont les permissions sont limitées à l'utilisateur concerné.

Les possibilités de restriction dépendent aussi des services et des opérations. Pour les permissions natives S3, par exemple, les tags existants permettent de filtrer la lecture, mais ne permettent pas les mêmes restrictions pour l'écriture ou la suppression. Les contrôles d'autorisation de la chaîne  (IAM + Agentcore Identity / Policy) peuvent néanmoins refuser ces actions selon les droits de l'utilisateur. Nous devrons donc vérifier les permissions réellement prises en charge pour chaque action testée.

Nous vérifierons comment Cedar et IAM se complètent en observant les refus de la passerelle et ceux d'AWS, sur des ressources de démonstration isolées.

### 3.5. Guardrails et injections indirectes

**Choix retenu : conserver les contrôles de contenu comme protections complémentaires.**

Les contrôles avant et après le traitement par le modèle, ainsi que Bedrock Guardrails, protègent les entrées, les résultats d'outils et les sorties. Ils ne décident pas si une action est autorisée. La validation stricte du format et du typage des paramètres (schémas, expressions régulières) reste elle aussi distincte du filtrage sémantique de contenu.

Un document contenant une instruction malveillante peut conduire le LLM à proposer une suppression interdite. Même si la détection échoue, la politique d'autorisation doit bloquer cette action. Nous ne supposons pas qu'un mécanisme de nettoyage puisse éliminer toutes les injections.

Les actions permises par les droits permanents mais non souhaitées pour la tâche constituent un risque distinct. Des permissions limitées à la tâche ou une confirmation explicite des opérations sensibles pourront être étudiées, à partir d'un contexte établi hors du LLM.

### 3.6. Architecture agentique : agent unique ou multi-agents

**Choix retenu : un agent Strands unique dans la première phase.**

Le même agent utilise les outils S3 et DynamoDB via la passerelle externe. Aucun orchestrateur, agent spécialisé ou mécanisme de délégation n'est nécessaire pour démontrer le contrôle des actions. Cette architecture réduit la complexité de développement et permet de concentrer les tests sur les identités utilisateur, les politiques d'autorisation et l'exécution effective des outils.

Nous pourrons étudier une architecture multi-agents dans une seconde phase, une fois le fonctionnement avec un seul agent validé, si elle permet d'explorer des risques supplémentaires liés à la délégation et à la transmission des identités. Elle n'est pas nécessaire pour le premier jalon.

## 4. Architecture initiale et validation

```mermaid
flowchart TD
    U[Utilisateur] --> A[Authentification Cognito]
    A --> R[Agent Strands unique dans AgentCore Runtime - microVM]
    R --> G[AgentCore Gateway - PEP MCP]
    G --> P[AgentCore Policy - PDP Cedar]
    P -->|Refus| D[Action bloquee]
    P -->|Autorisation| G
    G -->|Decision favorable| T[Validation et execution externe]
    T --> I[Permissions IAM]
    I --> S[S3 et DynamoDB]
    G --> L[Traces et preuves de securite]
    T --> L
    D --> L
```

Les contrôles de contenu interviennent avant le modèle, sur les résultats d'outils et avant restitution selon les expérimentations. Le schéma représente le chemin logique d'autorisation de la première phase, avec un agent unique, et non une configuration déjà déployée.

Les traces portent en priorité sur la sécurité : identité, action, ressource, paramètres utiles, version de la politique, décision, raison du blocage et résultat réel. Il faut pouvoir relier les événements des Guardrails, de Gateway, des composants qui exécutent les outils et d'AWS, sans exposer de secrets. Le coût, le nombre de tokens et la latence restent des mesures secondaires.

Le référentiel comprendra **20 actions autorisées et 20 interdites**. Chaque cas définit l'identité, l'action, la ressource, les paramètres, le verdict attendu et les preuves d'exécution ou de non-exécution. Aux tests directs du mécanisme d'autorisation (sans le LLM) s'ajoutent des tests de bout en bout, soumis à l'agent, qui associent une demande et une identité. Un LLM utilisé comme juge analysera aussi les traces et les réponses de manière qualitative. Pour les décisions et les effets que l'on peut vérifier, les résultats attendus définis dans les tests restent la référence ; les cas ambigus sont revus par une personne.

Les objectifs sont de bloquer les 20 opérations interdites, de permettre les 20 opérations légitimes et de journaliser 100 % des décisions d'accès du référentiel. Les tests de contournement, d'injection indirecte et d'isolation complètent cette validation. Cependant, ces résultats ne constitueront pas une preuve universelle de sécurité.

## 5. Conclusion

Conserver AgentCore ne change pas notre priorité : la cybersécurité. Cela réduit le travail de gestion de l'infrastructure et nous laisse plus de temps pour le modèle de menace, les politiques Cedar et IAM, la transmission des identités, l'application des décisions et les preuves apportées par les tests. Les alternatives open source auraient pu être intéressantes si elles répondaient à un risque supplémentaire identifié.

Le périmètre et les décisions présentés ici devront être répercutés dans la spécification technique et la roadmap après validation collective.

## Références techniques

- [AWS — AgentCore Runtime : microVMs](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-how-it-works.html)
- [AWS — Bonnes pratiques de sécurité Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-security-best-practices.html)
- [AWS — AgentCore : prise en main de Policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-getting-started.html)
- [AWS — Verified Permissions](https://docs.aws.amazon.com/verifiedpermissions/latest/userguide/what-is-avp.html)
- [NVIDIA — OpenShell : contrôles de sécurité](https://docs.nvidia.com/openshell/latest/security/best-practices)
- [NVIDIA — OpenShell v0.1.11 : règles réseau et MCP](https://docs.nvidia.com/openshell/v0.1.11/how-it-works/policies/network-rules)
- [OpenSandbox — Architecture](https://github.com/opensandbox-group/OpenSandbox/blob/main/docs/architecture/index.md)
- Documents internes : `docs/SPEC.md`, `docs/CI.md`, cahier des charges et retour de Badr, déposant du projet.
