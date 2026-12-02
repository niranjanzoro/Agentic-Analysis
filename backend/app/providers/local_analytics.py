from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.providers.interfaces import LanguageModelProvider


def _extract_payload(prompt: str) -> dict[str, Any]:
    raw = prompt
    if "<untrusted_data" in raw:
        raw = raw.split("<untrusted_data", 1)[1].split(">\n", 1)[1].rsplit("\n</untrusted_data>", 1)[0]
    else:
        raw = prompt[prompt.rfind("\n") + 1 :]
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def _tokens(text: str) -> list[str]:
    return [tok for tok in re.findall(r"[a-z0-9_]+", text.casefold()) if len(tok) > 1]


def _detect_aggregation(question: str) -> str | None:
    q = question.casefold()
    if re.search(r"\b(average|avg|mean)\b", q):
        return "avg"
    if re.search(r"\b(sum|total)\b", q):
        return "sum"
    if re.search(r"\b(max|maximum|highest|largest|most|top)\b", q):
        return "max"
    if re.search(r"\b(min|minimum|lowest|smallest|least)\b", q):
        return "min"
    if re.search(r"\b(count|how many|number of)\b", q):
        return "count"
    if re.search(r"\b(by|per|breakdown|compare|distribution)\b", q):
        return "count"
    return None


def _is_numeric_type(type_str: str) -> bool:
    t = type_str.upper()
    return any(k in t for k in ("INT", "DEC", "NUM", "FLOAT", "DOUBLE", "REAL"))


def _is_id_field(field_id: str) -> bool:
    lowered = field_id.casefold()
    return lowered == "id" or lowered.endswith("_id")


_NUMERIC_INTENT_WORDS = {
    "revenue", "sales", "value", "amount", "worth", "price", "cost",
    "budget", "deal", "deals", "pipeline", "income", "salary", "pay", "total",
}
_TEMPORAL_INTENT_WORDS = {
    "date", "time", "month", "year", "quarter", "week", "recent", "latest", "trend", "timeline",
}
_GREETING_ONLY = {"hi", "hello", "hey", "help", "ping", "test"}
_CATEGORY_INTENT_WORDS = {
    "category", "categories", "group", "groups", "differ", "compare",
    "breakdown", "distribution", "stage", "status", "type", "region", "industry",
}


def _is_temporal_type(type_str: str) -> bool:
    t = type_str.upper()
    return any(k in t for k in ("DATE", "TIME", "TIMESTAMP"))


def _extract_limit(question: str) -> int | None:
    match = re.search(r"\b(?:top|first|last|limit)\s+(\d+)\b", question, re.IGNORECASE)
    if not match:
        return None
    val = int(match.group(1))
    return max(1, min(val, 100))


def _extract_metric_term(message: str, dimensions: Sequence[str]) -> str:
    stop = {
        "show", "list", "get", "give", "me", "all", "what", "is", "are", "the",
        "by", "per", "of", "in", "for", "and", "how", "many", "count", "total",
        "average", "avg", "sum", "top", "with", "from", "display", "view",
        "there", "which", "who", "where", "limit", "first", "last", "most",
        "highest", "lowest", "largest", "smallest",
    }
    for token in _tokens(message):
        if token not in stop and token not in dimensions and not token.isdigit():
            return token
    return "records"


def _extract_dimension_phrases(question: str) -> list[str]:
    dims: list[str] = []
    for match in re.finditer(r"\b(?:by|per|for each|across)\s+([a-z0-9_ ]+?)(?:\s+(?:in|for|where|and|with|order|top|limit)\b|$|[?.!,])", question, re.IGNORECASE):
        phrase = match.group(1).strip()
        if phrase:
            dims.extend(_tokens(phrase)[:2])
    return list(dict.fromkeys(dims))


class LocalDeterministicLanguageModelProvider(LanguageModelProvider):
    """Source-neutral deterministic planner for local development without an external LLM."""

    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str:
        prompt = messages[-1]["content"]
        payload = _extract_payload(prompt)

        if prompt.startswith("Convert the user's analytical request"):
            message = str(payload.get("message", ""))
            agg = _detect_aggregation(message)
            dimensions = _extract_dimension_phrases(message)
            q_tokens = _tokens(message)
            metric = _extract_metric_term(message, dimensions)
            if len(q_tokens) <= 2 and all(t in _GREETING_ONLY for t in q_tokens):
                return json.dumps(
                    {
                        "metric": "records",
                        "dimensions": [],
                        "filters": [],
                        "time_range": None,
                        "aggregation": None,
                        "sort": [],
                        "question": message,
                        "clarification_needed": True,
                        "clarification_question": (
                            "Ask an analytical question about your connected source "
                            "(for example: count records, break down by a category, or rank top items)."
                        ),
                    }
                )
            return json.dumps(
                {
                    "metric": metric,
                    "dimensions": dimensions,
                    "filters": [],
                    "time_range": None,
                    "aggregation": agg,
                    "sort": [],
                    "question": message,
                    "clarification_needed": False,
                    "clarification_question": None,
                }
            )

        if prompt.startswith("Interpret this turn as a structured update"):
            message = str(payload.get("message", ""))
            agg = _detect_aggregation(message)
            dimensions = _extract_dimension_phrases(message)
            metric = _extract_metric_term(message, dimensions)
            limit = _extract_limit(message)
            schema = payload.get("schema_context") or {}
            entities = schema.get("entities", []) if isinstance(schema, dict) else []
            fields = schema.get("fields", []) if isinstance(schema, dict) else []
            q_tokens = set(_tokens(message))
            has_schema_match = False
            for ent in entities:
                eid = str(ent.get("id") or ent.get("name") or "")
                if any(qt == et or qt.rstrip("s") == et.rstrip("s") for qt in q_tokens for et in _tokens(eid)):
                    has_schema_match = True
                    break
            if not has_schema_match:
                for f in fields:
                    fid = str(f.get("id") or f.get("name") or "")
                    if any(qt == ft or qt.rstrip("s") == ft.rstrip("s") for qt in q_tokens for ft in _tokens(fid)):
                        has_schema_match = True
                        break
            if entities and not has_schema_match and agg is None and not (q_tokens & (_NUMERIC_INTENT_WORDS | _TEMPORAL_INTENT_WORDS)):
                entity_names = ", ".join(str(e.get("id") or e.get("name") or "") for e in entities[:6])
                return json.dumps(
                    {
                        "operation": "clarify",
                        "metric": metric,
                        "dimensions": dimensions,
                        "filters": [],
                        "time_range": None,
                        "aggregation": agg,
                        "sort": [],
                        "limit": limit,
                        "question": message,
                        "clarification_question": (
                            f"I could not match your question to a table or column in this source. "
                            f"Available tables: {entity_names}. Try asking about one of them (e.g., count, total, or breakdown)."
                        ),
                    }
                )
            return json.dumps(
                {
                    "operation": "new_query",
                    "metric": metric,
                    "dimensions": dimensions,
                    "filters": [],
                    "time_range": None,
                    "aggregation": agg,
                    "sort": [],
                    "limit": limit,
                    "question": message,
                    "clarification_question": None,
                }
            )

        if prompt.startswith("Select the discovered entities"):
            intent = payload.get("intent", {})
            q_tokens = set(_tokens(str(intent.get("question", ""))))
            entities = payload.get("entities", [])
            scored: list[tuple[int, dict[str, Any]]] = []
            for ent in entities:
                eid = str(ent.get("id") or ent.get("name") or "")
                fields = ent.get("fields", [])
                ent_tokens = set(_tokens(eid))
                # Match singular/plural too (e.g., account vs accounts)
                score = sum(
                    4 for qt in q_tokens for et in ent_tokens
                    if qt == et or qt.rstrip("s") == et.rstrip("s")
                )
                for f in fields:
                    fid = str(f.get("id") or f.get("name") or "")
                    ftype = str(f.get("type") or "")
                    f_tokens = set(_tokens(fid))
                    score += sum(
                        2 for qt in q_tokens for ft in f_tokens
                        if qt == ft or qt.rstrip("s") == ft.rstrip("s")
                    )
                    if (q_tokens & _NUMERIC_INTENT_WORDS) and _is_numeric_type(ftype) and not _is_id_field(fid):
                        score += 2
                    if (q_tokens & _TEMPORAL_INTENT_WORDS) and _is_temporal_type(ftype):
                        score += 2
                scored.append((score, ent))
            scored.sort(key=lambda item: item[0], reverse=True)
            chosen = scored[0][1] if scored else (entities[0] if entities else None)
            relevant_entities = []
            if chosen is not None:
                eid = str(chosen.get("id") or chosen.get("name") or "")
                fids = [
                    str(f.get("id") or f.get("name") or "")
                    for f in chosen.get("fields", [])
                    if f.get("id") or f.get("name")
                ]
                relevant_entities.append(
                    {
                        "entity_id": eid,
                        "reason": "Matched request terms against discovered metadata.",
                        "relevant_field_ids": fids[:15],
                    }
                )
            return json.dumps({"relevant_entities": relevant_entities, "relevant_relationships": []})

        if prompt.startswith("Map the semantic intent"):
            intent = payload.get("intent", {})
            schema = payload.get("schema_context", {})
            question = str(intent.get("question", ""))
            q_tokens = set(_tokens(question))
            entities = schema.get("entities", [])
            fields = schema.get("fields", [])

            best_entity = ""
            best_score = -1
            for ent in entities:
                eid = str(ent.get("id") or ent.get("name") or "")
                ent_tokens = set(_tokens(eid))
                score = sum(
                    5 for qt in q_tokens for et in ent_tokens
                    if qt == et or qt.rstrip("s") == et.rstrip("s")
                )
                ent_fields = [f for f in fields if str(f.get("entity_id")) == eid]
                for f in ent_fields:
                    fid = str(f.get("id") or f.get("name") or "")
                    ftype = str(f.get("type") or "")
                    f_tokens = set(_tokens(fid))
                    score += sum(
                        2 for qt in q_tokens for ft in f_tokens
                        if qt == ft or qt.rstrip("s") == ft.rstrip("s")
                    )
                    if (q_tokens & _NUMERIC_INTENT_WORDS) and _is_numeric_type(ftype) and not _is_id_field(fid):
                        score += 2
                    if (q_tokens & _TEMPORAL_INTENT_WORDS) and _is_temporal_type(ftype):
                        score += 2
                if score > best_score:
                    best_score = score
                    best_entity = eid
            if not best_entity and entities:
                best_entity = str(entities[0].get("id") or entities[0].get("name") or "")

            entity_fields = [f for f in fields if str(f.get("entity_id")) == best_entity]
            agg = intent.get("aggregation")
            agg_str = str(agg).lower() if agg else None
            numeric_fields = [f for f in entity_fields if _is_numeric_type(str(f.get("type", "")))]
            non_id_numeric = [f for f in numeric_fields if not _is_id_field(str(f.get("id", "")))]
            non_numeric = [f for f in entity_fields if not _is_numeric_type(str(f.get("type", "")))]

            metric_field = None
            if agg_str in {"sum", "avg", "min", "max"}:
                candidates = non_id_numeric or numeric_fields or entity_fields
                if candidates:
                    metric_field = max(
                        candidates,
                        key=lambda f: sum(
                            1 for t in _tokens(str(f.get("id", ""))) if t in q_tokens
                        ),
                    )
            elif agg_str == "count":
                metric_field = None  # COUNT(*) AS metric_value
            else:
                # Non-aggregated listing: pick primary numeric measure or first non-ID field
                candidates = non_id_numeric or non_numeric or entity_fields
                if candidates:
                    metric_field = max(
                        candidates,
                        key=lambda f: sum(
                            1 for t in _tokens(str(f.get("id", ""))) if t in q_tokens
                        ),
                    )

            metric_ref = (
                {"entity_id": best_entity, "field_id": str(metric_field.get("id"))}
                if metric_field is not None
                else None
            )

            dimensions: list[dict[str, str]] = []
            used_fields = {metric_ref["field_id"]} if metric_ref else set()
            for dim in intent.get("dimensions") or []:
                dim_tokens = set(_tokens(str(dim)))
                matched = max(
                    entity_fields,
                    key=lambda f: sum(
                        1 for t in _tokens(str(f.get("id", ""))) if t in dim_tokens
                    ),
                    default=None,
                )
                if matched is not None and sum(1 for t in _tokens(str(matched.get("id", ""))) if t in dim_tokens) > 0:
                    fid = str(matched.get("id"))
                    if fid not in used_fields:
                        dimensions.append({"entity_id": best_entity, "field_id": fid})
                        used_fields.add(fid)

            if not dimensions and (q_tokens & _TEMPORAL_INTENT_WORDS):
                temporal_fields = [f for f in entity_fields if _is_temporal_type(str(f.get("type", "")))]
                if temporal_fields:
                    tfid = str(temporal_fields[0].get("id"))
                    if tfid not in used_fields:
                        dimensions.append({"entity_id": best_entity, "field_id": tfid})
                        used_fields.add(tfid)
                    if agg_str is None:
                        agg_str = "sum" if non_id_numeric else "count"
                        if agg_str == "count":
                            metric_ref = None
                        elif non_id_numeric and metric_ref is None:
                            metric_ref = {"entity_id": best_entity, "field_id": str(non_id_numeric[0].get("id"))}
            elif not dimensions and (q_tokens & _CATEGORY_INTENT_WORDS):
                cat_fields = [
                    f for f in non_numeric
                    if not _is_id_field(str(f.get("id", ""))) and not _is_temporal_type(str(f.get("type", "")))
                ]
                if cat_fields:
                    cfid = str(cat_fields[0].get("id"))
                    dimensions.append({"entity_id": best_entity, "field_id": cfid})
                    used_fields.add(cfid)
                    if agg_str is None:
                        agg_str = "count"
                        metric_ref = None
            elif not dimensions and agg_str is None:
                # For listing queries ("show accounts", "list opportunities"), include up to 4 descriptive columns
                for f in non_numeric + non_id_numeric:
                    fid = str(f.get("id"))
                    if fid not in used_fields and not _is_id_field(fid):
                        dimensions.append({"entity_id": best_entity, "field_id": fid})
                        used_fields.add(fid)
                    if len(dimensions) >= 4:
                        break

            sort_spec: list[dict[str, Any]] = []
            if metric_ref is not None and any(w in q_tokens for w in ("top", "highest", "largest", "most", "best")):
                sort_spec = [{"field": metric_ref, "direction": "desc"}]
            elif metric_ref is not None and any(w in q_tokens for w in ("lowest", "smallest", "least")):
                sort_spec = [{"field": metric_ref, "direction": "asc"}]

            return json.dumps(
                {
                    "base_entity_id": best_entity,
                    "metric": metric_ref,
                    "metric_label": intent.get("metric"),
                    "dimensions": dimensions,
                    "filters": [],
                    "aggregation": agg_str,
                    "time_granularity": None,
                    "sort": sort_spec,
                    "relationships": [],
                }
            )

        return json.dumps({"factor_rank": None, "next_step": "collect_more_observations"})
