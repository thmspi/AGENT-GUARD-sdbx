# AGENT-GUARD

## Development roadmap

The [development specification and task backlog](docs/ROADMAP.md) covers AgentCore memory, evaluations, OpenTelemetry/X-Ray, Managed Grafana, and credit-funded experiments.

The current delivery priorities are multi-agent orchestration and tools, then observability, then canaries and load acceptance. The roadmap retains the full delivery scope and required evidence.

Un agent IA peut consulter des fichiers et appeler des services. Sans règles d’accès claires, il risque d’exécuter une action non autorisée. AGENT-GUARD propose une passerelle de politiques qui contrôle les opérations d’un agent expérimental sur des outils factices.

Pour commencer à contribuer, consultez le [guide de travail en équipe](docs/GUIDE-EQUIPE.md).

## CI et déploiement

Les conventions du monorepo, les commandes locales et la procédure de planification et d’application Terraform sont décrites dans le [guide CI et déploiement](docs/CI.md).

The protected synthetic tool permission matrix and verification steps are described in the [Runtime tool guide](backend/agentcore/chat/README.md#protected-synthetic-tools).

## Web demonstration

The React workspace, Python API with streaming and Terraform infrastructure are described in [the web foundation guide](docs/WEB.md). The interface’s visual system is recorded in [DESIGN.md](DESIGN.md). Deployment remains subject to the repository’s manual approval process.
