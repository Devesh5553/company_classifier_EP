import os
import re
from dotenv import load_dotenv
from tavily import TavilyClient

load_dotenv()


class ApiLimitError(RuntimeError):
    """Raised when an external API (tavily or gemini) hits a quota, credit, or rate limit."""

    def __init__(self, provider: str, message: str):
        super().__init__(message)
        self.provider = provider


def _is_tavily_limit_error(error: Exception) -> bool:
    msg = str(error).lower()
    return any(
        term in msg
        for term in [
            "429",
            "rate limit",
            "usage limit",
            "quota",
            "limit exceeded",
            "insufficient",
            "credits",
            "exceeded your",
            "plan limit",
            "432",
            "433",
            "unauthorized",
            "invalid api key",
        ]
    )


def _source_priority(url: str) -> int:
    """Rank official/about pages, LinkedIn, IndiaMART, and ZaubaCorp first."""
    u = url.lower()
    if any(k in u for k in ("/about", "about-us", "aboutus")):
        return 0
    if "linkedin.com/company" in u:
        return 1
    if "zaubacorp.com" in u:
        return 2
    if "indiamart.com" in u:
        return 3
    return 4


def _compact_text(text: str, limit: int = 450) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return cleaned[:limit]


def research_company(company_name: str, api_key: str | None = None) -> list[dict]:
    """Search Tavily for official About Us, LinkedIn, IndiaMART, and ZaubaCorp profiles."""
    key = (api_key or os.getenv("TAVILY_API_KEY") or "").strip()
    if not key:
        raise ApiLimitError("tavily", "TAVILY_API_KEY is not configured.")

    client = TavilyClient(api_key=key)
    query = (
        f'"{company_name}" '
        '("about us" OR products OR services OR linkedin OR indiamart OR zaubacorp)'
    )

    try:
        response = client.search(
            query=query,
            search_depth="basic",
            max_results=5,
            include_answer=False,
        )
    except Exception as e:
        if _is_tavily_limit_error(e):
            raise ApiLimitError("tavily", f"Tavily API limit reached: {e}") from e
        raise

    raw_items = sorted(
        response.get("results", []),
        key=lambda item: _source_priority(item.get("url") or ""),
    )

    results: list[dict] = []
    for item in raw_items[:5]:
        entry = {
            "title": _compact_text(item.get("title") or "", 120),
            "url": (item.get("url") or "").strip(),
            "content": _compact_text(item.get("content") or "", 450),
        }
        results.append({k: v for k, v in entry.items() if v})

    return results


if __name__ == "__main__":
    company = "A A Garg & Co"
    found = research_company(company)
    print(f"\nResults found: {len(found)}")
    for r in found:
        print("\nTitle:", r.get("title", ""))
        print("URL:", r.get("url", ""))
        print("Content:", r.get("content", ""))
