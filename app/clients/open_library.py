from __future__ import annotations

from app.clients.base import BaseClient
from app.schemas.metadata import MetadataResult


# Open Library cover fallback

COVER_URL = "https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"


class OpenLibraryClient(BaseClient):
    source = "open_library"
    display_name = "Open Library"

    SEARCH_URL = "https://openlibrary.org/search.json"

    def search_covers(self, title: str, author: str | None = None, limit: int = 8) -> list[MetadataResult]:
        params = {"title": title, "limit": limit, "fields": "key,title,author_name,first_publish_year,cover_i"}
        if author:
            params["author"] = author
        key = f"ol:{title.lower()}|{(author or '').lower()}|{limit}"
        data = self._get_json(self.SEARCH_URL, params=params, cache_key=key)
        results = []
        for doc in data.get("docs", []):
            if not doc.get("title") or not doc.get("cover_i"):
                continue
            results.append(
                MetadataResult(
                    source="google_books",  # results feed the same book matching logic
                    external_id=str(doc.get("key", ""))[:64] or str(doc["cover_i"]),
                    media_type="book",
                    title=str(doc["title"]),
                    creator=", ".join((doc.get("author_name") or [])[:3]) or None,
                    release_year=doc.get("first_publish_year"),
                    image_url=COVER_URL.format(cover_id=int(doc["cover_i"])),
                )
            )
        return results
