from __future__ import annotations

from tests.helpers import extract_csrf, post_book, post_film


def test_item_crud_search_and_favourite(logged_in):
    client = logged_in
    response = post_film(client)
    assert response.status_code == 303
    item_url = response.headers["location"]
    item_id = int(item_url.rsplit("/", 1)[1])

    detail = client.get(item_url)
    assert "Interstellar" in detail.text and "Science Fiction" in detail.text and "#space" in detail.text

    assert "Interstellar" in client.get("/items?q=nolan").text
    assert "No items match" in client.get("/items?q=zzzz").text
    assert "Interstellar" in client.get("/items?genre=Science+Fiction").text
    assert "Interstellar" in client.get("/items?tag=space&favourites=1&rating=5").text

    api_item = client.get(f"/api/items/{item_id}").json()
    assert api_item["genres"] == ["Science Fiction", "Drama"]
    assert api_item["tags"] == ["rewatch", "space"]

    token = extract_csrf(detail.text)
    toggled = client.post(f"/api/items/{item_id}/favourite", headers={"X-CSRF-Token": token}).json()
    assert toggled == {"id": item_id, "is_favourite": False}

    edit_token = extract_csrf(client.get(f"{item_url}/edit").text)
    response = client.post(
        f"{item_url}/edit",
        data={"csrf_token": edit_token, "media_type": "movie", "title": "Interstellar (2014)", "rating": "4", "genres": "Drama"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert client.get(f"/api/items/{item_id}").json()["title"] == "Interstellar (2014)"

    delete_token = extract_csrf(client.get(item_url).text)
    client.post(f"{item_url}/delete", data={"csrf_token": delete_token})
    assert client.get(item_url).status_code == 404


def test_item_validation_rerenders_form(logged_in):
    response = post_film(logged_in, title="   ", rating="9", image_url="not-a-url")
    assert response.status_code == 400
    assert "Title is required" in response.text


def test_library_pdf_and_stats(logged_in):
    client = logged_in
    post_film(client)
    post_film(client, title="Dune", media_type="book", creator="Frank Herbert", genres="Science Fiction", rating="4", is_favourite="")
    stats = client.get("/api/stats").json()
    assert stats["total_items"] == 2
    assert stats["type_counts"]["book"] == 1
    assert stats["favourites_count"] == 1
    assert stats["average_rating"] == 4.5
    assert "Welcome back" in client.get("/dashboard").text
    assert client.get("/export/library.pdf").content.startswith(b"%PDF")


def test_recommendations_page_and_save(logged_in):
    client = logged_in
    post_film(client)
    post_film(client, title="Blade Runner", genres="Science Fiction, Thriller", rating="4", creator="Ridley Scott")
    post_film(client, title="Alien", genres="Science Fiction, Horror", rating="5", creator="Ridley Scott")

    data = client.get("/api/recommendations").json()
    assert data["cold_start"] is False
    assert data["recommendations"], "expected catalogue recommendations"
    top = data["recommendations"][0]
    assert top["reasons"]

    page = client.get("/recommendations")
    assert "Recommended for you" in page.text
    token = extract_csrf(page.text)
    response = client.post(
        "/recommendations/save",
        data={"csrf_token": token, "media_type": top["media_type"], "title": top["title"],
              "genres": ",".join(top["genres"]), "external_source": "catalogue", "external_id": top["external_id"] or ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    saved = client.get("/api/items?q=" + top["title"]).json()
    assert saved and saved[0]["status"] == "wishlist"


def test_dashboard_renders_charts_with_table_views(logged_in):
    post_book(logged_in, rating="5", genres="Science Fiction", status="completed")
    post_book(logged_in, title="Inception", media_type="movie", rating="4", status="wishlist", is_favourite="1")
    html = logged_in.get("/dashboard").text
    for marker in ('class="donut"', 'class="thinbar"', 'class="colchart"', 'class="hbars"', 'data-view="table"',
                   'data-tip-value="1 item · 50%"', "Library mix", "Average rating"):
        assert marker in html, marker
    assert "&lt;span" not in html  # macro bodies are rendered as markup, not escaped text
    stats = logged_in.get("/api/stats").json()
    assert sum(entry["count"] for entry in stats["monthly_additions"]) == 2
