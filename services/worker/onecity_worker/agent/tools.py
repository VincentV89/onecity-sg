"""Tool specifications exposed to the model (specs/07). No shell, HTTP, file, arbitrary SQL endpoint or scorer."""

from __future__ import annotations

from typing import Any

FINISH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "status",
        "summary",
        "metrics",
        "citations",
        "assumptions",
        "limitations",
        "discovered_table_ids",
        "query_ids",
    ],
    "properties": {
        "status": {"type": "string", "enum": ["answered", "abstained", "partial"]},
        "summary": {"type": "string", "description": "Headline answer and short explanation."},
        "metrics": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["label", "value", "unit", "period", "query_id"],
                "properties": {
                    "label": {"type": "string"},
                    "value": {
                        "type": ["number", "string", "null"],
                        "description": "Copied exactly from a returned query row.",
                    },
                    "unit": {"type": "string"},
                    "period": {"type": "string"},
                    "query_id": {"type": "string"},
                },
            },
        },
        "table": {
            "type": ["object", "null"],
            "properties": {
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array"}},
                "query_id": {"type": "string"},
            },
        },
        "chart": {
            "type": ["object", "null"],
            "properties": {
                "kind": {"type": "string", "enum": ["bar", "line"]},
                "dimension": {"type": "string"},
                "measure": {"type": "string"},
            },
        },
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["source_id", "uri", "title"],
                "properties": {
                    "source_id": {"type": "string"},
                    "uri": {"type": "string"},
                    "title": {"type": "string"},
                    "query_id": {"type": ["string", "null"]},
                },
            },
        },
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "discovered_table_ids": {"type": "array", "items": {"type": "string"}},
        "query_ids": {"type": "array", "items": {"type": "string"}},
        "suggested_alternative": {"type": ["string", "null"]},
    },
}


def tool_specs() -> list[dict[str, Any]]:
    return [
        {
            "toolSpec": {
                "name": "discover",
                "description": "Search the frozen release documentation and catalog for relevant tables, columns, "
                "definitions and relationships. Returns ranked evidence records with source_id.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "required": ["query"],
                        "properties": {"query": {"type": "string", "maxLength": 500}},
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "describe_table",
                "description": "Return column names and types for one release table.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "required": ["table_id"],
                        "properties": {"table_id": {"type": "string"}},
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "query",
                "description": "Execute one read-only SELECT against the frozen release on the run's configured "
                "engine. Returns query_id, engine, columns, rows (max 1000), truncation and stats.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "required": ["sql", "purpose"],
                        "properties": {
                            "sql": {"type": "string"},
                            "parameters": {"type": "object", "additionalProperties": {"type": "string"}},
                            "purpose": {
                                "type": "string",
                                "maxLength": 300,
                                "description": "One-sentence plan summary shown to the user.",
                            },
                        },
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "finish",
                "description": "Return the final structured answer. Call exactly once.",
                "inputSchema": {"json": FINISH_SCHEMA},
            }
        },
    ]
