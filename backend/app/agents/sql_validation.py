import re
from collections.abc import Mapping
from uuid import uuid4

import sqlglot
from sqlglot import exp

from app.agents.query_plan_validation import validate_semantic_plan
from app.agents.sql_generation import SQLGenerationAgent
from app.contracts.agents import GenericSchemaContext
from app.contracts.query_plan import GeneratedQuery, ValidatedQuery
from app.providers.interfaces import AuthorizationProvider


class SQLValidationError(ValueError):
    pass


ALLOWED_ANALYTICAL_FUNCTIONS: frozenset[str] = frozenset(
    {
        "ABS",
        "AVG",
        "CASE",
        "CAST",
        "CEIL",
        "CEILING",
        "COALESCE",
        "CONCAT",
        "COUNT",
        "DATE",
        "DATE_FORMAT",
        "DATE_TRUNC",
        "DAY",
        "DENSE_RANK",
        "EXTRACT",
        "FLOOR",
        "IF",
        "IFNULL",
        "LAG",
        "LEAD",
        "LENGTH",
        "LOWER",
        "MAX",
        "MIN",
        "MONTH",
        "NULLIF",
        "QUARTER",
        "RANK",
        "ROUND",
        "ROW_NUMBER",
        "STRFTIME",
        "STR_TO_DATE",
        "SUBSTRING",
        "SUM",
        "TIME_TO_STR",
        "TRIM",
        "TRY_CAST",
        "TS_OR_DS_TO_TIMESTAMP",
        "UPPER",
        "WEEK",
        "YEAR",
    }
)

_FORBIDDEN_SQL_PATTERNS = re.compile(
    r"\b(FOR\s+(UPDATE|SHARE)|LOCK\s+IN\s+SHARE\s+MODE|INTO\s+(OUTFILE|DUMPFILE))\b",
    re.IGNORECASE,
)


def validate_read_only_sql_ast(
    statement: str,
    dialect: str,
    *,
    allowed_functions: frozenset[str] | None = None,
) -> tuple[exp.Select, list[str], list[str]]:
    """Parse and validate a single read-only SELECT AST, returning (ast, entity_ids, field_ids)."""
    if not statement or not statement.strip():
        raise SQLValidationError("A non-empty SQL statement is required.")
    if re.search(r";\s*\S", statement.rstrip().rstrip(";")):
        raise SQLValidationError("Multiple SQL statements are not allowed.")
    try:
        expressions = sqlglot.parse(statement, read=dialect)
    except sqlglot.errors.SqlglotError as error:
        raise SQLValidationError("SQL syntax is invalid.") from error
    if len(expressions) != 1 or not isinstance(expressions[0], exp.Select):
        raise SQLValidationError("Only one read-only SELECT operation is allowed.")
    expression = expressions[0]
    if expression.find(exp.Into):
        raise SQLValidationError("SELECT INTO operations are not allowed.")
    if expression.find(exp.Lock):
        raise SQLValidationError("Locking reads are not allowed.")
    for forbidden_type in (
        exp.Insert,
        exp.Update,
        exp.Delete,
        exp.Drop,
        exp.Alter,
        exp.Create,
        exp.Merge,
        exp.Command,
    ):
        if expression.find(forbidden_type):
            raise SQLValidationError("Only read-only SELECT operations are allowed.")
    compiled = expression.sql(dialect=dialect)
    if _FORBIDDEN_SQL_PATTERNS.search(compiled):
        raise SQLValidationError("Locking or file-export clauses are not allowed.")

    cte_names = {
        cte.alias_or_name
        for cte in expression.find_all(exp.CTE)
        if cte.alias_or_name
    }
    aliases: dict[str, str] = {}
    entity_ids_set: set[str] = set()
    for table in expression.find_all(exp.Table):
        if table.db or table.catalog:
            raise SQLValidationError("Qualified cross-source table references are not allowed.")
        name = table.name
        if name in cte_names:
            continue
        entity_ids_set.add(name)
        aliases[table.alias_or_name] = name

    single_entity = next(iter(entity_ids_set)) if len(entity_ids_set) == 1 else None
    field_ids_set: set[str] = set()
    for column in expression.find_all(exp.Column):
        if column.is_star:
            target = aliases.get(column.table) if column.table else single_entity
            if target:
                field_ids_set.add(f"{target}.*")
            continue
        if column.table:
            target = aliases.get(column.table)
            if target:
                field_ids_set.add(f"{target}.{column.name}")
        elif single_entity:
            field_ids_set.add(f"{single_entity}.{column.name}")
        else:
            field_ids_set.add(column.name)

    effective_allowed = (
        allowed_functions if allowed_functions is not None else ALLOWED_ANALYTICAL_FUNCTIONS
    )
    for function in expression.find_all(exp.Func):
        if isinstance(function, exp.Anonymous):
            raise SQLValidationError(
                "SQL contains an unrecognized or disallowed function."
            )
        function_name = function.sql_name().upper()  # type: ignore[no-untyped-call]
        if function_name not in effective_allowed:
            raise SQLValidationError(
                "SQL contains an operation outside the allowed analytical function set."
            )

    return expression, sorted(entity_ids_set), sorted(field_ids_set)


class SQLValidationAgent:
    """Fails closed on schema, type, operation, limit, SQL, or access-policy violations."""

    def __init__(
        self,
        query_generator: SQLGenerationAgent,
        authorization: AuthorizationProvider,
        *,
        max_rows: int,
    ) -> None:
        if max_rows < 1:
            raise ValueError("max_rows must be positive")
        self._query_generator = query_generator
        self._authorization = authorization
        self._max_rows = max_rows

    async def validate(
        self,
        generated: GeneratedQuery,
        schema: GenericSchemaContext,
        principal: Mapping[str, object],
    ) -> ValidatedQuery:
        try:
            validate_semantic_plan(generated.plan, schema)
            self._validate_scope_and_limits(generated, schema)
            canonical = self._query_generator.generate(
                generated.plan, schema, requested_limit=generated.limit
            )
            if (
                generated.statement != canonical.statement
                or generated.parameters != canonical.parameters
                or generated.limit != canonical.limit
                or generated.dialect != canonical.dialect
            ):
                raise SQLValidationError(
                    "Generated SQL or parameters do not match the validated semantic plan."
                )
            self._validate_sql(generated, schema)
        except (sqlglot.errors.SqlglotError, TypeError, ValueError) as error:
            if isinstance(error, SQLValidationError):
                raise
            raise SQLValidationError("The generated query did not pass validation.") from error

        resource = {
            "tenant_id": str(principal.get("tenant_id") or "default"),
            "server_id": schema.server_id,
            "application_id": schema.application_id,
            "operation": "read",
            "entity_ids": _entity_ids(generated),
            "field_ids": _field_ids(generated),
            "relationship_ids": [dict(value) for value in generated.plan.relationships],
            "limit": generated.limit,
        }
        evaluate = getattr(self._authorization, "evaluate", None)
        row_filters: Mapping[str, Mapping[str, object]] = {}
        if callable(evaluate):
            decision = await evaluate(principal, "analytics.read_query", resource)
            permitted = bool(getattr(decision, "permitted", False))
            row_filters = getattr(decision, "row_filters", {}) or {}
        else:
            permitted = await self._authorization.authorize(
                principal, "analytics.read_query", resource
            )
        if permitted is not True:
            raise SQLValidationError("Authorization policy denied this query.")

        statement = generated.statement
        parameters = dict(generated.parameters)
        if row_filters:
            statement, extra_params = _inject_row_filters(
                statement, generated.dialect, row_filters
            )
            parameters.update(extra_params)

        return ValidatedQuery(
            server_id=schema.server_id,
            application_id=schema.application_id,
            statement=statement,
            parameters=parameters,
            limit=generated.limit,
            validation_id=uuid4().hex,
            dialect=generated.dialect,
        )

    def _validate_scope_and_limits(
        self, generated: GeneratedQuery, schema: GenericSchemaContext
    ) -> None:
        if generated.dialect != schema.query_dialect:
            raise SQLValidationError("The query dialect does not match discovered source metadata.")
        if generated.limit < 1 or generated.limit > self._max_rows:
            raise SQLValidationError("The query result limit exceeds the configured policy.")

    def _validate_sql(self, generated: GeneratedQuery, schema: GenericSchemaContext) -> None:
        expressions = sqlglot.parse(generated.statement, read=generated.dialect)
        if len(expressions) != 1 or not isinstance(expressions[0], exp.Select):
            raise SQLValidationError("Only one read-only SELECT operation is allowed.")
        expression = expressions[0]
        if expression.find(exp.Into):
            raise SQLValidationError("SELECT INTO operations are not allowed.")

        tables = list(expression.find_all(exp.Table))
        discovered_entities = {_identifier(value) for value in schema.entities}
        aliases: dict[str, str] = {}
        observed_entities: set[str] = set()
        for table in tables:
            if table.db or table.catalog:
                raise SQLValidationError("Qualified cross-source table references are not allowed.")
            entity_id = table.name
            if entity_id not in discovered_entities:
                raise SQLValidationError(
                    "SQL references an entity absent from discovered metadata."
                )
            alias = table.alias_or_name
            if alias in aliases:
                raise SQLValidationError("SQL contains duplicate entity aliases.")
            aliases[alias] = entity_id
            observed_entities.add(entity_id)

        expected_entities = set(_entity_ids(generated))
        if observed_entities != expected_entities:
            raise SQLValidationError("SQL entity references do not match the semantic query plan.")

        discovered_fields = {
            (str(value.get("entity_id", "")), _identifier(value)) for value in schema.fields
        }
        output_aliases = {"metric_value"} if generated.plan.metric or generated.plan.aggregation == "count" else set()
        output_aliases.update(f"dimension_{index}" for index, _ in enumerate(generated.plan.dimensions, start=1))
        for column in expression.find_all(exp.Column):
            if column.is_star and generated.plan.aggregation == "count":
                continue
            if not column.table and column.name in output_aliases:
                continue
            column_entity_id = aliases.get(column.table) if column.table else None
            if column_entity_id is None or (column_entity_id, column.name) not in discovered_fields:
                raise SQLValidationError("SQL references a field absent from discovered metadata.")

        allowed_functions = {
            generated.plan.aggregation.upper()
        } if generated.plan.aggregation is not None else set()
        if generated.plan.time_granularity:
            if generated.dialect.casefold() == "mysql":
                allowed_functions.update({"STR_TO_DATE", "CONCAT", "YEAR", "MONTH", "QUARTER", "WEEK", "DATE"})
            elif generated.dialect.casefold() == "sqlite":
                allowed_functions.update({"TIME_TO_STR", "TS_OR_DS_TO_TIMESTAMP", "STRFTIME"})
            else:
                allowed_functions.add("DATE_TRUNC")
        for function in expression.find_all(exp.Func):
            function_name = function.sql_name().upper()  # type: ignore[no-untyped-call]
            if function_name not in allowed_functions:
                raise SQLValidationError(
                    "SQL contains an operation outside the semantic query plan."
                )

        limit_clause = expression.args.get("limit")
        if limit_clause is None or not isinstance(limit_clause, exp.Limit):
            raise SQLValidationError("A bounded result limit is required.")
        limit_value = limit_clause.expression
        if not isinstance(limit_value, exp.Literal) or int(limit_value.this) != generated.limit:
            raise SQLValidationError("SQL result limit does not match the validated query limit.")

        placeholders = {str(node.this) for node in expression.find_all(exp.Placeholder)}
        if placeholders != set(generated.parameters):
            raise SQLValidationError("SQL placeholders do not match the bound parameter set.")


def _identifier(value: Mapping[str, object]) -> str:
    return str(value.get("id") or value.get("name") or "")


def _entity_ids(generated: GeneratedQuery) -> list[str]:
    ids = {generated.plan.base_entity_id}
    for relationship in generated.plan.relationships:
        ids.add(str(relationship.get("table_id", "")))
        ids.add(str(relationship.get("referred_table", "")))
    return sorted(ids)


def _field_ids(generated: GeneratedQuery) -> list[str]:
    references = [*generated.plan.dimensions, *(item.field for item in generated.plan.filters)]
    if generated.plan.metric is not None:
        references.append(generated.plan.metric)
    pairs = {(item.entity_id, item.field_id) for item in references}
    for relationship in generated.plan.relationships:
        source, target, source_fields, target_fields = _relationship_parts(relationship)
        pairs.update((source, field_id) for field_id in source_fields)
        pairs.update((target, field_id) for field_id in target_fields)
    return [f"{entity_id}.{field_id}" for entity_id, field_id in sorted(pairs)]


def _inject_row_filters(
    statement: str,
    dialect: str,
    row_filters: Mapping[str, Mapping[str, object]],
) -> tuple[str, dict[str, object]]:
    expression = sqlglot.parse_one(statement, read=dialect)
    extra_params: dict[str, object] = {}
    param_idx = 0
    for table in expression.find_all(exp.Table):
        entity_id = table.name
        alias = table.alias_or_name
        filters: dict[str, object] = {}
        if "*" in row_filters:
            filters.update(row_filters["*"])
        if entity_id in row_filters:
            filters.update(row_filters[entity_id])
        if not filters:
            continue
        for column_name, value in sorted(filters.items()):
            param_name = f"_rls_{param_idx}"
            param_idx += 1
            extra_params[param_name] = value
            condition = exp.EQ(
                this=exp.Column(this=exp.to_identifier(column_name), table=exp.to_identifier(alias)),
                expression=exp.Placeholder(this=param_name),
            )
            parent_select = table.find_ancestor(exp.Select)
            if parent_select is not None:
                parent_select.where(condition, append=True, copy=False)
    return expression.sql(dialect=dialect), extra_params


def _relationship_parts(
    relationship: Mapping[str, object],
) -> tuple[str, str, list[str], list[str]]:
    source_fields = relationship.get("constrained_columns")
    target_fields = relationship.get("referred_columns")
    return (
        str(relationship.get("table_id", "")),
        str(relationship.get("referred_table", "")),
        [str(value) for value in source_fields] if isinstance(source_fields, list) else [],
        [str(value) for value in target_fields] if isinstance(target_fields, list) else [],
    )
