# Guide de travail en équipe

Ce guide présente les habitudes à suivre pour contribuer au projet. Les commandes détaillées sont dans le [guide CI et déploiement](CI.md) et le [guide de l'application web](WEB.md).

## Sommaire

1. [Structure du dépôt](#structure-du-dépôt)
2. [Écrire du code](#écrire-du-code)
3. [Pousser et déployer son code](#pousser-et-déployer-son-code)
4. [Comprendre la CI](#comprendre-la-ci)

## Structure du dépôt

| Dossier | Contenu |
| --- | --- |
| `frontend/` | Interface React, TypeScript et Vite |
| `backend/` | Services Lambda dans `lambdas/` et futurs services AgentCore dans `agentcore/` |
| `infra/` | Infrastructure AWS décrite avec Terraform et spécification OpenAPI |
| `.github/` | Workflows GitHub Actions et scripts utilisés par la CI |

## Écrire du code

### Organiser son travail

Créez une branche `feature/<sujet>` depuis `main` et essayez de limiter les changements au sein de la branche à un seul objectif pour que la PR reste claire.

Veillez à respecter les conventions de nommage, de commentaires et de formatage. Écrivez des tests pour vous assurer, dans la mesure du possible, que le code fonctionne comme prévu et que de futurs changements ne cassent pas un comportement attendu.

Le dépôt est public : n'y placez pas de secrets, de données personnelles ou de fichiers d'état Terraform. Utilisez les secrets GitHub Actions ou un gestionnaire de secrets adapté.

### Infrastructure

Décrivez les ressources AWS dans `infra/` avec Terraform, en réutilisant les ressources et références existantes. Reliez les nouvelles ressources à celles qui les utilisent dans le code Terraform ; placez les valeurs propres à chaque environnement dans `infra/environments/`, sans secret. Pour une modification de l'API, mettez également à jour sa spécification unique `infra/openapi/openapi.json.tftpl` et les intégrations concernées.

Vérifiez localement le format et la validité Terraform, puis examinez le plan généré par GitHub Actions avant tout déploiement. Les opérations qui modifient l'infrastructure ou son état passent par Terraform sur un runner GitHub Actions, après approbation manuelle explicite ; ne les lancez pas depuis votre machine et ne modifiez pas directement les ressources AWS.

> **Note 1:** Un seul **apply** peut s'exécuter à la fois par environnement. Si une ancienne exécution attend une approbation et n'est plus utile, annulez-la pour éviter une approbation accidentelle. Si un **apply** est déjà en cours, attendez sa fin : ne l'annulez pas. Un autre déploiement peut rendre votre plan obsolète ; dans ce cas, générez et vérifiez un nouveau plan avant de l'approuver.

> **Note 2:** Essayez de regrouper les ressources d'infrastructure par objectif. Cela permet de trouver plus facilement une information et de rassembler les ressources qui interagissent entre elles.

### Backend

L'API Python se trouve dans `backend/lambdas/api/src/` : `main.py` reçoit les événements Lambda et définit les routes, et les services contiennent la logique associée. Placez le code dans la couche appropriée et référencez les nouvelles routes dans la spécification OpenAPI et la configuration d'intégration si nécessaire. Le service de réponses en streaming se trouve dans `backend/lambdas/api/src/reply.py` ; gardez son contrat cohérent avec l'API et le frontend.

Pour créer une Lambda, ajoutez un dossier `backend/lambdas/<nom>/` avec un nom en minuscules, chiffres et tirets. Pour Python, placez le code dans `src/`, les tests dans `tests/`, et ajoutez `pyproject.toml` et `uv.lock` ; le point d'entrée est `src/main.py` avec une fonction `lambda_handler`. Pour Node.js, ajoutez `package.json`, `package-lock.json` et les scripts `lint`, `test` et `build` ; listez les fichiers nécessaires dans `files` et utilisez `handler.handler` comme point d'entrée. Vous pouvez vous inspirer des services existants et de `backend/lambdas/mock/`.

Pour un runtime AgentCore, créez un dossier `backend/agentcore/<nom>/` avec un `Dockerfile` et, selon le langage utilisé, les fichiers Python ou Node.js correspondants. La CI détecte et vérifie les services dans ces dossiers ; une Lambda est empaquetée dans `artifacts/<nom>.zip`. Pour déployer un nouveau service ou ajouter une permission, décrivez aussi les ressources et leur lien avec l'artefact dans Terraform : la création du dossier ne déploie rien automatiquement. Consultez le [guide CI](CI.md#backend-service-convention) pour les conventions détaillées.

### Frontend

Modifiez l'interface dans `frontend/src/` en réutilisant les composants, styles et conventions existants. Raccordez les appels au contrat de l'API et mettez à jour les parties concernées si ce contrat change. La configuration publique nécessaire à l'authentification est chargée depuis `runtime-config.json`, produit par Terraform ; ne placez pas de secrets dans le frontend.

Le frontend est construit puis déployé avec l'infrastructure par GitHub Actions. Pour le lancer localement et le connecter à un environnement autorisé, consultez le [guide web](WEB.md).

### Tester et vérifier localement

Ajoutez des tests ciblés pour les comportements non triviaux et les corrections de bugs lorsque c'est nécessaire. Couvrez les cas importants, les erreurs et les interactions concernées, sans tester uniquement les détails internes de l'implémentation. Les tests Python sont dans le dossier `tests/` de chaque service, ceux du streaming dans `backend/lambdas/api/tests/` et ceux du frontend à côté du code concerné ; les tests Terraform sont dans `infra/tests/`.

Avant de pousser, lancez les tests, contrôles de style, de types et de sécurité applicables à vos changements, avec les mêmes commandes que la CI. Depuis la racine, `python3 scripts/services.py check` vérifie tous les services backend et nécessite Docker ; `bash .github/ci/build.sh` construit les artefacts. Chaque service Python doit conserver au moins 85 % de couverture sur l'ensemble de son code applicatif. Les versions des outils et les commandes par composant sont indiquées dans le [guide CI](CI.md).

## Pousser et déployer son code

1. Vérifiez vos changements localement, créez un commit, puis poussez votre branche et ouvrez une pull request (PR) vers `main`.
2. Dans les contrôles de la PR, corrigez les échecs et attendez que `CI gate` soit vert avant la fusion. Les tests de PR sont distincts du déploiement.

   > La page de la PR affiche la branche cible et les contrôles en cours. Attendez que `CI gate` soit vert et consultez l'onglet **Checks** pour le détail.

   ![Exemple de pull request avec les contrôles en cours](imgs/GuideCI-PRchecks.png)

3. Pour déployer en **dev**, ouvrez dans **Actions** l'exécution **Deploy dev** correspondant au commit voulu. Vérifiez que la CI de ce commit est verte, puis examinez le résumé et la sortie du **plan** Terraform : il décrit les changements prévus sans les appliquer. Si vous validez ce plan, cliquez sur **Review deployments**, cochez l'environnement `dev`, puis cliquez sur **Approve and deploy**. Le job **apply** applique alors le plan validé dans cette même exécution.

   > Le résumé du job **plan** présente les ressources concernées. Vérifiez les créations, modifications et suppressions ainsi que la sortie détaillée avant de continuer.

   ![Exemple de résumé d'un plan Terraform](imgs/GuideCI-PlanSummary.png)

   > Une fois le plan terminé, le job **apply** attend une approbation. Cliquez sur **Review pending deployments** pour ouvrir la fenêtre de validation.

   ![Job apply en attente d'approbation](imgs/GuideCI-pendingApply.png)

   > Dans la fenêtre de validation, sélectionnez `dev`, puis **Approve and deploy** après avoir vérifié le plan. La même démarche s'applique à `prod`.

   ![Fenêtre d'approbation du déploiement dev](imgs/GuideCI-ApprovalWindow.png)

   > Si un autre **apply** occupe le même environnement, le nouveau job attend sa fin avant de pouvoir être approuvé ou exécuté. Voir la note sur les déploiements simultanés ci-dessus.

   ![Job apply attendant la fin d'un autre déploiement](imgs/GuideCI-otherWorkflowRunning.png)

> **IMPORTANT:** Lorsque l'on déploie de l'infrastructure, il est **ESSENTIEL** de vérifier le plan généré. Le plan doit correspondre à ce que vous avez fait. Si des ressources sont détruites ou créées en masse, il y a probablement quelque chose qui ne va pas ! L'infrastructure coûte de l'argent : veillez à toujours maîtriser ce que vous faites. Par ailleurs, faites attention à ne pas détruire ou remplacer des ressources qui doivent persister ***(bases de données, domaines en tout genre, API...)***.

4. Pour la **production**, fusionnez les changements dans `main` via une PR dont la CI est verte. Le push résultant sur `main` prépare un plan **Deploy prod** ; examinez-le, puis cochez `prod` dans **Review deployments** et choisissez **Approve and deploy** dans cette même exécution.

Chaque push sur une branche lance automatiquement la préparation d'un plan dev, y compris avant l'ouverture ou la réussite de la PR. Un push sur `main` prépare également un plan prod. Le plan ne déploie rien tant que l'application n'est pas approuvée. Si un plan a expiré ou est devenu obsolète, lancez une nouvelle exécution complète et examinez le nouveau plan avant de l'approuver. Voir le [guide CI et déploiement](CI.md) pour la procédure détaillée.

## Comprendre la CI

GitHub Actions sépare les vérifications de PR des workflows de déploiement. À l'ouverture ou à la mise à jour d'une PR, la CI détecte les fichiers modifiés et sélectionne uniquement les jobs en lien avec les changements *(de l'ensemble de la PR, pas seulement du dernier commit)* ; une modification de documentation seule ne lance pas les suites des composants. La recherche de secrets s'exécute sur chaque PR, y compris sur les commits où un secret aurait été supprimé ensuite.

| Job ou étape | Quand et pourquoi |
| --- | --- |
| **Changed paths** | Sur chaque PR : détermine quelles suites exécuter selon les fichiers modifiés. |
| **Gitleaks** | Sur chaque PR : recherche des secrets dans les commits pour éviter leur exposition. |
| **Frontend** | Si le frontend change : lint, tests Vitest, vérification des types et build pour détecter les erreurs de code et de compilation. |
| **Backend** | Si le backend change : détecte les services, exécute leurs tests et contrôles, construit et analyse les images éventuelles. |
| **Infrastructure** | Si le frontend, le backend ou l'infrastructure change : construction des artefacts, format, validation et tests Terraform ; Checkov recherche des problèmes de configuration. |
| **Scans Trivy** | Pour les services backend et selon les changements du frontend : recherche de vulnérabilités dans les dépendances et les images. |
| **Workflow** | Si la CI change : vérifie les workflows et leurs scripts pour détecter les erreurs de configuration. |
| **Backend mutation report** | Sur les PR backend : modifie temporairement le code pour voir si les tests détectent ces changements ; rapport séparé, hors de `CI gate`. |
| **CI gate** | Sur chaque PR : regroupe les résultats attendus et échoue si un contrôle requis échoue ou manque. |

   > L'onglet **Checks** présente les contrôles réussis, ignorés ou en échec.

   ![Exemple de contrôles CI et de leurs résultats](imgs/GuideCI-Checks.png)

Les workflows de déploiement construisent ou récupèrent les artefacts et exécutent ensuite **plan** : Terraform compare la configuration à l'état de l'environnement et présente les changements prévus. Après revue et approbation manuelle, **apply** applique le plan enregistré avec les mêmes artefacts. Il n'existe pas de job **destroy** dans le workflow normal : une suppression éventuelle apparaît dans le plan et doit être examinée avant approbation.

Le dépôt utilise un seul environnement GitHub, `playground`, pour l’application. Le plan est automatique, sans environnement protégé, avec un rôle IAM de lecture seule. Toute branche peut y déployer. Les anciens environnements dev/prod ne sont pas modifiés par ces déploiements.
