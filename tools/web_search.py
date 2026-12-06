"""Search Google through the DDGS metasearch client; return sourced snippets."""

from __future__ import annotations


def search_google(arguments: dict[str, object]) -> str:
    query = str(arguments["query"]).strip()
    if not query or len(query) > 300:
        raise ValueError("Give a web search query of at most 300 characters.")
    try:
        from ddgs import DDGS
    except ImportError as exc:
        raise ValueError(
            'Web search is not installed. Run: '
            '.\\.venv\\Scripts\\python.exe -m pip install -e ".[web]"'
        ) from exc
    try:
        results = DDGS(timeout=10).text(query, backend="google", region="in-en", max_results=5)
    except Exception as exc:
        raise ValueError("Google search is unavailable. Check your internet connection and try again.") from exc
    if not results:
        return f"No Google results found for {query!r}."
    lines = [f"Google results for {query!r}:"]
    for item in results:
        title = str(item.get("title", "Untitled"))[:200]
        url = str(item.get("href", item.get("url", "")))[:1000]
        body = str(item.get("body", ""))[:500]
        lines.append(f"- {title}\n  {url}\n  {body}")
    return "\n".join(lines)
