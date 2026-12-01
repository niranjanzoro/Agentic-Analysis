from __future__ import annotations

import asyncio

from app.contracts.security import Policy, Resource, Role, User
from app.security import PolicyAuthorizationService, _coerce_resource


def test_coerce_resource_preserves_tenant_entities_fields_and_relationships() -> None:
    raw = {
        "tenant_id": "tenant-alpha",
        "server_id": "srv-1",
        "application_id": "app-1",
        "database_id": "db-1",
        "schema_id": "public",
        "operation": "read",
        "entity_ids": ["orders", "customers"],
        "field_ids": ["orders.amount", "customers.region"],
        "relationship_ids": [{"from": "orders.customer_id", "to": "customers.id"}],
    }
    resource = _coerce_resource(raw)
    assert resource.tenant_id == "tenant-alpha"
    assert resource.database_id == "db-1"
    assert resource.schema_id == "public"
    assert resource.entity_ids == ["orders", "customers"]
    assert resource.field_ids == ["orders.amount", "customers.region"]
    assert resource.relationship_ids == [{"from": "orders.customer_id", "to": "customers.id"}]
    round_trip = Resource.model_validate(resource.model_dump(mode="json"))
    assert round_trip == resource


def test_cross_tenant_access_is_denied_even_with_wildcard_allow_policy() -> None:
    async def run() -> bool:
        policy = Policy.model_validate(
            {
                "policy_id": "allow-all",
                "effect": "allow",
                "subjects": {"all_authenticated": True},
                "actions": ["*"],
                "resource": {"resource_type": "*"},
            }
        )
        service = PolicyAuthorizationService([policy])
        user = User(user_id="u1", tenant_id="tenant-a", roles=[Role(role_id="reader")])
        return await service.authorize(
            user.model_dump(mode="json"),
            "analytics.read_query",
            {
                "tenant_id": "tenant-b",
                "server_id": "srv-1",
                "application_id": "app-1",
                "operation": "read",
            },
        )

    assert asyncio.run(run()) is False


def test_column_level_explicit_deny_blocks_restricted_column() -> None:
    async def run() -> tuple[bool, bool]:
        allow = Policy.model_validate(
            {
                "policy_id": "allow-app",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["analytics.read_query"],
                "resource": {"resource_type": "query", "application_id": "hr-db"},
            }
        )
        deny_salary = Policy.model_validate(
            {
                "policy_id": "deny-salary",
                "effect": "deny",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["analytics.read_query"],
                "resource": {
                    "resource_type": "query",
                    "application_id": "hr-db",
                    "field_ids": ["employees.salary"],
                },
            }
        )
        service = PolicyAuthorizationService([allow, deny_salary])
        user = User(user_id="u1", tenant_id="t1", roles=[Role(role_id="analyst")])
        ok = await service.authorize(
            user.model_dump(mode="json"),
            "analytics.read_query",
            {
                "tenant_id": "t1",
                "server_id": "s1",
                "application_id": "hr-db",
                "operation": "read",
                "entity_ids": ["employees"],
                "field_ids": ["employees.department"],
            },
        )
        blocked = await service.authorize(
            user.model_dump(mode="json"),
            "analytics.read_query",
            {
                "tenant_id": "t1",
                "server_id": "s1",
                "application_id": "hr-db",
                "operation": "read",
                "entity_ids": ["employees"],
                "field_ids": ["employees.department", "employees.salary"],
            },
        )
        return ok, blocked

    ok, blocked = asyncio.run(run())
    assert ok is True
    assert blocked is False


def test_row_filter_policy_deterministically_injects_where_clause() -> None:
    from app.agents.sql_generation import SQLGenerationAgent
    from app.agents.sql_validation import SQLValidationAgent
    from app.contracts.agents import GenericSchemaContext
    from app.contracts.query_plan import FieldReference, GeneratedQuery, SemanticQueryPlan

    class NoopLLM:
        async def generate(self, messages, *, options):
            return "{}"

    async def run():
        policy = Policy.model_validate(
            {
                "policy_id": "tenant-rls",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["analytics.read_query"],
                "resource": {
                    "resource_type": "query",
                    "application_id": "sales-db",
                    "row_filters": {"orders": {"tenant_id": "$user.tenant_id"}},
                },
            }
        )
        authz = PolicyAuthorizationService([policy])
        schema = GenericSchemaContext(
            server_id="srv-1",
            application_id="sales-db",
            query_dialect="mysql",
            capabilities=[],
            entities=[{"id": "orders"}],
            fields=[
                {"entity_id": "orders", "id": "region", "type": "VARCHAR"},
                {"entity_id": "orders", "id": "revenue", "type": "DECIMAL"},
                {"entity_id": "orders", "id": "tenant_id", "type": "VARCHAR"},
            ],
            relationships=[],
            relevant_entities=[],
            relevant_relationships=[],
        )
        plan = SemanticQueryPlan(
            server_id="srv-1",
            application_id="sales-db",
            base_entity_id="orders",
            metric=FieldReference(entity_id="orders", field_id="revenue"),
            aggregation="sum",
            dimensions=[FieldReference(entity_id="orders", field_id="region")],
        )
        generator = SQLGenerationAgent(NoopLLM(), max_rows=100)
        generated = generator.generate(plan, schema, requested_limit=10)
        validator = SQLValidationAgent(generator, authz, max_rows=100)
        user = User(user_id="u1", tenant_id="acme-corp", roles=[Role(role_id="analyst")])
        return await validator.validate(generated, schema, user.model_dump(mode="json"))

    validated = asyncio.run(run())
    assert "_rls_0" in validated.parameters
    assert validated.parameters["_rls_0"] == "acme-corp"
    assert "tenant_id" in validated.statement
    assert ":_rls_0" in validated.statement or "%(_rls_0)s" in validated.statement
