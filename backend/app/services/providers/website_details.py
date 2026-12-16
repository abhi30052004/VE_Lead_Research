"""Extract company-published statements, preserving text rather than inferring facts."""
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

_NAME = re.compile(r"^[A-Z][a-zA-Z'’-]+(?:\s+[A-Z][a-zA-Z'’-]+){1,4}$")
_ROLE = re.compile(r"\b(?:co[- ]?founder|founder|chairman|CEO|CFO|CTO|chief executive|director|operations head|general manager|head of)\b", re.I)


def extract_website_details(soup: BeautifulSoup, url: str) -> list[dict[str, str]]:
    content = BeautifulSoup(str(soup), "html.parser")
    for node in content.select("script, style, nav, header, footer, noscript, blockquote"):
        node.decompose()
    path = urlsplit(url).path.lower()
    facts = []
    if path in ("", "/") or any(word in path for word in ("about", "company", "who-we-are")):
        paragraphs = [" ".join(p.get_text(" ", strip=True).split()) for p in content.select("p")]
        overview = next((p for p in paragraphs if 100 <= len(p) <= 1500 and not _ROLE.search(p)), None)
        if overview:
            facts.append({"section": "overview", "label": "Company description (website statement)", "text": overview[:1000]})
    if any(word in path for word in ("team", "leadership", "about", "management")):
        lines = [" ".join(line.split()) for line in content.get_text("\n", strip=True).splitlines() if line.strip()]
        for index, line in enumerate(lines):
            name, sep, role = line.partition(",")
            if not sep and index + 1 < len(lines):
                name, role = line, lines[index + 1]
            role = role.split(",")[0].strip()
            if _NAME.fullmatch(name.strip()) and len(role) <= 100 and _ROLE.search(role):
                facts.append({"section": "leadership", "label": name.strip(), "text": role + " (company website statement)"})
    for node in content.select("address, p"):
        text = " ".join(node.get_text(" ", strip=True).split())
        if (10 <= len(text) <= 300 and re.search(r"\b\d{5,6}\b", text)
            and re.search(r"\b(?:sector|street|road|avenue|block|floor|lane|nagar|suite)\b", text, re.I)):
            facts.append({"section": "contacts", "label": "Office address (website statement)", "text": text})
    return list({(fact["section"], fact["label"], fact["text"]): fact for fact in facts}.values())[:20]
