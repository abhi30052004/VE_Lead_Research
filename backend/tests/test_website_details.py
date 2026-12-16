from app.services.providers.crawl import extract_page_signals


def test_visible_team_and_contact_details_without_structured_data():
    html = "<html><title>Team</title><nav>Home Careers</nav><h3>Narinder Singh Mahil</h3><p>Chairman and Co-founder</p><h3>Shaunvir Mahil</h3><p>CEO and Co-founder</p><p>J-38, Sector-63, Noida, Uttar Pradesh 201301</p><a href='tel:+441691887766'>Call</a><footer>2020-2026</footer></html>"
    page = extract_page_signals("https://example.com/our-team/", "https://example.com/our-team/", 200, html)
    assert {d["label"] for d in page.collected_details if d["section"] == "leadership"} == {"Narinder Singh Mahil", "Shaunvir Mahil"}
    assert any(d["section"] == "contacts" for d in page.collected_details)
    assert "+441691887766" in page.phones
    assert "2020-2026" not in page.phones


def test_homepage_testimonial_is_not_company_leadership():
    html = "<h3>Jane Smith</h3><p>CEO of a customer</p>"
    page = extract_page_signals("https://example.com", "https://example.com", 200, html)
    assert not any(d["section"] == "leadership" for d in page.collected_details)
