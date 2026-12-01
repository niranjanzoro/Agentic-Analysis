from collections.abc import Mapping
from typing import Any

from app.agents.sql_generation import SQLGenerationAgent
from app.agents.sql_validation import SQLValidationAgent
from app.agents.visualization_selection import VisualizationSelector
from app.contracts.agents import GenericSchemaContext, SemanticIntent
from app.contracts.query_plan import ValidatedQuery
from app.contracts.query_result import QueryResult
from app.contracts.visualization import AnalyticsResult
from app.services.query_execution import QueryExecutionService


class AnalyticsQueryPipeline:
    """Runs planning, validation, MCP execution, and generic visualization selection."""

    def __init__(
        self,
        generator: SQLGenerationAgent,
        validator: SQLValidationAgent,
        execution: QueryExecutionService,
        visualizer: VisualizationSelector | None = None,
    ) -> None:
        self._generator = generator
        self._validator = validator
        self._execution = execution
        self._visualizer = visualizer or VisualizationSelector()

    async def execute(
        self,
        intent: SemanticIntent,
        schema: GenericSchemaContext,
        principal: Mapping[str, Any],
        *,
        requested_limit: int | None = None,
    ) -> AnalyticsResult:
        plan = await self._generator.create_plan(intent, schema)
        generated = self._generator.generate(
            plan, schema, requested_limit=requested_limit
        )
        validated: ValidatedQuery = await self._validator.validate(
            generated, schema, principal
        )
        result: QueryResult = await self._execution.execute(validated, principal=principal)
        visualization = self._visualizer.select(
            result, intent, plan=plan, schema=schema
        )
        return AnalyticsResult(result=result, visualization=visualization)
