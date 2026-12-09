import os
import json
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

from src.research import ApiLimitError

load_dotenv()

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

MAX_RETRIES = 5

VALID_EVENTS = ["Vinyl India", "IMBM", "Films"]

VALID_CATEGORIES = [
    "PVC - Rigid",
    "PVC - Flexible",
    "Injection Moulding",
    "Packaging",
]

VALID_ORIGINS = ["Indian", "Foreign", "Unverified"]

EVENT_CATEGORY_MAP = {
    "Vinyl India": ["PVC - Rigid", "PVC - Flexible"],
    "IMBM": ["Injection Moulding"],
    "Films": ["Packaging"],
}

response_schema = {
    "type": "OBJECT",
    "properties": {
        "origin": {
            "type": "STRING",
            "enum": VALID_ORIGINS,
        },
        "event": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
                "enum": VALID_EVENTS,
            },
        },
        "category": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
                "enum": VALID_CATEGORIES,
            },
        },
    },
    "required": ["origin", "event", "category"],
}


def is_gemini_quota_error(error: Exception) -> bool:
    message = str(error).lower()
    return any(
        term in message
        for term in [
            "resource_exhausted",
            "quota exhausted",
            "quota exceeded",
            "per day",
            "generate_content_free_tier_requests",
            "429",
            "api_key_invalid",
            "api key not valid",
        ]
    )


def _is_retryable_error(error: Exception) -> bool:
    error_text = str(error).lower()
    return any(
        term in error_text
        for term in [
            "500",
            "502",
            "503",
            "504",
            "unavailable",
            "high demand",
            "overloaded",
            "deadline",
            "timeout",
            "temporarily",
            "connection",
            "reset",
        ]
    )


def classify_company(
    company_name: str,
    research_results: list[dict],
    api_key: str | None = None,
) -> dict:
    """Classify a company's origin, events, and categories from research evidence."""
    key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        raise ApiLimitError("gemini", "GEMINI_API_KEY is not configured.")

    client = genai.Client(api_key=key)

    # Compact JSON without whitespace, capped to keep input tokens low
    research_data = json.dumps(
        research_results,
        ensure_ascii=False,
        separators=(",", ":"),
    )[:3500]

    prompt = (
        f"Classify the TARGET COMPANY for ElitePlus Business Services events.\n"
        f"COMPANY: {company_name}\n"
        f"EVIDENCE: {research_data}\n\n"

        "TASK: Identify the company's actual products/services and match them to one or more industries. "
        "Include BOTH manufacturers and value-chain suppliers (machinery, equipment, tooling, moulds, "
        "raw materials, resins, additives, chemicals, inks, adhesives, automation and ancillaries).\n\n"

        "EVENT MAPPING:\n"

        "1. Vinyl India -> PVC:\n"
        "Include PVC pipes, fittings, profiles, sheets, films, flooring, artificial leather, "
        "coated fabrics, hoses, PVC compounds, PVC resin, stabilizers, plasticizers and additives. "
        "Also include PVC processing/extrusion machinery, moulds, tooling and equipment. "
        "Distinguish PVC-Rigid and PVC-Flexible based on application. "
        "If both are evidenced, return both. PVC-specific suppliers qualify even without manufacturing PVC products. "
        "Never assume generic plastic or chemical products are PVC.\n\n"

        "2. Films -> Packaging:\n"
        "Include BOPP, BOPET, CPP, cast and speciality packaging films; flexible packaging; "
        "laminates, pouches, converters, packaging printing, coating and lamination; "
        "aluminium/pharma packaging foil and semi-rigid packaging containers. "
        "Also include packaging machinery, extrusion lines, foil rolling mills, slitting/rewinding, "
        "printing/lamination equipment, rotogravure/flexo machinery, printing rollers, "
        "anilox rollers, packaging inks, adhesives and coatings. "
        "Suppliers serving packaging-film or foil production/conversion qualify.\n\n"

        "3. IMBM -> Injection Moulding:\n"
        "Include injection/blow moulding manufacturers, moulded plastic products, PET preforms, "
        "bottles and containers; injection/blow moulding machines, moulds, dies, hot runners, "
        "tooling, automation and ancillaries. Include polymers and additives explicitly marketed "
        "for injection/blow moulding. Do not assume generic plastic suppliers serve this industry.\n\n"

        "CLASSIFICATION RULES:\n"
        "- Match by actual product, application or customer industry, not just company name.\n"
        "- Direct manufacturers AND indirect industry suppliers are equally eligible.\n"
        "- Recognize synonyms, technical terminology and related manufacturing processes.\n"
        "- A company can qualify for multiple events/categories when independently supported.\n"
        "- Do not require the company to manufacture the final PVC, film or moulded product.\n"
        "- Do not classify generic engineering, machinery, chemicals or trading companies "
        "unless their products/applications connect to a target industry.\n"
        "- Use evidence about the exact company; ignore similarly named businesses.\n"
        "- Do not reject a company merely because its website does not explicitly mention an event name.\n"
        "- Origin: Indian (Indian HQ/incorporation), Foreign (foreign HQ/incorporation), "
        "Unverified (insufficient evidence). Ignore branch/sales offices.\n"
        "- If origin is Unverified, return event=[] and category=[].\n"
        "- If no relevant industry connection is established, return event=[] and category=[].\n\n"

        "OUTPUT: Return ONLY valid JSON:\n"
        "{\n"
        '  "event": ["Vinyl India", "Films", "IMBM"],\n'
        '  "category": ["PVC - Rigid", "PVC - Flexible"],\n'
        '  "origin": "Indian/Foreign/Unverified",\n'
        '  "confidence": "High/Medium/Low",\n'
        '  "products": "Brief description of relevant products/services",\n'
        '  "reason": "Brief evidence-based explanation"\n'
        "}\n"
        "Category mapping: Vinyl India = PVC-Rigid/PVC-Flexible; "
        "Films = Packaging; IMBM = Injection Moulding. "
        "For Films and IMBM, use category [\"Packaging\"] and [\"Injection Moulding\"] respectively. "
        "Use [] when no event qualifies."
    )
    
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    max_output_tokens=120,
                    response_mime_type="application/json",
                    response_schema=response_schema,
                ),
            )

            if not response.text:
                raise ValueError("Gemini returned an empty response")

            result = json.loads(response.text)

            for field in ("origin", "event", "category"):
                if field not in result:
                    raise ValueError(f"Missing field: {field}")

            if result["origin"] not in VALID_ORIGINS:
                raise ValueError("Invalid origin")
            if not isinstance(result["event"], list) or not isinstance(result["category"], list):
                raise ValueError("Event and category must be lists")
            if not all(e in VALID_EVENTS for e in result["event"]):
                raise ValueError("Invalid event")
            if not all(c in VALID_CATEGORIES for c in result["category"]):
                raise ValueError("Invalid category")

            result["event"] = list(dict.fromkeys(result["event"]))
            result["category"] = list(dict.fromkeys(result["category"]))

            if result["origin"] == "Unverified" or not result["event"]:
                result["event"] = []
                result["category"] = []

            allowed_categories = set()
            for event in result["event"]:
                allowed_categories.update(EVENT_CATEGORY_MAP[event])

            if not set(result["category"]).issubset(allowed_categories):
                raise ValueError("Category does not match selected event")

            for event in result["event"]:
                if not set(EVENT_CATEGORY_MAP[event]).intersection(result["category"]):
                    raise ValueError(f"Missing category for {event}")

            return result

        except Exception as e:
            if is_gemini_quota_error(e):
                raise ApiLimitError(
                    "gemini",
                    f"Gemini API quota/limit reached: {e}",
                ) from e

            if not _is_retryable_error(e) or attempt == MAX_RETRIES:
                raise

            wait_time = min(2 ** attempt, 20)
            print(
                f"[{company_name}] Attempt {attempt}/{MAX_RETRIES} failed ({e}). "
                f"Retrying in {wait_time}s..."
            )
            time.sleep(wait_time)

    raise RuntimeError(f"Classification failed: {company_name}")


if __name__ == "__main__":
    from src.research import research_company

    company_name = "Stavian"
    print(f"Researching: {company_name}")
    research_results = research_company(company_name)
    result = classify_company(company_name, research_results)
    print("\nFinal result:")
    print(json.dumps(result, indent=2, ensure_ascii=False))
