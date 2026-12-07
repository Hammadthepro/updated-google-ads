"""Website research: category-style menus, service-area index pages, place lead-ins and crawl order (found in live E2E on real sites)."""
from app.services import crawler_service as cs
from app.services.nav_categories import category_menu_services
from app.services.website_intelligence import area_index_links, canonical_place

HOME = "https://www.example-hvac.com/"


def _item(label, href, children=()):
    return {"label": label, "href": HOME + href, "children": [{"label": c, "href": HOME + href + "/" + c.lower().replace(" ", "-"),
                                                             "children": []} for c in children]}


NAV = [_item("Air Conditioning", "cooling", ["Back", "Air Conditioning", "AC Repair", "Installation", "Get an AC Quote", "Financing", "Warranties"]),
       _item("Heating", "heating", ["Back", "Heating Repair", "Installation", "Maintenance Membership"]),
       _item("About", "about", ["Our History", "Reviews"]),
       {"label": "Search", "href": HOME, "children": []}]


def test_category_menu_lists_services_under_their_service_line():
    got = category_menu_services(NAV, HOME)
    assert ("AC Repair", "Air Conditioning", HOME + "cooling/ac-repair") in got
    names = [n for n, _, _ in got]
    # a one-word service repeated under several lines is named after its line; chrome children and company menus are dropped
    assert "Air Conditioning Installation" in names and "Heating Installation" in names
    assert not {"Back", "Get an AC Quote", "Financing", "Warranties", "Maintenance Membership", "Our History", "Reviews"} & set(names)


def test_category_menu_needs_two_service_lines_on_the_same_site():
    assert category_menu_services(NAV[:1], HOME) == []
    other = [{**i, "href": "https://elsewhere.com/x"} for i in NAV[:2]]
    assert category_menu_services(other, HOME) == []


def test_area_index_links_read_one_place_per_area_page():
    page = {"url": "https://x.com/service-area", "internal_links": [
        "https://x.com/service-area/scottsdale", "https://x.com/service-area/glendale-az", "https://x.com/service-area/paradise-valley/",
        "https://x.com/blog/scottsdale-tips", "https://x.com/service-area"]}
    assert area_index_links(page) == [("Scottsdale", ""), ("Glendale, AZ", "AZ"), ("Paradise Valley", "")]
    assert area_index_links({"url": "https://x.com/about", "internal_links": page["internal_links"]}) == []


def test_wordpress_body_state_classes_do_not_strip_the_page():
    html = ('<html><body class="page has-header-1 has-footer-2 wp-custom-logo"><header class="site-header">Logo Menu</header>'
            '<div class="entry-content"><h2>Root canal care</h2><p>' + "Gentle root canal treatment. " * 10 + '</p></div>'
            '<div class="elementor-widget-container"><h3>Oral surgery</h3></div><ul class="sub-menu"><li>Menu link</li></ul></body></html>')
    page = cs.page_structure(html, "https://x.com/services/")
    assert "Root canal care" in page["main_headings"] and "Oral surgery" in page["main_headings"]
    assert "Logo Menu" not in page["main_text"] and "Menu link" not in page["main_text"]


def test_place_lead_in_words_are_not_part_of_the_city():
    assert canonical_place("Proudly Serving Scottsdale, AZ")["key"] == canonical_place("Scottsdale, AZ")["key"]
    assert canonical_place("serving Mesa", "AZ")["label"] == "Mesa, AZ"


def test_crawl_reads_main_menu_pages_like_service_pages(monkeypatch):
    home = ('<html><body><nav><ul><li><a href="/cooling">Air Conditioning</a></li><li><a href="/plumbing">Plumbing</a></li></ul></nav>'
            '<main>' + "word " * 80 + '<a href="/about">About</a><a href="/about/history">History</a><a href="/about/team">Team</a>'
            '<a href="/about/reviews">Reviews</a><a href="/contact">Contact</a><a href="/tucson/contact">Tucson contact</a>'
            '<a href="/blog/post-1">Blog</a></main></body></html>')
    body = "<html><body><main>" + "word " * 80 + "</main></body></html>"

    class Res:
        def __init__(self, url):
            self.ok, self.status, self.error, self.final_url = True, 200, None, url
            self.text = home if url.rstrip("/").endswith("example-hvac.com") else body

    class Adapter:
        source, name = "TEST", "test"

        def fetch(self, url):
            return Res(url)

        def render_js(self, url):
            return None

    monkeypatch.setattr(cs.registry, "get", lambda name: Adapter())
    monkeypatch.setattr(cs, "_robots", lambda base: (type("RP", (), {"can_fetch": lambda *a: True})(), False, [], ""))
    monkeypatch.setattr(cs, "_sitemap_urls", lambda refs: [])
    out = cs.crawl(HOME, max_pages=6, max_depth=1)
    read = [p["url"].rstrip("/").removeprefix(HOME.rstrip("/")) for p in out["pages"]]
    assert {"/cooling", "/plumbing"} <= set(read)            # menu pages beat the third "about" page and the blog
    assert sum(1 for r in read if "contact" in r) <= 2


def test_faq_questions_and_headings_are_not_selling_points_and_titles_do_not_split_sentences():
    from app.services.website_intelligence import selling_points
    page = {"url": "https://x.com/crowns", "main_headings": ["How same-day CEREC crowns work"],
            "main_blocks": ["How same-day CEREC crowns work", "Is a same-day crown right for me?",
                            "Dr. Walkington will examine your tooth and discuss whether a same-day crown is a good option."]}
    texts = [c["text"] for c in selling_points([page], {})[0]]
    assert texts == ["Dr. Walkington will examine your tooth and discuss whether a same-day crown is a good option"]


def test_services_found_by_the_ai_update_the_summary_note_and_category():
    from app.services import onboarding as ob
    f = {"services": {"items": [{"value": "Restorative dentistry"}], "note": "No services were found on service pages or in a services menu."},
         "category": {"value": None}}
    facts = {"intelligence": {"review_summary": [{"topic": "Services", "provenance": "not_found", "text": "No services..."}]}}
    ob._after_ai_services(f, facts)
    assert "Main AI" in f["services"]["note"] and f["category"]["value"] == "Dentist"
    assert facts["intelligence"]["review_summary"][0]["provenance"] == "inferred"


def test_a_task_researches_only_the_services_it_covers():
    from app.services.audits import narrow_to_services
    ctx = {"service_names": ["Drain Cleaning", "Septic", "AC Repair"], "services": [{"name": n} for n in ("Drain Cleaning", "Septic", "AC Repair")]}
    assert narrow_to_services(ctx, ["AC Repair", "Drain Cleaning"])["service_names"] == ["Drain Cleaning", "AC Repair"]
    assert narrow_to_services(ctx, ["Unknown"]) == ctx and narrow_to_services(ctx, None) == ctx


def test_every_research_event_kind_emitted_in_the_code_is_registered():
    """emit() only checks kinds when a live run is listening, so an unregistered kind passed every test and failed a live draft."""
    import pathlib
    import re
    from app.services.research_events import KINDS
    root = pathlib.Path(__file__).resolve().parents[2] / "app"
    used = {m for p in root.rglob("*.py") for m in re.findall(r"research_events\.emit\(\s*\"([a-z_]+)\"", p.read_text(encoding="utf-8"))}
    assert used and not (used - set(KINDS)), used - set(KINDS)


def test_a_budget_share_for_an_unknown_ad_group_is_dropped_and_the_rest_rescaled():
    from types import SimpleNamespace as NS
    from app.services.drafting import repair_budget_allocation
    spec = NS(ad_groups=[NS(name="AC Repair"), NS(name="Drain Cleaning")],
              budget_allocation=[NS(ad_group="AC Repair", percent=60), NS(ad_group="Drain Cleaning", percent=20), NS(ad_group="General Services", percent=20)])
    repair_budget_allocation(spec)
    assert [(b.ad_group, b.percent) for b in spec.budget_allocation] == [("AC Repair", 75.0), ("Drain Cleaning", 25.0)]


def test_keywords_about_another_trades_objects_are_rejected_unless_the_client_offers_them():
    from app.services.keyword_classify import classify
    svcs = ["Electrical Repairs", "Air Conditioning Repair"]
    kw = dict(label="SERVICE", service="Electrical Repairs", services=svcs, excluded=[], areas=set(), brand=set(), competitors=set(), measured=False)
    assert classify("electrical repairs for cars near me", **kw)["selection_status"] == "rejected"
    assert classify("electrical repairs near me lamp", **kw)["selection_status"] == "rejected"
    assert classify("electrical repairs near me", **kw)["selection_status"] == "eligible"
    offers = {**kw, "services": [*svcs, "Appliance Repair"], "service": "Appliance Repair"}
    assert classify("appliance repair near me", **offers)["selection_status"] == "eligible"
