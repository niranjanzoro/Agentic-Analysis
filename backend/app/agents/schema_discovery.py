import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from app.agents.prompt_safety import UNTRUSTED_DATA_INSTRUCTION, frame_untrusted_data
from app.contracts.agents import (
    GenericSchemaContext,
    RelevantEntity,
    SchemaRelevanceSelection,
    SemanticIntent,
)
from app.providers.interfaces import LanguageModelProvider
from app.providers.mcp_data import MCPApplicationCatalog


class SchemaDiscoveryError(ValueError):
    pass


class SchemaDiscoveryAgent:
    """Discovers source metadata and selects relevant IDs without schema mappings."""

    _required_capabilities = {
        "list_capabilities",
        "discover_schema",
        "get_table_metadata",
        "get_column_metadata",
        "get_relationship_metadata",
    }

    def __init__(
        self,
        catalog: MCPApplicationCatalog | Callable[[str], MCPApplicationCatalog],
        language_model: LanguageModelProvider,
        model_options: Mapping[str, Any] | None = None,
    ) -> None:
        self._catalog = catalog
        self._language_model = language_model
        self._model_options = dict(model_options or {})

    async def discover(
        self,
        server_id: str,
        application_id: str,
        intent: SemanticIntent,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> GenericSchemaContext:
        if callable(self._catalog):
            try:
                catalog = self._catalog(server_id, principal)  # type: ignore[call-arg]
            except TypeError:
                catalog = self._catalog(server_id)
        else:
            catalog = self._catalog
        query_dialect = _query_dialect(
            await catalog.applications(), application_id
        )
        capability_result = await catalog.capabilities(application_id)
        capability_values = _records(capability_result, ("capabilities", "tools"))
        tool_names = {
            str(item.get("tool") or item.get("name") or item.get("id", ""))
            for item in capability_values
        }
        missing = self._required_capabilities - tool_names
        if missing:
            raise SchemaDiscoveryError(
                "MCP source does not advertise required metadata capabilities: "
                + ", ".join(sorted(missing))
            )

        schema = await catalog.schema(application_id)
        raw_entities = _records(schema, ("objects", "entities", "tables"))
        entities: list[dict[str, Any]] = []
        fields: list[dict[str, Any]] = []
        for raw_entity in raw_entities:
            entity_id = _identifier(raw_entity)
            if not entity_id:
                message = "Discovered metadata contains an entity without an identifier."
                raise SchemaDiscoveryError(message)
            table = await catalog.table(application_id, entity_id)
            table_payload = table.get("table", table)
            if not isinstance(table_payload, Mapping):
                raise SchemaDiscoveryError("MCP returned invalid entity metadata.")
            column_response = await catalog.columns(application_id, entity_id)
            entity_fields = _records(column_response, ("columns", "fields"))
            if not entity_fields:
                entity_fields = _records(table_payload, ("columns", "fields"))
            normalized_fields = []
            for raw_field in entity_fields:
                field_id = _identifier(raw_field)
                if not field_id:
                    message = "Discovered metadata contains a field without an identifier."
                    raise SchemaDiscoveryError(message)
                record = {"entity_id": entity_id, **dict(raw_field)}
                fields.append(record)
                normalized_fields.append(record)
            entities.append(
                {
                    **dict(raw_entity),
                    "metadata": dict(table_payload),
                    "fields": normalized_fields,
                }
            )

        relationship_response = await catalog.relationships(application_id)
        relationships = _records(relationship_response, ("relationships", "relations"))
        selection = await self._select_relevant(intent, entities, fields, relationships)
        discovered_entity_fields = {
            _identifier(entity): {_identifier(field) for field in entity.get("fields", [])}
            for entity in entities
        }
        relevant = [
            RelevantEntity(
                entity_id=item.entity_id,
                reason=item.reason,
                relevant_field_ids=[
                    field_id for field_id in item.relevant_field_ids
                    if field_id in discovered_entity_fields.get(item.entity_id, set())
                ],
            )
            for item in selection.relevant_entities
            if item.entity_id in discovered_entity_fields
        ]
        discovered_relationships = {
            json.dumps(item, sort_keys=True, default=str) for item in relationships
        }
        relevant_relationships = [
            item
            for item in selection.relevant_relationships
            if json.dumps(item, sort_keys=True, default=str) in discovered_relationships
        ]
        return GenericSchemaContext(
            server_id=server_id,
            application_id=application_id,
            query_dialect=query_dialect,
            capabilities=capability_values,
            entities=entities,
            fields=fields,
            relationships=relationships,
            relevant_relationships=relevant_relationships,
            relevant_entities=relevant,
        )

    async def _select_relevant(
        self,
        intent: SemanticIntent,
        entities: Sequence[Mapping[str, Any]],
        fields: Sequence[Mapping[str, Any]],
        relationships: Sequence[Mapping[str, Any]],
    ) -> SchemaRelevanceSelection:
        payload = {
            "intent": intent.model_dump(mode="json"),
            "entities": list(entities),
            "fields": list(fields),
            "relationships": list(relationships),
        }
        prompt = (
            "Select the discovered entities and fields most relevant to the semantic intent. "
            "Use only exact entity_id and field identifiers present in the supplied metadata. "
            "For relevant_relationships, copy relationship objects exactly from supplied metadata. "
            "Do not create mappings, fields, entities, or relationships. Return JSON only with "
            "the shape {\"relevant_entities\":[{\"entity_id\":string,\"reason\":string,"
            "\"relevant_field_ids\":[string]}],\"relevant_relationships\":[object]}.\n"
            f"{UNTRUSTED_DATA_INSTRUCTION}\n"
            + frame_untrusted_data("schema_metadata", payload)
        )
        raw = await self._language_model.generate(
            [{"role": "user", "content": prompt}],
            options=self._model_options,
        )
        try:
            return SchemaRelevanceSelection.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError) as error:
            message = "The model returned an invalid schema relevance selection."
            raise SchemaDiscoveryError(message) from error


def _records(value: Mapping[str, Any], keys: Sequence[str]) -> list[dict[str, Any]]:
    for key in keys:
        candidate = value.get(key)
        if isinstance(candidate, list):
            return [dict(item) for item in candidate if isinstance(item, Mapping)]
    return []


def _identifier(value: Mapping[str, Any]) -> str | None:
    identifier = value.get("id") or value.get("name")
    return str(identifier) if identifier is not None else None


def _query_dialect(applications: Mapping[str, Any], application_id: str) -> str | None:
    values = _records(applications, ("applications", "sources"))
    for item in values:
        if _identifier(item) == application_id:
            dialect = item.get("query_dialect") or item.get("sql_dialect")
            if isinstance(dialect, str) and dialect.strip():
                return dialect.strip().lower()
    return None
