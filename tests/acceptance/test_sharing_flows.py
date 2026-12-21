from __future__ import annotations

import re

from tests.helpers import extract_csrf, post_film


def test_collections_sharing_and_pdf(logged_in):
    client = logged_in
    item_id = int(post_film(client).headers["location"].rsplit("/", 1)[1])

    token = extract_csrf(client.get("/collections").text)
    response = client.post("/collections", data={"csrf_token": token, "name": "Space night"}, follow_redirects=False)
    assert response.status_code == 303
    collection_url = response.headers["location"]

    duplicate = client.post("/collections", data={"csrf_token": token, "name": "space NIGHT"})
    assert duplicate.status_code == 400

    client.post(f"{collection_url}/items", data={"csrf_token": token, "item_ids": str(item_id)})
    page = client.get(collection_url)
    assert "Interstellar" in page.text

    pdf = client.get(f"{collection_url}/export.pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")

    client.post(f"{collection_url}/share", data={"csrf_token": token})
    page = client.get(collection_url).text
    share_url = re.search(r'id="share-url"[^>]*value="([^"]+)"', page).group(1)
    share_path = share_url.split("://", 1)[1].split("/", 1)[1]

    client.cookies.clear()  # anonymous visitor
    public = client.get(f"/{share_path}")
    assert public.status_code == 200
    assert "Interstellar" in public.text
    assert "Docking scene!" not in public.text  # private notes are never shown
    assert client.get(f"/{share_path}/export.pdf").content.startswith(b"%PDF")
    assert client.get("/shared/not-a-real-token-123456").status_code == 404
