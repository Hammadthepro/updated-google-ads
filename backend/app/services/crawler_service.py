"""Website crawling + parsing (the same code path serves any CrawlerAdapter).

Detecting a Google tag proves only that a tag is INSTALLED — never that a conversion fires.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from lxml import etree

from app.adapters import registry
from app.services import research_events
from app.adapters.crawler import USER_AGENT
from app.core.config import get_settings

PHONE_RE = re.compile(r"\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
GTAG_RE = re.compile(r"\b(G-[A-Z0-9]{4,}|AW-\d{6,}|UA-\d{4,}-\d+)\b")
GTM_RE = re.compile(r"\bGTM-[A-Z0-9]{4,}\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
MAPS_HOSTS = ("google.com/maps", "maps.google.", "g.page/", "maps.app.goo.gl", "business.google.com", "goo.gl/maps")
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".pdf", ".zip", ".css", ".js", ".webp", ".ico", ".mp4")


def _cf_email(hexstr: str) -> str:
    """Decode Cloudflare's email obfuscation (data-cfemail / /cdn-cgi/l/email-protection#...)."""
    try:
        b = bytes.fromhex(hexstr)
        return "".join(chr(x ^ b[0]) for x in b[1:])
    except ValueError:
        return ""


def _deobfuscate(text: str) -> str:
    """'info [at] acme [dot] com' / 'info(at)acme.com' -> info@acme.com (only these explicit spellings)."""
    t = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    return re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", t, flags=re.I)


def _nav_items(ul, url: str, depth: int = 0) -> list[dict]:
    out = []
    for li in ul.find_all("li", recursive=False):
        a = li.find("a", href=True) or li.find(["span", "button"])
        label = " ".join((a.get_text(" ", strip=True) if a else "").split())
        href = urljoin(url, a["href"]).split("#")[0] if a is not None and a.has_attr("href") else ""
        sub = li.find("ul")
        out.append({"label": label[:120], "href": href, "children": _nav_items(sub, url, depth + 1) if (sub is not None and depth < 3) else []})
    return out


CHROME_CLASS = re.compile(r"^(?:\w+-)*(menu|navbar|nav|breadcrumbs?|cookies?|sidebar|widget|footer|header)(?:-[\w-]+)?$", re.I)
CONTENT_TAGS = {"html", "body", "main", "article"}  # never page chrome, whatever their classes say


def _chrome_class(classes) -> bool:
    """A class naming page chrome (site-header, menu-item, cookie-banner). WordPress puts state classes on <body> ("has-header-1",
    "is-style-x"): they describe the page, not a chrome element, and matching them threw away the whole page."""
    for c in classes or []:
        c = c.lower()
        if c.startswith(("has-", "is-", "page-template", "wp-")):
            continue
        if c.startswith(("elementor-", "e-con")) and "nav" not in c and "menu" not in c:  # page builders wrap ALL content in "*-widget"
            continue
        if CHROME_CLASS.match(c):
            return True
    return False


def page_structure(html: str, url: str) -> dict:
    """Page structure that separates the business content from page chrome: the navigation tree (with submenus), footer links,
    the main text without nav / header / footer / aside / forms, canonical and Open Graph identity, and decoded contact links."""
    soup = BeautifulSoup(html, "lxml")
    meta = lambda **kw: (soup.find("meta", attrs=kw) or {}).get("content", "") if soup.find("meta", attrs=kw) else ""  # noqa: E731
    canon = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    nav_tree: list[dict] = []
    for nav in soup.find_all(["nav"]) + [h for h in soup.find_all("header") if not h.find("nav")]:
        ul = nav.find("ul")
        if ul is not None:
            nav_tree += _nav_items(ul, url)
    footer_links = [{"label": " ".join(a.get_text(" ", strip=True).split())[:120], "href": urljoin(url, a["href"]).split("#")[0]}
                    for f in soup.find_all("footer") for a in f.find_all("a", href=True)]
    emails, tels = set(), set()
    for a in soup.find_all("a", href=True):
        h = a["href"].strip()
        if h.lower().startswith("mailto:"):
            emails.add(h[7:].split("?")[0].strip().lower())
        elif "/cdn-cgi/l/email-protection#" in h:
            emails.add(_cf_email(h.split("#", 1)[1]).lower())
        elif h.lower().startswith("tel:"):
            tels.add(h[4:].strip())
    for el in soup.find_all(attrs={"data-cfemail": True}):
        emails.add(_cf_email(el["data-cfemail"]).lower())
    forms = []
    for f in soup.find_all("form"):
        inputs = f.find_all(["input", "textarea", "select"])
        btn = f.find(["button"]) or f.find("input", attrs={"type": "submit"})
        hidden = {(i.get("name") or "").lower(): i.get("value") or "" for i in inputs if (i.get("type") or "").lower() == "hidden"}
        forms.append({"action": urljoin(url, f.get("action") or url), "method": (f.get("method") or "get").lower(), "id": f.get("id") or "",
                      "class": " ".join(f.get("class") or []), "role": f.get("role") or "",
                      "fields": [{"name": (i.get("name") or "").lower(), "type": (i.get("type") or i.name or "").lower(),
                                  "placeholder": (i.get("placeholder") or "").lower()} for i in inputs
                                 if (i.get("type") or "").lower() not in ("hidden", "submit", "button")],
                      "submit_text": " ".join(((btn.get_text(" ", strip=True) if btn.name == "button" else btn.get("value", "")) if btn else "").split())[:80],
                      "redirect": next((v for k, v in hidden.items() if k in ("redirect", "_redirect", "_next", "redirect_to", "success_url", "thankyou")), "")})
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    for tag in soup.find_all(["nav", "header", "footer", "aside", "form"]):
        tag.decompose()
    for tag in soup.find_all(class_=True):
        if tag.name not in CONTENT_TAGS and not tag.decomposed and _chrome_class(tag.get("class")):
            tag.decompose()
    main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.body or soup
    blocks = [" ".join(b.split()) for b in (main.get_text("\n", strip=True).split("\n") if main else []) if b.strip()]
    merged: list[str] = []  # inline elements split a sentence into several lines: rejoin lines that do not end a sentence or a heading
    for b in blocks:
        if merged and not re.search(r"[.!?:]$", merged[-1]) and b[:1].islower():
            merged[-1] += " " + b
        else:
            merged.append(b)
    main_text = " ".join(merged)
    for e in re.findall(r"[A-Za-z0-9._%+-]+\s*[\[(]\s*at\s*[\])]\s*[A-Za-z0-9.-]+\s*(?:[\[(]\s*dot\s*[\])]\s*|\.)[A-Za-z]{2,}", main_text, flags=re.I):
        emails.add(_deobfuscate(e).replace(" ", "").lower())
    return {"canonical": urljoin(url, canon["href"]) if canon is not None and canon.has_attr("href") else "",
            "og_site_name": meta(property="og:site_name"), "og_title": meta(property="og:title"),
            "nav_tree": nav_tree, "footer_links": footer_links[:80], "main_text": main_text[:6000],
            # unique, in page order (sliders repeat the same heading on every slide)
            "main_headings": list(dict.fromkeys(" ".join(h.get_text(" ", strip=True).split()) for h in main.find_all(["h1", "h2", "h3"])))[:40]
            if main else [],
            "main_blocks": merged[:200],
            "contact_emails": sorted(e for e in emails if "@" in e), "tel_hrefs": sorted(tels), "forms_detail": forms[:8]}


def parse_page(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    host = urlparse(url).hostname
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    meta = soup.find("meta", attrs={"name": "description"})
    links_int, links_ext = [], []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("tel:", "mailto:", "#", "javascript:")):
            continue
        absu = urljoin(url, href)
        (links_int if urlparse(absu).hostname == host else links_ext).append(absu.split("#")[0])
    menu = [a.get_text(strip=True) for nav in soup.find_all("nav") for a in nav.find_all("a")]
    text = soup.get_text(" ", strip=True)
    raw = html
    phones = sorted(set(PHONE_RE.findall(text)) | {a["href"][4:] for a in soup.find_all("a", href=True) if a["href"].startswith("tel:")})
    schema = []
    try:
        import extruct
        data = extruct.extract(html, base_url=url, syntaxes=["json-ld", "microdata"], uniform=True)
        schema = data.get("json-ld", []) + data.get("microdata", [])
    except Exception:  # noqa: BLE001 — malformed markup must not break the audit
        schema = []
    tags = sorted(set(GTAG_RE.findall(raw)))
    emails = {a["href"][7:].split("?")[0].strip().lower() for a in soup.find_all("a", href=True) if a["href"].lower().startswith("mailto:")}
    emails |= {e.lower() for e in EMAIL_RE.findall(text) if not e.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))}
    maps_links = sorted({urljoin(url, a["href"]).split("#")[0] for a in soup.find_all("a", href=True)
                         if any(h in a["href"].lower() for h in MAPS_HOSTS)})
    forms = [{"action": urljoin(url, f.get("action") or url), "method": (f.get("method") or "get").lower(),
              "fields": [(i.get("name") or i.get("type") or i.name or "").lower() for i in f.find_all(["input", "textarea", "select"])
                         if (i.get("type") or "").lower() not in ("hidden", "submit", "button")]} for f in soup.find_all("form")]
    return {
        "url": url, "title": title, "meta_description": (meta.get("content") or "").strip() if meta else "",
        "h1": [h.get_text(strip=True) for h in soup.find_all("h1")],
        "h2": [h.get_text(strip=True) for h in soup.find_all("h2")],
        "h3": [h.get_text(strip=True) for h in soup.find_all("h3")],
        "menu": menu, "internal_links": sorted(set(links_int)), "external_links": sorted(set(links_ext))[:30],
        "forms": len(soup.find_all("form")), "phones": phones, "word_count": len(text.split()),
        "text_excerpt": text[:1500], "schema": schema,
        "google_tags": tags, "gtm_containers": sorted(set(GTM_RE.findall(raw))),
        "has_google_ads_tag": any(t.startswith("AW-") for t in tags),
        "has_viewport": bool(soup.find("meta", attrs={"name": "viewport"})),
        "emails": sorted(emails)[:10], "maps_links": maps_links[:10], "form_details": forms[:5],
        **page_structure(html, url),
        "tel_links": len([a for a in soup.find_all("a", href=True) if a["href"].startswith("tel:")]),
    }


def _robots(base: str):
    rp = RobotFileParser()
    res = registry.get("crawler").fetch(f"{base}/robots.txt")
    sitemaps = []
    if res.ok:
        lines = res.text.splitlines()
        rp.parse(lines)
        sitemaps = [ln.split(":", 1)[1].strip() for ln in lines if ln.lower().startswith("sitemap:")]
        return rp, True, sitemaps, res.text
    rp.parse([])  # no robots.txt => allowed
    return rp, False, sitemaps, ""


def _sitemap_urls(urls: list[str], _depth: int = 0) -> list[str]:
    """Page URLs from the sitemaps; a sitemap index (Shopify: sitemap_products_1.xml, sitemap_collections_1.xml …) is followed one level."""
    out = []
    for sm in urls[:3] if _depth == 0 else urls[:6]:
        res = registry.get("crawler").fetch(sm)
        if not res.ok:
            continue
        try:
            root = etree.fromstring(res.text.encode(), parser=etree.XMLParser(resolve_entities=False, no_network=True))
            locs = [el.text.strip() for el in root.iter("{*}loc") if el.text]
        except etree.XMLSyntaxError:
            continue
        nested = [u for u in locs if urlparse(u).path.lower().endswith(".xml")]
        out += [u for u in locs if u not in nested]
        if nested and _depth == 0:
            out += _sitemap_urls(nested, 1)
    return out


# never fetched: a cart, checkout or account action could create state (the crawler reads, it never buys, logs in or submits)
NEVER_FETCH = re.compile(r"/cart(/|$)|/checkout|add[-_]to[-_]cart|/account/logout|/logout|/wp-admin|/cdn-cgi/|[?&](add-to-cart|variant)=", re.I)
# reading order within a depth: pages that answer onboarding questions first; product and blog pages are capped
PRIORITY = [(re.compile(r"contact|get-in-touch|quote|estimate|book|appointment", re.I), 0),
            (re.compile(r"(service-areas?|areas-we-serve|locations?)/?$", re.I), 1),  # the areas index (not each city page): needed for targeting
            (re.compile(r"services?/|solutions?/|what-we-do|/collections?/|/product-category/|/shop/?$", re.I), 1),
            (re.compile(r"about|who-we-are|our-story|shipping|returns?|refund|/policies/|pricing|faq|locations?", re.I), 2),
            (re.compile(r"/products?/|/p/|/item/", re.I), 3),
            (re.compile(r"/blog|/news/|/article|/\d{4}/\d{2}/|/post/|/tag/|/category/|/author/", re.I), 5)]
# at most 2 contact pages, 3 about/policy pages, 4 product pages and 2 blog pages, unless nothing else is left to read
CAPS = {0: 2, 2: 3, 3: 4, 5: 2}
MENU_PRIORITY = 1  # a page linked from the home page's main menu is read like a service page (many sites name them /plumbing, /cooling)


def _menu_links(page: dict) -> list[str]:
    out, stack = [], list(page.get("nav_tree") or [])
    while stack:
        item = stack.pop(0)
        if item.get("href"):
            out.append(item["href"])
        stack.extend(item.get("children") or [])
    return out


def _priority(url: str) -> int:
    path = urlparse(url).path or "/"
    if path.strip("/") == "":
        return -1
    return next((p for rx, p in PRIORITY if rx.search(path)), 4)


def enough_evidence(pages: list[dict], min_pages: int) -> str | None:
    """The stop rule of a quality-first crawl: once the home page, a contact / conversion page, an about page and at least two offering pages
    (services, collections or products) have been read — and, for a store, a shipping or returns policy — reading more pages adds little.
    Returns the reason to stop, or None to keep reading."""
    if len(pages) < min_pages:
        return None
    paths = [(urlparse(p["url"]).path or "/").lower() for p in pages]
    has = lambda rx: any(re.search(rx, x) for x in paths)  # noqa: E731
    offering = sum(1 for x in paths if re.search(r"services?/.+|solutions?/.+|/collections?/.+|/products?/.+|/product-category/", x))
    store = any(re.search(r"/products?/|/collections?/", x) for x in paths)
    if not (any(x.strip("/") == "" for x in paths) and has(r"contact|quote|estimate|proposal|book|appointment") and has(r"about|who-we-are|our-story")
            and offering >= 2 and (not store or has(r"shipping|return|refund|/policies/"))):
        return None
    return (f"enough evidence after {len(pages)} pages: home, contact, about, {offering} offering page(s)" + (", a store policy" if store else ""))


def crawl(start_url: str, *, max_pages: int | None = None, max_depth: int | None = None, stop_when_enough: int | None = None) -> dict:
    """Read a site (robots.txt respected, cart / checkout never fetched). With stop_when_enough=N the crawl stops once enough_evidence()
    holds after at least N pages."""
    s = get_settings()
    max_pages = max_pages or s.CRAWLER_MAX_PAGES
    max_depth = s.CRAWLER_MAX_DEPTH if max_depth is None else max_depth
    p = urlparse(start_url)
    base = f"{p.scheme}://{p.hostname}"
    host = p.hostname
    adapter = registry.get("crawler")
    rp, robots_found, sitemap_refs, robots_text = _robots(base)
    sitemap = _sitemap_urls(sitemap_refs or [f"{base}/sitemap.xml"])
    import heapq
    heap: list = []
    seq = 0

    def push(u: str, d: int, prio: int | None = None):
        nonlocal seq
        seq += 1
        heapq.heappush(heap, (d, _priority(u) if prio is None else prio, seq, u))
    push(start_url, 0)
    for u in sitemap:
        if urlparse(u).hostname == host:
            push(u, 1)
    seen, pages, errors, blocked, deferred = set(), [], [], [], []
    taken: dict[int, int] = {}
    skipped: list[str] = []
    stopped = None
    while (heap or deferred) and len(pages) < max_pages:
        if stop_when_enough and (stopped := enough_evidence(pages, stop_when_enough)):
            research_events.emit("crawl_stopped", stopped, url=start_url, pages=len(pages), reason=stopped)
            break
        if heap:
            depth, prio, _, url = heapq.heappop(heap)
            if prio in CAPS and taken.get(prio, 0) >= CAPS[prio]:
                deferred.append((depth, url))
                continue
        else:
            depth, url = deferred.pop(0)
            prio = _priority(url)
        url = url.split("#")[0]
        key = url.rstrip("/") or url  # /about and /about/ are one page
        if key in seen or urlparse(url).hostname != host or url.lower().endswith(SKIP_EXT):
            continue
        if NEVER_FETCH.search(url):
            seen.add(key)
            skipped.append(url)
            continue
        seen.add(key)
        taken[prio] = taken.get(prio, 0) + 1
        if not rp.can_fetch(USER_AGENT, url):
            blocked.append(url)
            research_events.emit("crawl_blocked", url, level="warn", url=url, reason="disallowed by robots.txt")
            continue
        research_events.emit("url_crawling", url, url=url, depth=depth, host=host)
        res = adapter.fetch(url)
        if not res.ok:
            errors.append({"url": url, "status": res.status, "error": res.error})
            research_events.emit("page_failed", url, level="warn", url=url, status=res.status, error=str(res.error or "")[:200])
            continue
        page = parse_page(res.text, res.final_url)
        if page["word_count"] < 60:  # likely a JS-rendered site: try Playwright (live mode only)
            rendered = adapter.render_js(url)
            if rendered and rendered.ok:
                page = parse_page(rendered.text, url)
                page["rendered_with"] = "playwright"
        page["depth"] = depth
        page["status"] = res.status
        pages.append(page)
        research_events.emit("page_extracted", page.get("title") or url, url=url, page_title=(page.get("title") or "")[:160],
                             h1=(page.get("h1") or [""])[0][:160], headings=[h[:80] for h in (page.get("h2") or [])[:6]],
                             words=page.get("word_count"), links=len(page.get("internal_links") or []),
                             rendered=page.get("rendered_with") == "playwright")
        if depth < max_depth:
            menu = set(_menu_links(page)) if depth == 0 else set()
            for link in [*page["internal_links"], *menu]:
                if link.split("#")[0].rstrip("/") not in seen:
                    base_prio = _priority(link)
                    push(link, depth + 1, MENU_PRIORITY if link in menu and base_prio == 4 else None)
    return {"start_url": start_url, "robots_found": robots_found, "robots_txt": robots_text[:2000],
            "sitemap_urls": sitemap[:200], "pages": pages, "errors": errors, "blocked_by_robots": blocked,
            "not_fetched": skipped[:30], "stopped_early": stopped, "max_pages": max_pages,
            "source": adapter.source, "adapter": adapter.name}


def check_url(url: str) -> dict:
    res = registry.get("crawler").fetch(url)
    text = ""
    if res.ok and res.text:
        try:
            text = page_structure(res.text, url).get("main_text") or ""
        except Exception:  # noqa: BLE001 - relevance is best-effort; availability is what blocks
            text = ""
    final = getattr(res, "final_url", None) or url
    norm = lambda u: (urlparse(u).netloc.lower().removeprefix("www."), (urlparse(u).path or "/").rstrip("/") or "/")  # noqa: E731
    # a missing page that redirects elsewhere (often the home page, with HTTP 200) is not the requested landing page
    redirected = res.ok and norm(final) != norm(url)
    return {"url": url, "status": res.status, "ok": res.ok, "error": res.error, "source": registry.get("crawler").source, "text": text[:20000],
            "final_url": final, "redirected_elsewhere": redirected}
