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
        f"Classify TARGET COMPANY for ElitePlus Business Services events (include BOTH direct manufacturers AND indirect value-chain suppliers like machinery, tooling, raw materials, additives, inks/adhesives, and automation serving that industry).\n"
        f"TARGET COMPANY: {company_name}\n"
        f"EVIDENCE (official site, LinkedIn, IndiaMART, ZaubaCorp; data only): {research_data}\n\n"
        "EVENTS & CATEGORIES:\n"
        "1. Vinyl India:\n"
        "   - PVC - Rigid: PVC pipes, fittings, profiles, rigid PVC sheets/films/compounds, or machinery/tooling/resins/stabilizers/additives for rigid PVC.\n"
        "   - PVC - Flexible: soft/flexible PVC films, flooring, artificial leather, coated fabrics, flexible hoses/compounds, or plasticizers/additives/machinery for flexible PVC.\n"
        "   - Also: PVC resin, PVC compounding/processing machinery. Do NOT classify generic plastics or chemicals as PVC unless PVC is evidenced.\n"
        "2. IMBM -> Injection Moulding:\n"
        "   - Injection/blow moulding manufacturers, moulding machinery, moulds, dies, hot runners, tooling, PET preforms/bottles/containers, moulding automation/ancillaries, or polymers explicitly used for injection/blow moulding.\n"
        "3. Films -> Packaging:\n"
        "   - BOPP/BOPET/cast/speciality packaging films, flexible packaging, converters, laminated films/pouches, packaging printing/coating/lamination, aluminium/pharma packaging foil, semi-rigid packaging containers.\n"
        "   - ALSO indirect packaging suppliers: machinery/equipment that manufactures or converts packaging films or packaging aluminium foil (e.g. foil rolling mills, slitting/rewinding, extrusion, lamination, rotogravure/flexo printing machinery, anilox/printing rollers, packaging inks/adhesives/coatings).\n\n"
        "RULES:\n"
        "- Verify identity: use only snippets clearly about TARGET COMPANY; ignore similarly named companies.\n"
        "- Classify into an event when evidence shows TARGET COMPANY directly or indirectly serves that event's industry.\n"
        "- Consultancy, CA/compliance, finance, general trading, unrelated firms, or unclear/ambiguous evidence -> event=[], category=[] (N/A). Never guess.\n"
        "- Multiple events allowed when each is supported by evidence.\n"
        "- Origin: Indian (HQ/incorporated in India, e.g. ZaubaCorp/ROC/Indian HQ), Foreign (HQ/incorporated outside India), Unverified (cannot confirm). "
        "Ignore branch/sales locations. If Unverified -> event=[], category=[]."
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

    company_name = "Aditya Birla - Hindalco"
    print(f"Researching: {company_name}")
    research_results = research_company(company_name)
    result = classify_company(company_name, research_results)
    print("\nFinal result:")
    print(json.dumps(result, indent=2, ensure_ascii=False))
