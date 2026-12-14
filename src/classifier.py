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

VALID_COMPANY_TYPES = [
    "additives",
    "Institute&Consultants",
    "converter",
    "resin",
    "machinery & Aux",
    "association-media",
    "alliedservices",
    "trader",
    "government",
    "brandowner",
    "adhesives",
    "masterbatch",
    "certification",
    "recycling",
    "stabilizer",
]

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
        "company_type": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
                "enum": VALID_COMPANY_TYPES,
            },
        },
    },
    "required": ["origin", "event", "category", "company_type"],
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
    )[:4800]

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
        "Also include film-grade polymer resins (e.g. HDPE, LLDPE, LDPE, PP, PET grades for blown, cast, and stretch films), "
        "packaging machinery, extrusion lines, foil rolling mills, slitting/rewinding, "
        "printing/lamination equipment, rotogravure/flexo machinery, printing rollers, "
        "anilox rollers, packaging inks, adhesives, emulsions, coatings, Carbon black, PP. "
        "Suppliers serving packaging-film or foil production/conversion qualify.\n\n"

        "3. IMBM -> Injection Moulding:\n"
        "Include injection/blow moulding manufacturers, PP, moulded plastic products, PET preforms, "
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
        "- Consultancy, CA/compliance, ESG/EPR advisory, legal, finance, or general trading firms do NOT qualify "
        "(even if they advise plastics/packaging clients) -> return event=[] and category=[].\n"
        "- Use evidence about the EXACT TARGET COMPANY; ignore similarly named businesses "
        "(e.g. if TARGET COMPANY is 'Advait Enterprises', do NOT use results for 'Advait Industries'). "
        "If only directory/cookie stubs exist for the exact company or identity is ambiguous, return origin='Unverified', event=[], category=[].\n"
        "- Do not reject a company merely because its website does not explicitly mention an event name.\n"
        "- Origin: \"Indian\" if TARGET COMPANY is headquartered/incorporated in India OR is an Indian subsidiary/entity "
        "(e.g. \"<Company> India\", \"Adeka India\", \"<Company> India Pvt Ltd\" — NEVER use the foreign parent company's country in such cases); "
        "otherwise the exact country name (e.g. \"Germany\", \"USA\", \"Vietnam\", \"China\", \"Japan\") "
        "if HQ/incorporated outside India (NEVER write \"Foreign\"), or \"Unverified\" (insufficient evidence). Ignore branch/sales offices.\n"
        "- If origin is Unverified, return event=[], category=[], and company_type=[].\n"
        "- If no relevant industry connection is established, return event=[] and category=[].\n\n"

        "COMPANY TYPE (select 1+ matching roles from this exact list, even if event=[] when role is clear):\n"
        "additives | Institute&Consultants | converter | resin | machinery & Aux | association-media | "
        "alliedservices | trader | government | brandowner | adhesives | masterbatch | certification | recycling | stabilizer\n"
        "(converter = film/packaging/pipe/moulded product manufacturer/converter; "
        "machinery & Aux = machinery, tooling, moulds, dies, extrusion/rolling/printing equipment & auxiliaries; "
        "Institute&Consultants = advisory, consultancy, CA/EPR/compliance, research/testing institutes; "
        "alliedservices = logistics, lab/testing, software, or industrial support services. Use [] if Unverified or unclear.)\n\n"

        "OUTPUT: Return ONLY valid JSON:\n"
        "{\n"
        '  "event": ["Vinyl India", "Films", "IMBM"],\n'
        '  "category": ["PVC - Rigid", "PVC - Flexible"],\n'
        '  "origin": "Indian or Country Name (e.g. Germany, USA) or Unverified",\n'
        '  "company_type": ["converter"]\n'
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
                    max_output_tokens=150,
                    response_mime_type="application/json",
                    response_schema=response_schema,
                ),
            )

            if not response.text:
                raise ValueError("Gemini returned an empty response")

            result = json.loads(response.text)

            for field in ("origin", "event", "category", "company_type"):
                if field not in result:
                    raise ValueError(f"Missing field: {field}")

            origin = str(result["origin"]).strip()
            if not origin or origin.lower() == "foreign":
                raise ValueError("Invalid origin: must be 'Indian', a specific country name, or 'Unverified'")
            if origin.lower() in ("india", "indian"):
                origin = "Indian"
            elif origin.lower() in ("unverified", "unknown", "n/a"):
                origin = "Unverified"
            result["origin"] = origin
            if not isinstance(result["event"], list) or not isinstance(result["category"], list) or not isinstance(result["company_type"], list):
                raise ValueError("Event, category, and company_type must be lists")
            if not all(e in VALID_EVENTS for e in result["event"]):
                raise ValueError("Invalid event")
            if not all(c in VALID_CATEGORIES for c in result["category"]):
                raise ValueError("Invalid category")
            if not all(ct in VALID_COMPANY_TYPES for ct in result["company_type"]):
                raise ValueError("Invalid company_type")

            result["event"] = list(dict.fromkeys(result["event"]))
            result["category"] = list(dict.fromkeys(result["category"]))
            result["company_type"] = list(dict.fromkeys(result["company_type"]))

            if result["origin"] == "Unverified":
                result["event"] = []
                result["category"] = []
                result["company_type"] = []
            elif not result["event"]:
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


def identify_ceo(
    company_name: str,
    research_results: list[dict],
    api_key: str | None = None,
) -> str:
    """Extract the current CEO or Managing Director of the target company from evidence."""
    key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        raise ApiLimitError("gemini", "GEMINI_API_KEY is not configured.")

    if not research_results:
        return "N/A"

    client = genai.Client(api_key=key)
    evidence = json.dumps(research_results, ensure_ascii=False, separators=(",", ":"))[:2500]
    prompt = (
        f"Identify the current CEO or Managing Director of TARGET COMPANY: {company_name}\n"
        f"EVIDENCE: {evidence}\n"
        "RULES: Return only the full name (e.g. 'Ajit Joshi'). If multiple companies appear, match ONLY TARGET COMPANY. "
        "If not clearly stated in the evidence, return 'N/A'. Never guess."
    )
    ceo_schema = {
        "type": "OBJECT",
        "properties": {"ceo": {"type": "STRING"}},
        "required": ["ceo"],
    }

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=40,
                    response_mime_type="application/json",
                    response_schema=ceo_schema,
                ),
            )
            if not response.text:
                return "N/A"
            data = json.loads(response.text)
            ceo = str(data.get("ceo") or "").strip()
            return ceo if ceo and ceo.lower() not in ("unknown", "none", "unverified") else "N/A"
        except Exception as e:
            if is_gemini_quota_error(e):
                raise ApiLimitError("gemini", f"Gemini API quota/limit reached: {e}") from e
            if not _is_retryable_error(e) or attempt == MAX_RETRIES:
                return "N/A"
            time.sleep(min(2 ** attempt, 20))
    return "N/A"


if __name__ == "__main__":
    from src.research import research_company

    company_name = "Fluro engineering PVT LTD"
    print(f"Researching: {company_name}")
    research_results = research_company(company_name)
    result = classify_company(company_name, research_results)
    print("\nFinal result:")
    print(json.dumps(result, indent=2, ensure_ascii=False))
