from collections.abc import Mapping
from typing import Any

from app.adapters.mcp_client import MCPDataCatalog, build_catalog
from app.agents.analytics_request_orchestrator import AnalyticsRequestOrchestrator
from app.agents.conversation_context import ConversationContextAgent
from app.agents.conversational_analytics import ConversationalAnalyticsEngine
from app.agents.dashboard_composition import DashboardComposer
from app.agents.intent import IntentAgent
from app.agents.query_pipeline import AnalyticsQueryPipeline
from app.agents.root_cause_analysis import RootCauseAnalysisEngine, RootCauseExplainer
from app.agents.schema_discovery import SchemaDiscoveryAgent
from app.agents.sql_generation import SQLGenerationAgent
from app.agents.sql_validation import SQLValidationAgent
from app.config import Settings
from app.contracts.security import Policy
from app.providers.interfaces import PersistenceProvider
from app.providers.language_model import load_language_model_provider
from app.providers.memory import InMemoryPersistenceProvider
from app.providers.sqlalchemy_persistence import SQLAlchemyPersistenceProvider


def load_persistence_provider(settings: Settings) -> PersistenceProvider:
    configured = settings.persistence_provider.strip()
    if configured in {"memory", "app.providers.memory:InMemoryPersistenceProvider"}:
        if settings.app_env.strip().casefold() == "production":
            raise ValueError("InMemoryPersistenceProvider is not allowed in production.")
        return InMemoryPersistenceProvider()
    if configured in {"sqlalchemy", "app.providers.sqlalchemy_persistence:SQLAlchemyPersistenceProvider"}:
        dsn = settings.persistence_dsn or "sqlite:///./analytics_state.db"
        return SQLAlchemyPersistenceProvider(dsn)
    raise ValueError(f"Unsupported persistence provider: {configured}")
from app.security import PolicyAuthorizationService
from app.services.query_execution import QueryExecutionService


def validate_mcp_startup_config(settings: Settings) -> None:
    """Fail closed at startup if mandatory MCP authentication/signing config is missing or unsafe."""
    if settings.app_env.strip().casefold() == "production" and not settings.mcp_require_auth:
        raise ValueError("MCP authentication cannot be disabled in production.")
    if not settings.mcp_require_auth:
        return
    if not settings.mcp_server_urls:
        return
    tokens = settings.mcp_service_tokens
    for server_id in settings.mcp_server_urls:
        token = tokens.get(server_id, settings.mcp_service_token)
        if not token or not token.strip():
            raise ValueError(f"MCP service credential is missing for server '{server_id}'.")
    signing_key = settings.mcp_context_signing_private_key or settings.mcp_context_signing_key
    if not signing_key or not signing_key.strip():
        raise ValueError("MCP user-context signing key is required when MCP servers are configured.")
    if settings.mcp_context_algorithm not in {"RS256", "ES256", "HS256"}:
        raise ValueError("Unsupported MCP context signing algorithm.")


def build_analytics_request_orchestrator(settings: Settings) -> AnalyticsRequestOrchestrator:
    """Wire the existing generic contracts and agents into the API runtime."""
    validate_mcp_startup_config(settings)
    language_model = load_language_model_provider(settings.language_model_provider)
    authorization = PolicyAuthorizationService(
        [Policy.model_validate(item) for item in settings.authorization_policies]
    )
    signing_key = settings.mcp_context_signing_private_key or settings.mcp_context_signing_key
    algorithm = (
        settings.mcp_context_algorithm
        if settings.mcp_context_signing_private_key
        else ("HS256" if settings.mcp_context_signing_key else settings.mcp_context_algorithm)
    )

    def catalog_factory(
        server_id: str, principal: Mapping[str, Any] | None = None
    ) -> MCPDataCatalog:
        token = settings.mcp_service_tokens.get(server_id, settings.mcp_service_token)
        effective_principal = principal
        if principal is not None:
            granted = authorization.granted_mcp_actions_sync(principal, server_id=server_id)
            if granted:
                merged = dict(principal)
                existing = [
                    p.get("permission_id") if isinstance(p, Mapping) else str(p)
                    for p in (merged.get("permissions") or [])
                ]
                merged["permissions"] = [
                    {"permission_id": p} for p in sorted({*existing, *granted} - {""})
                ]
                effective_principal = merged
        return build_catalog(
            server_id,
            settings.mcp_server_urls,
            settings.mcp_timeout_seconds,
            service_token=token,
            context_signing_key=signing_key,
            context_algorithm=algorithm,
            context_key_id=settings.mcp_context_signing_key_id,
            context_issuer=settings.mcp_context_issuer,
            context_ttl_seconds=settings.mcp_context_ttl_seconds,
            principal=effective_principal,
            require_auth=settings.mcp_require_auth,
        )
    persistence = load_persistence_provider(settings)
    context = ConversationContextAgent(persistence, settings.conversation_max_turns)
    model_options = {
        **settings.language_model_options,
        "max_retries": settings.llm_max_retries,
        "timeout_seconds": settings.agent_timeout_seconds,
    }
    intent = IntentAgent(language_model, model_options)
    generator = SQLGenerationAgent(language_model, max_rows=settings.query_max_rows)
    validator = SQLValidationAgent(generator, authorization, max_rows=settings.query_max_rows)
    execution = QueryExecutionService(
        catalog_factory,
        timeout_seconds=settings.query_execution_timeout_seconds,
        max_rows=settings.query_max_rows,
    )
    pipeline = AnalyticsQueryPipeline(generator, validator, execution)
    conversations = ConversationalAnalyticsEngine(context, intent, pipeline)
    root_cause = RootCauseAnalysisEngine(
        pipeline,
        RootCauseExplainer(language_model, settings.language_model_options),
        max_rows=max(settings.query_max_rows, 2),
    )
    discovery = SchemaDiscoveryAgent(
        catalog_factory, language_model, settings.language_model_options
    )
    orchestrator = AnalyticsRequestOrchestrator(
        context=context,
        conversations=conversations,
        schema_discovery=discovery,
        root_cause=root_cause,
        dashboard_composer=DashboardComposer(),
        intent=intent,
        sensitive_patterns=settings.sensitive_field_patterns,
        sensitive_mask=settings.sensitive_mask_value,
    )
    setattr(orchestrator, "_persistence_provider", persistence)
    setattr(orchestrator, "_language_model_provider", language_model)
    return orchestrator
