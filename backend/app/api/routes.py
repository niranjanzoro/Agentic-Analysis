from collections.abc import Awaitable, Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.adapters.mcp_client import MCPAccessError
from app.agents.sql_validation import (
    SQLValidationError,
    _inject_row_filters,
    validate_read_only_sql_ast,
)
from app.contracts.health import HealthResponse
from app.contracts.query import ReadQueryRequest, SpeechSynthesisRequest, TextRequest
from app.contracts.security import Resource, User
from app.dependencies import (
    enforce_concurrency_limit,
    get_authorization_service,
    get_current_user,
    get_health_service,
    get_mcp_data_service,
    get_user_request_service,
)
from app.security import PolicyAuthorizationService
from app.services.health import HealthService
from app.services.mcp_data import MCPDataService
from app.services.sensitive_data import redact_rows
from app.services.voice import UserRequestResponse, UserRequestService, VoiceServiceError

router = APIRouter()
data_router = APIRouter(prefix="/data", tags=["discovered data"])


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(service: HealthService = Depends(get_health_service)) -> HealthResponse:
    return service.get_status()


@router.get("/ready", tags=["system"])
def readiness(
    request: Request,
    response: Response,
    service: HealthService = Depends(get_health_service),
) -> Mapping[str, Any]:
    ready, payload = service.get_readiness(request.app.state)
    if not ready:
        response.status_code = 503
    return payload


@data_router.get("/{server_id}/applications")
async def applications(
    server_id: str,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization,
        user,
        "data.discover_applications",
        Resource(
            resource_type="server",
            resource_id=server_id,
            tenant_id=user.tenant_id,
            server_id=server_id,
        ),
    )
    return await _invoke(service.applications(server_id, principal=user.model_dump(mode="json")))


@data_router.get("/{server_id}/applications/{application_id}/capabilities")
async def capabilities(
    server_id: str,
    application_id: str,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization, user, "data.read_metadata", _application_resource(server_id, application_id)
    )
    return await _invoke(
        service.capabilities(server_id, application_id, principal=user.model_dump(mode="json"))
    )


@data_router.get("/{server_id}/applications/{application_id}/schema")
async def schema(
    server_id: str,
    application_id: str,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization, user, "data.read_metadata", _application_resource(server_id, application_id)
    )
    principal_dict = user.model_dump(mode="json")
    raw = await _invoke(service.schema(server_id, application_id, principal=principal_dict))
    return await _filter_schema_response(
        raw, authorization, principal_dict, user.tenant_id, server_id, application_id
    )


@data_router.get("/{server_id}/applications/{application_id}/tables/{table_id}")
async def table_metadata(
    server_id: str,
    application_id: str,
    table_id: str,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization,
        user,
        "data.read_metadata",
        _application_resource(
            server_id, application_id, table_id, entity_ids=[table_id]
        ),
    )
    return await _invoke(
        service.table(server_id, application_id, table_id, principal=user.model_dump(mode="json"))
    )


@data_router.get("/{server_id}/applications/{application_id}/tables/{table_id}/columns")
async def column_metadata(
    server_id: str,
    application_id: str,
    table_id: str,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization,
        user,
        "data.read_metadata",
        _application_resource(
            server_id, application_id, table_id, entity_ids=[table_id]
        ),
    )
    principal_dict = user.model_dump(mode="json")
    raw = await _invoke(service.columns(server_id, application_id, table_id, principal=principal_dict))
    return await _filter_columns_response(
        raw, authorization, principal_dict, user.tenant_id, server_id, application_id, table_id
    )


@data_router.get("/{server_id}/applications/{application_id}/relationships")
async def relationship_metadata(
    server_id: str,
    application_id: str,
    table_id: str | None = None,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization,
        user,
        "data.read_metadata",
        _application_resource(
            server_id,
            application_id,
            table_id,
            entity_ids=[table_id] if table_id else None,
        ),
    )
    return await _invoke(
        service.relationships(
            server_id, application_id, table_id, principal=user.model_dump(mode="json")
        )
    )


@data_router.post("/{server_id}/applications/{application_id}/query")
async def read_query(
    server_id: str,
    application_id: str,
    request: ReadQueryRequest,
    user: User = Depends(get_current_user),
    _concurrency: None = Depends(enforce_concurrency_limit),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: MCPDataService = Depends(get_mcp_data_service),
) -> Mapping[str, Any]:
    dialect = "mysql"
    try:
        _expr, entity_ids, field_ids = validate_read_only_sql_ast(request.statement, dialect)
    except SQLValidationError as error:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_query", "message": str(error)},
        ) from error
    principal_dict = user.model_dump(mode="json")
    resource = Resource(
        resource_type="application",
        resource_id=application_id,
        tenant_id=user.tenant_id,
        server_id=server_id,
        application_id=application_id,
        entity_ids=entity_ids,
        field_ids=field_ids,
        attributes={"operation": "read"},
    )
    decision = await authorization.evaluate(
        principal_dict, "data.execute_query", resource.model_dump(mode="json")
    )
    if not decision.permitted:
        raise HTTPException(
            status_code=403,
            detail={"code": "access_denied", "message": "The policy denied this action."},
        )
    statement = request.statement
    parameters = dict(request.parameters)
    if decision.row_filters:
        statement, extra_params = _inject_row_filters(statement, dialect, decision.row_filters)
        parameters.update(extra_params)
    raw_result = await _invoke(
        service.query(
            server_id,
            application_id,
            statement,
            parameters,
            request.limit,
            principal=principal_dict,
        )
    )
    if isinstance(raw_result, Mapping) and isinstance(raw_result.get("rows"), list):
        return {**dict(raw_result), "rows": redact_rows(list(raw_result["rows"]))}
    return raw_result


@router.post("/requests", response_model=UserRequestResponse, tags=["analytics requests"])
async def typed_request(
    request: TextRequest,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: UserRequestService = Depends(get_user_request_service),
) -> UserRequestResponse:
    try:
        await _require_access(
            authorization,
            user,
            "analytics.submit_request",
            Resource(
                resource_type="analytics_request",
                resource_id="text",
                tenant_id=user.tenant_id,
            ),
        )
        return await service.submit_text(request, user.model_dump(mode="json"))
    except VoiceServiceError as error:
        raise _voice_http_error(error) from error


@router.post("/voice/requests", tags=["voice"])
async def voice_request(
    request: Request,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: UserRequestService = Depends(get_user_request_service),
) -> Mapping[str, Any]:
    await _require_access(
        authorization,
        user,
        "analytics.submit_request",
        Resource(
            resource_type="analytics_request",
            resource_id="voice",
            tenant_id=user.tenant_id,
        ),
    )
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if not content_type.startswith("audio/"):
        raise HTTPException(
            status_code=415,
            detail={"code": "unsupported_media_type", "message": "Send an audio/* request body."},
        )
    audio = bytearray()
    async for chunk in request.stream():
        audio.extend(chunk)
        if len(audio) > service.max_audio_bytes:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "audio_too_large",
                    "message": "Audio input exceeds its size limit.",
                },
            )
    try:
        request_context = TextRequest(
            text="voice request",
            server_id=request.headers.get("x-mcp-server-id"),
            application_id=request.headers.get("x-application-id"),
            conversation_id=request.headers.get("x-conversation-id"),
        )
        transcript, result = await service.submit_audio(
            bytes(audio), request_context, user.model_dump(mode="json")
        )
        return {"transcription": transcript, "result": result}
    except VoiceServiceError as error:
        raise _voice_http_error(error) from error


@router.post("/voice/synthesize", tags=["voice"])
async def synthesize_speech(
    request: SpeechSynthesisRequest,
    user: User = Depends(get_current_user),
    authorization: PolicyAuthorizationService = Depends(get_authorization_service),
    service: UserRequestService = Depends(get_user_request_service),
) -> Response:
    try:
        await _require_access(
            authorization,
            user,
            "speech.synthesize",
            Resource(
                resource_type="speech_output",
                resource_id="synthesis",
                tenant_id=user.tenant_id,
            ),
        )
        audio = await service.synthesize(request.text)
    except VoiceServiceError as error:
        raise _voice_http_error(error) from error
    return Response(content=audio, media_type=service.output_media_type)


async def _invoke(operation: Awaitable[Mapping[str, Any]]) -> Mapping[str, Any]:
    try:
        return await operation
    except MCPAccessError as error:
        if error.code in {
            "unknown_server",
            "unknown_capability",
            "unknown_application",
            "unknown_object",
        }:
            status = 404
        elif error.code == "mcp_timeout":
            status = 504
        elif error.code == "mcp_unavailable":
            status = 502
        elif error.code == "result_size_limit":
            status = 413
        else:
            status = 422
        raise HTTPException(
            status_code=status, detail={"code": error.code, "message": error.message}
        ) from error


def _voice_http_error(error: VoiceServiceError) -> HTTPException:
    statuses = {
        "empty_request": 422,
        "empty_audio": 422,
        "empty_transcription": 422,
        "source_required": 422,
        "conversation_not_found": 404,
        "request_too_large": 413,
        "audio_too_large": 413,
        "request_timeout": 504,
        "speech_timeout": 504,
        "speech_unavailable": 503,
    }
    return HTTPException(
        status_code=statuses.get(error.code, 502),
        detail={"code": error.code, "message": error.message},
    )


async def _require_access(
    authorization: PolicyAuthorizationService,
    user: User,
    action: str,
    resource: Resource,
) -> None:
    effective_resource = (
        resource
        if resource.tenant_id == user.tenant_id
        else resource.model_copy(update={"tenant_id": user.tenant_id})
    )
    permitted = await authorization.authorize(
        user.model_dump(mode="json"), action, effective_resource.model_dump(mode="json")
    )
    if not permitted:
        raise HTTPException(
            status_code=403,
            detail={"code": "access_denied", "message": "The policy denied this action."},
        )


def _application_resource(
    server_id: str,
    application_id: str,
    table_id: str | None = None,
    *,
    entity_ids: list[str] | None = None,
    attributes: Mapping[str, str] | None = None,
) -> Resource:
    resource_attributes = dict(attributes or {})
    if table_id is not None:
        resource_attributes["table_id"] = table_id
    return Resource(
        resource_type="application",
        resource_id=application_id,
        server_id=server_id,
        application_id=application_id,
        entity_ids=list(entity_ids or []),
        attributes=resource_attributes,
    )


async def _filter_schema_response(
    raw: Mapping[str, Any],
    authorization: PolicyAuthorizationService,
    principal: Mapping[str, Any],
    tenant_id: str,
    server_id: str,
    application_id: str,
) -> Mapping[str, Any]:
    result = dict(raw)
    for key in ("objects", "entities", "tables"):
        items = result.get(key)
        if not isinstance(items, list):
            continue
        filtered_items = []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            table_id = str(item.get("id") or item.get("name") or "")
            if not table_id:
                continue
            res = Resource(
                resource_type="application",
                resource_id=application_id,
                tenant_id=tenant_id,
                server_id=server_id,
                application_id=application_id,
                entity_ids=[table_id],
            )
            if await authorization.authorize(principal, "data.read_metadata", res.model_dump(mode="json")):
                item_copy = dict(item)
                if isinstance(item_copy.get("columns"), list):
                    col_resp = await _filter_columns_response(
                        {"columns": item_copy["columns"]},
                        authorization,
                        principal,
                        tenant_id,
                        server_id,
                        application_id,
                        table_id,
                    )
                    item_copy["columns"] = col_resp["columns"]
                filtered_items.append(item_copy)
        result[key] = filtered_items
    return result


async def _filter_columns_response(
    raw: Mapping[str, Any],
    authorization: PolicyAuthorizationService,
    principal: Mapping[str, Any],
    tenant_id: str,
    server_id: str,
    application_id: str,
    table_id: str,
) -> Mapping[str, Any]:
    result = dict(raw)
    for key in ("columns", "fields"):
        cols = result.get(key)
        if not isinstance(cols, list):
            continue
        filtered_cols = []
        for col in cols:
            if not isinstance(col, Mapping):
                continue
            col_id = str(col.get("id") or col.get("name") or "")
            if not col_id:
                continue
            res = Resource(
                resource_type="application",
                resource_id=application_id,
                tenant_id=tenant_id,
                server_id=server_id,
                application_id=application_id,
                entity_ids=[table_id],
                field_ids=[f"{table_id}.{col_id}"],
            )
            if await authorization.authorize(principal, "data.read_metadata", res.model_dump(mode="json")):
                filtered_cols.append(col)
        result[key] = filtered_cols
    return result


router.include_router(data_router)
