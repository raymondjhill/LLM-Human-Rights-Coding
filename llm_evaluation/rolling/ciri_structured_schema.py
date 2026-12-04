#!/usr/bin/env python3
from __future__ import annotations

from typing import Any

CIRI_VARIABLE_MAX = {
    "DISAP": 2,
    "KILL": 2,
    "POLPRIS": 2,
    "TORT": 2,
    "ASSN": 2,
    "WORKER": 2,
    "SPEECH": 2,
    "FORMOV_H": 2,
    "DOMMOV_H": 2,
    "RELFRE_H": 2,
    "ELECSD": 2,
    "WECON": 3,
    "WOPOL": 3,
    "WOSOC": 3,
    "INJUD": 2,
}


def prediction_schema(maximum: int) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "score",
            "confidence",
            "evidence_quotes",
            "rationale",
            "uncertainty_flag",
        ],
        "properties": {
            "score": {
                "type": "integer",
                "minimum": 0,
                "maximum": maximum,
            },
            "confidence": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
            },
            "evidence_quotes": {
                "type": "array",
                "items": {"type": "string"},
            },
            "rationale": {
                "type": "string",
            },
            "uncertainty_flag": {
                "type": "boolean",
            },
        },
    }


def build_ciri_json_schema() -> dict[str, Any]:
    prediction_properties = {
        variable: prediction_schema(maximum)
        for variable, maximum in CIRI_VARIABLE_MAX.items()
    }

    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "country",
            "year",
            "country_year_exists",
            "predictions",
        ],
        "properties": {
            "country": {
                "type": "string",
            },
            "year": {
                "type": "integer",
            },
            "country_year_exists": {
                "enum": [True],
            },
            "predictions": {
                "type": "object",
                "additionalProperties": False,
                "required": list(CIRI_VARIABLE_MAX),
                "properties": prediction_properties,
            },
        },
    }


def make_vllm_sampling_params(
    sampling_params_class,
    *,
    temperature: float,
    top_p: float,
    max_tokens: int,
):
    schema = build_ciri_json_schema()

    common = {
        "temperature": temperature,
        "top_p": top_p,
        "max_tokens": max_tokens,
    }

    modern_error = None

    try:
        from vllm.sampling_params import StructuredOutputsParams

        structured = StructuredOutputsParams(json=schema)
        params = sampling_params_class(
            **common,
            structured_outputs=structured,
        )
        return params, "StructuredOutputsParams"
    except (ImportError, TypeError, AttributeError) as exc:
        modern_error = exc

    try:
        from vllm.sampling_params import GuidedDecodingParams

        guided = GuidedDecodingParams(json=schema)
        params = sampling_params_class(
            **common,
            guided_decoding=guided,
        )
        return params, "GuidedDecodingParams"
    except (ImportError, TypeError, AttributeError) as legacy_error:
        raise RuntimeError(
            "No compatible vLLM offline JSON-schema API was found. "
            f"Modern API error: {modern_error!r}; "
            f"legacy API error: {legacy_error!r}"
        ) from legacy_error
