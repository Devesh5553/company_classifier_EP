
import os
import re
from urllib.parse import urlparse

from dotenv import load_dotenv
from tavily import TavilyClient

load_dotenv()

class ApiLimitError(RuntimeError):
    """Raised when Tavily reaches its API quota or rate limit."""

    def __init__(self, provider: str, message: str):
        super().__init__(message)
        self.provider = provider

# --------------------------------------------------
# Configuration
# --------------------------------------------------

MAX_RESULTS = 6
CONTENT_LIMIT = 550
FINAL_RESULTS = 8

# Specific product and application terms are more useful
# than generic descriptions such as "industrial solutions".

PRODUCT_TERMS = [

    "pvc", "polyvinyl chloride", "cling film", "stretch film",
    "bopp", "bopet", "cpp", "flexible packaging",
    "lamination", "packaging film", "packaging foil",
    "injection moulding", "injection molding", "blow moulding",
    "blow molding", "pet preform", "hot runner",
    "extrusion", "extruder", "mould", "mold",
    "plasticizer", "stabilizer", "polymer resin",
    "printing ink", "adhesive", "emulsion", "anilox roller",
    "slitting", "rewinding", "rotogravure",
    "flexographic", "foil rolling",
    "hdpe", "lldpe", "ldpe", "polyethylene", "polypropylene",
    "blown film", "cast film"
]

INDUSTRIAL_TERMS = [
    "manufacturing", "manufacturer", "machinery",
    "equipment", "plastics", "plastic", "polymers",
    "chemicals", "petrochemicals", "packaging",
    "films", "converting", "industrial"
]


# --------------------------------------------------
# API error handling
# --------------------------------------------------

def _is_tavily_limit_error(error: Exception) -> bool:
    msg = str(error).lower()

    return any(term in msg for term in [
        "429", "rate limit", "usage limit", "quota",
        "limit exceeded", "insufficient", "credits",
        "exceeded your", "plan limit", "432", "433",
        "unauthorized", "invalid api key"
    ])

# --------------------------------------------------
# Text utilities
# --------------------------------------------------

def _normalize(text: str) -> str:
    text = (text or "").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()

def _compact_text(text: str, limit: int = CONTENT_LIMIT) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return cleaned[:limit]

def _company_tokens(company_name: str) -> list[str]:
    ignored = {
        "private", "limited", "ltd", "pvt", "inc",
        "llc", "llp", "company", "corporation",
        "corporate", "group", "the"
    }

    return [
        token for token in _normalize(company_name).split()
        if token not in ignored and len(token) > 1
    ]

# --------------------------------------------------
# Relevance scoring
# --------------------------------------------------

def _relevance_score(
    item: dict,
    company_name: str
) -> int:

    title = _normalize(item.get("title", ""))
    url = _normalize(item.get("url", ""))
    content = _normalize(item.get("content", ""))

    combined = f"{title} {url} {content}"

    score = 0

    tokens = _company_tokens(company_name)

    # Company identity matching
    if tokens:
        matched = sum(
            1 for token in tokens
            if token in combined
        )
        score += matched * 4

        if all(token in combined for token in tokens):
            score += 5

    # Exact company name in title or content
    normalized_name = _normalize(company_name)

    if normalized_name:
        if normalized_name in title:
            score += 12
        elif normalized_name in content:
            score += 8
        elif len(tokens) > 1 and not all(t in title for t in tokens):
            # Penalize partial-name hits (e.g. "Advait Industries" for "Advait Enterprises")
            score -= 6

    # Product-specific evidence
    for term in PRODUCT_TERMS:
        if term in combined:
            score += 3

    # Industrial relevance
    for term in INDUSTRIAL_TERMS:
        if term in combined:
            score += 1

    # Prefer company-owned websites over generic directories
    domain = urlparse(item.get("url", "")).netloc.lower()
    domain = domain.removeprefix("www.")

    if domain:
        domain_tokens = _normalize(domain)

        if tokens and all(token in domain_tokens for token in tokens):
            score += 8

    if any(x in domain for x in ["zaubacorp.com", "indiamart.com"]):
        score += 2

    if "linkedin.com/company/" in domain:
        score += 1

    # Prefer product, catalogue and application pages
    if any(word in url for word in [
        "product", "application", "catalog",
        "catalogue", "solution", "manufacturing"
    ]):
        score += 3

    return score

# --------------------------------------------------
# Search query generation
# --------------------------------------------------

def _build_queries(company_name: str) -> tuple[str, str]:

    primary = (
        f'"{company_name}" official website products '
        "manufacturing industries served company profile"
    )

    targeted = (
        f'"{company_name}" '
        '(PVC OR polymer OR resin OR packaging OR film OR '
        '"injection moulding" OR "blow moulding" OR extrusion OR adhesive OR masterbatch)'
    )

    return primary, targeted

# --------------------------------------------------
# Tavily search
# --------------------------------------------------

def _search(
    client: TavilyClient,
    query: str
) -> list[dict]:

    try:
        response = client.search(
            query=query,
            search_depth="basic",
            max_results=MAX_RESULTS,
            include_answer=False,
        )

        return response.get("results", [])

    except Exception as e:
        if _is_tavily_limit_error(e):
            raise ApiLimitError(
                "tavily",
                f"Tavily API limit reached: {e}"
            ) from e

        raise

# --------------------------------------------------
# Main research function
# --------------------------------------------------

def research_company(
    company_name: str,
    api_key: str | None = None
) -> list[dict]:

    """
    Research a company using Tavily.

    1. Search company identity and official website.
    2. Search product-specific information if initial
       results lack sufficient product evidence.
    3. Deduplicate and rank results.
    4. Return compact evidence for the classifier.
    """

    key = (
        api_key or os.getenv("TAVILY_API_KEY") or ""
    ).strip()

    if not key:
        raise ApiLimitError(
            "tavily",
            "TAVILY_API_KEY is not configured."
        )

    client = TavilyClient(api_key=key)

    primary_query, targeted_query = _build_queries(
        company_name
    )

    print(f"Researching: {company_name}")

    # First search: company identity
    raw_items = _search(client, primary_query)

    # Determine whether the first search found meaningful product-specific
    # information specifically for the target company (exact phrase match).
    norm_target = _normalize(company_name)
    matching_items = [
        item for item in raw_items
        if norm_target in _normalize(
            f"{item.get('title', '')} {item.get('content', '')}"
        )
    ]

    initial_text = " ".join(
        item.get("content", "")
        for item in matching_items
    ).lower()

    specific_matches = sum(
        1 for term in PRODUCT_TERMS
        if term in initial_text
    )

    # Second search when initial research lacks product evidence for the exact company.
    if specific_matches < 2:
        print("Product evidence insufficient. Running targeted search...")

        extra_items = _search(
            client,
            targeted_query
        )

        raw_items.extend(extra_items)

    # Deduplicate using URL
    unique_items = {}

    for item in raw_items:
        url = (item.get("url") or "").strip()

        if not url:
            continue

        normalized_url = url.rstrip("/").lower()

        if normalized_url not in unique_items:
            unique_items[normalized_url] = item

    # Rank by company identity and product relevance
    ranked_items = sorted(
        unique_items.values(),
        key=lambda item: _relevance_score(
            item,
            company_name
        ),
        reverse=True
    )

    results = []

    for item in ranked_items[:FINAL_RESULTS]:

        entry = {
            "title": _compact_text(
                item.get("title", ""),
                150
            ),
            "url": (item.get("url") or "").strip(),
            "content": _compact_text(
                item.get("content", "")
            ),
        }

        results.append({
            key: value
            for key, value in entry.items()
            if value
        })

    print(
        f"Research completed: {len(results)} relevant results "
        f"from {len(unique_items)} unique URLs."
    )

    return results


def research_ceo(company_name: str, api_key: str | None = None) -> list[dict]:
    """Targeted Tavily search for a company's CEO or Managing Director (single-lookup only)."""
    key = (api_key or os.getenv("TAVILY_API_KEY") or "").strip()
    if not key:
        raise ApiLimitError("tavily", "TAVILY_API_KEY is not configured.")

    client = TavilyClient(api_key=key)
    query = f'"{company_name}" ("CEO" OR "Chief Executive Officer" OR "Managing Director")'
    raw_items = _search(client, query)[:3]

    results: list[dict] = []
    for item in raw_items:
        entry = {
            "title": _compact_text(item.get("title", ""), 120),
            "url": (item.get("url") or "").strip(),
            "content": _compact_text(item.get("content", ""), 500),
        }
        results.append({k: v for k, v in entry.items() if v})
    return results

# --------------------------------------------------
# Testing
# --------------------------------------------------

if __name__ == "__main__":

    company = "Advait enterprises"

    found = research_company(company)

    print(f"\nResults found: {len(found)}")

    for index, result in enumerate(found, 1):

        print(f"\n{'=' * 60}")
        print(f"RESULT {index}")
        print("Title:", result.get("title", ""))
        print("URL:", result.get("url", ""))
        print("Content:", result.get("content", ""))