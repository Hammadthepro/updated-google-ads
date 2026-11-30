"""Regression fixtures for website-first onboarding, RECONSTRUCTED from the extraction failures reported on two real agency websites
(napollo.net and softwaredeveloperspro.com). They are NOT copies of those sites (this sandbox cannot reach them): they reproduce the
structures that broke the extractor — a WordPress/Yoast-style JSON-LD graph whose first nodes are AboutPage / SiteNavigationElement /
BreadcrumbList, service menus mixed with Portfolio / Company / Request a Proposal / phone / email items, legal footers, promotional
headlines, case-study metrics, contradictory founding claims, and NYC / neighbourhood / nationwide place mentions.
All phone numbers are 555 numbers; hosts are *.example."""
from __future__ import annotations

import json


def _ld(*nodes) -> str:
    return f'<script type="application/ld+json">{json.dumps({"@context": "https://schema.org", "@graph": list(nodes)})}</script>'


def _page(title: str, head: str, nav: str, main: str, footer: str) -> str:
    return (f"<!doctype html><html lang='en'><head><title>{title}</title><meta name='viewport' content='width=device-width'>"
            f"<link rel='canonical' href='/'>{head}<script>(function(w,d,s,l,i){{}})(window,document,'script','dataLayer','GTM-NAP0001');</script>"
            f"</head><body><header class='site-header'><nav aria-label='Main Navigation'>{nav}</nav></header><main>{main}</main>"
            f"<footer class='site-footer'>{footer}</footer></body></html>")


# ------------------------------------------------------------------------------------------------ Napollo-like agency
NAP = "https://www.napollo.example"
NAP_ORG = {"@type": "Organization", "@id": f"{NAP}/#organization", "name": "Napollo", "legalName": "Napollo Software Design LLC",
           "url": f"{NAP}/", "logo": {"@type": "ImageObject", "url": f"{NAP}/logo.png"},
           "sameAs": ["https://www.linkedin.com/company/napollo-example", "https://maps.app.goo.gl/napolloSIM"]}
NAP_SITE = {"@type": "WebSite", "@id": f"{NAP}/#website", "url": f"{NAP}/", "name": "Napollo", "publisher": {"@id": f"{NAP}/#organization"}}
NAP_NAV = ("<ul class='menu'>"
           "<li><a href='/services/'>Services</a><ul class='sub-menu'>"
           "<li><a href='/services/digital-marketing/'>Digital Marketing</a><ul>"
           "<li><a href='/services/seo/'>Search Engine Optimization</a></li><li><a href='/services/google-ads-management/'>Google Ads Management</a></li>"
           "<li><a href='/services/social-media-marketing/'>Social Media Marketing</a></li></ul></li>"
           "<li><a href='/services/software-development/'>Software Development</a><ul>"
           "<li><a href='/services/custom-software-development/'>Custom Software Development</a></li>"
           "<li><a href='/services/mobile-app-development/'>Mobile App Development</a></li></ul></li></ul></li>"
           "<li><a href='/portfolio/'>Portfolio</a></li>"
           "<li><a href='/company/'>Company</a><ul><li><a href='/about/'>About</a></li><li><a href='/careers/'>Careers</a></li></ul></li>"
           "<li><a href='/blog/'>Blog</a></li><li><a href='/request-a-proposal/'>Request a Proposal</a></li>"
           "<li><a href='tel:+12125550142'>(212) 555-0142</a></li><li><a href='mailto:hello@napollo.example'>hello@napollo.example</a></li></ul>")
NAP_FOOT = ("<a href='/privacy-policy/'>Privacy Policy</a><a href='/cookie-policy/'>Cookie Policy</a><a href='/terms/'>Terms</a>"
            "<form class='newsletter mc4wp-form' action='/subscribe'><input type='email' name='EMAIL' placeholder='your@email.com'>"
            "<button>Subscribe</button></form>")


def _svc(title, h1, text):
    return _page(f"{title} | Napollo", "", NAP_NAV, f"<h1>{h1}</h1><p>{text}</p>", NAP_FOOT)


NAPOLLO = {
    "name": "Napollo", "status": {}, "menu": [], "scripts": [], "robots": "User-agent: *\nSitemap: {base}/sitemap.xml\n",
    "pages": {p: {} for p in ("/", "/about", "/contact", "/request-a-proposal", "/services/seo", "/services/google-ads-management",
                              "/services/custom-software-development", "/portfolio/acme-dental", "/privacy-policy")},
    "raw": {
        "/": _page("Napollo | Digital Marketing & Software Development Agency in NYC",
                   _ld({"@type": "WebPage", "@id": f"{NAP}/#webpage", "name": "Home - Napollo", "isPartOf": {"@id": f"{NAP}/#website"},
                        "about": {"@id": f"{NAP}/#organization"}}, NAP_SITE, NAP_ORG)
                   + "<meta property='og:site_name' content='Napollo'>", NAP_NAV,
                   "<h1>#1 Digital Marketing Agency in NYC</h1><h2>We Grow Brands That Matter</h2>"
                   "<p>Napollo has been helping businesses grow since 2008. We are the best agency in New York City. "
                   "Our in-house team of designers and engineers builds custom software and runs data-driven campaigns. "
                   "Proudly serving New York City, Brooklyn, Queens and clients nationwide. "
                   "Rated 5 stars by over 120 clients. Request a proposal today. "
                   "Award-winning Google Partner agency recognized by Clutch.</p>"
                   "<h2>Get Started</h2><p>Learn more</p>", NAP_FOOT),
        "/about": _page("About Napollo | Napollo",
                        _ld({"@type": "AboutPage", "@id": f"{NAP}/about/#webpage", "name": "About Napollo", "url": f"{NAP}/about/",
                             "isPartOf": {"@id": f"{NAP}/#website"}},
                            {"@type": "BreadcrumbList", "name": "Breadcrumbs", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Home"}]}),
                        NAP_NAV, "<h1>About Napollo</h1><p>With over 10 years of experience, our team delivers measurable results. "
                                 "We are a family-owned business with our own team of developers in New York, NY. "
                                 "Our NYC office works with startups and enterprises.</p>", NAP_FOOT),
        "/contact": _page("Contact | Napollo", "", NAP_NAV,
                          "<h1>Contact Us</h1><p>Visit us at 123 Example Street, Suite 4, New York, NY 10001.</p>"
                          "<p>Email <a href='/cdn-cgi/l/email-protection#422b2c242d022c23322d2e2e2d6c273a232f322e27'>[email&#160;protected]</a> "
                          "or call <a href='tel:212-555-0142'>212.555.0142</a>.</p>"
                          "<form id='contact-form' class='wpcf7-form' action='/contact/#wpcf7' method='post'><input name='your-name' placeholder='Name'>"
                          "<input type='email' name='your-email' placeholder='Email'><input type='tel' name='your-phone'><textarea name='your-message'></textarea>"
                          "<input type='hidden' name='_redirect' value='/thank-you/'><button type='submit'>Send Message</button></form>"
                          "<form role='search' action='/'><input type='search' name='s'></form>", NAP_FOOT),
        "/request-a-proposal": _page("Request a Proposal | Napollo", "", NAP_NAV,
                                     "<h1>Request a Proposal</h1><p>Tell us about your project and budget.</p>", NAP_FOOT),
        "/services/seo": _svc("SEO Services in NYC", "SEO Services in NYC", "Search engine optimization for local and national brands. "
                              "Increased organic traffic by 300% for a dental group in Brooklyn."),
        "/services/google-ads-management": _svc("Google Ads Management", "Google Ads Management", "Certified Google Ads management. "
                                                "Achieved 8x ROAS for an e-commerce client."),
        "/services/custom-software-development": _svc("Custom Software Development", "Custom Software Development",
                                                      "We build custom web platforms, APIs and internal tools."),
        "/portfolio/acme-dental": _page("Acme Dental Case Study | Napollo", "", NAP_NAV,
                                        "<h1>Acme Dental Case Study</h1><p>Acme Dental in Miami, FL increased leads by 240% in six months. "
                                        "The campaign delivered a 12x ROAS across Florida.</p>", NAP_FOOT),
        "/privacy-policy": _page("Privacy Policy | Napollo", "", NAP_NAV, "<h1>Privacy Policy</h1><p>Contact privacy@napollo.example.</p>", NAP_FOOT),
    },
}

# ------------------------------------------------------------------------------------------------ Software Developers Pro-like company
SDP = "https://www.softwaredeveloperspro.example"
SDP_NAV = ("<ul id='menu-main-navigation'>"
           "<li><a href='/services/'>Services</a><ul class='sub-menu'>"
           "<li><a href='/services/custom-software-development/'>Custom Software Development</a></li>"
           "<li><a href='/services/web-app-development/'>Web Application Development</a></li>"
           "<li><a href='/services/mobile-app-development/'>Mobile App Development</a></li>"
           "<li><a href='/services/ai-development/'>AI &amp; Machine Learning</a></li>"
           "<li><a href='/services/cloud-devops/'>Cloud &amp; DevOps</a></li>"
           "<li><a href='/services/custom-software/'>Custom Software Development Services</a></li></ul></li>"
           "<li><a href='/case-studies/'>Case Studies</a></li><li><a href='/about-us/'>About Us</a></li>"
           "<li><a href='/get-pricing/'>Get Pricing</a></li></ul>")
SDP_FOOT = ("<a href='/privacy-policy/'>Privacy Policy</a><a href='/cookie-policy/'>Cookie Policy</a>"
            "<p>© Software Developers Pro. All rights reserved.</p>")
SDP_GRAPH = _ld({"@type": "SiteNavigationElement", "@id": f"{SDP}/#navigation", "name": "Main Navigation", "url": f"{SDP}/services/"},
                {"@type": "BreadcrumbList", "@id": f"{SDP}/#breadcrumb", "name": "Breadcrumb"},
                {"@type": "WebSite", "@id": f"{SDP}/#website", "url": f"{SDP}/", "name": "Software Developers Pro",
                 "publisher": {"@id": f"{SDP}/#organization"}},
                {"@type": "Organization", "@id": f"{SDP}/#organization", "name": "Software Developers Pro", "url": f"{SDP}/",
                 "email": "sales@softwaredeveloperspro.example", "telephone": "+1-415-555-0199",
                 "address": {"@type": "PostalAddress", "streetAddress": "500 Example Ave", "addressLocality": "San Francisco",
                             "addressRegion": "CA", "postalCode": "94105"}})


def _sdp(title, main):
    return _page(f"{title} - Software Developers Pro", SDP_GRAPH, SDP_NAV, main, SDP_FOOT)


SOFTWAREDEVPRO = {
    "name": "Software Developers Pro", "status": {}, "menu": [], "scripts": [], "robots": "User-agent: *\nSitemap: {base}/sitemap.xml\n",
    "pages": {p: {} for p in ("/", "/about-us", "/services/custom-software-development", "/services/cloud-devops", "/get-pricing",
                              "/case-studies", "/privacy-policy", "/cookie-policy")},
    "raw": {
        "/": _sdp("Main Navigation", "<h1>Hire Expert Software Developers</h1><p>We serve clients across the United States. "
                                     "Our dedicated developers are US-based and work in your time zone. "
                                     "Founded in 2012, we have delivered over 400 projects. "
                                     "<a href='mailto:sales@softwaredeveloperspro.example'>sales@softwaredeveloperspro.example</a></p>"
                                     "<form class='search-form' role='search'><input type='search' name='s' placeholder='Search'></form>"),
        "/about-us": _sdp("About Us", "<h1>About Us</h1><p>We have 15+ years in business building custom software. "
                                      "Headquartered in San Francisco, CA.</p>"),
        "/services/custom-software-development": _sdp("Custom Software Development", "<h1>Custom Software Development</h1>"
                                                      "<p>Tailored software for your business.</p>"),
        "/services/cloud-devops": _sdp("Cloud & DevOps", "<h1>Cloud &amp; DevOps</h1><p>CI/CD, AWS and Azure migrations.</p>"),
        "/get-pricing": _sdp("Get Pricing", "<h1>Get Pricing</h1><form id='quote' action='/get-pricing/' method='post'>"
                                            "<input name='full-name'><input type='email' name='work-email' placeholder='email@example.com'>"
                                            "<textarea name='project-details'></textarea><button>Request a Quote</button></form>"),
        "/case-studies": _sdp("Case Studies", "<h1>Case Studies</h1><p>A logistics client in Dallas, TX cut costs by 35%.</p>"),
        "/privacy-policy": _sdp("Privacy Policy", "<h1>Privacy Policy</h1><p>Questions: privacy@softwaredeveloperspro.example</p>"),
        "/cookie-policy": _sdp("Cookie Policy", "<h1>Cookie Policy</h1><p>We use cookies.</p>"),
    },
}

# ------------------------------------------------------------------------------------------------ e-commerce store (clean-leash.dog-like)
# RECONSTRUCTED from the reported e-commerce failures on clean-leash.dog (the sandbox cannot resolve the real host): store navigation
# (Shop, Quick Start, Account, Cart, Privacy Policy) taken as services, the account-registration form at /m/create-account taken as a lead
# form, and no product / collection / cart / checkout / shipping-policy evidence. Product names and prices are invented for the fixture.
CL = "https://www.cleanleash.example"
CL_NAV = ("<ul class='site-nav'><li><a href='/shop'>Shop</a></li><li><a href='/quick-start'>Quick Start</a></li>"
          "<li><a href='/collections/leashes'>Leashes</a></li><li><a href='/collections/cleaning-kits'>Cleaning Kits</a></li>"
          "<li><a href='/collections/sale'>Sale</a></li>"
          "<li><a href='/m/create-account'>Account</a></li><li><a href='/cart'>Cart</a></li></ul>")
CL_FOOT = ("<a href='/policies/shipping-policy'>Shipping Policy</a><a href='/policies/refund-policy'>Refund Policy</a>"
           "<a href='/privacy-policy'>Privacy Policy</a><a href='/contact'>Contact</a>"
           "<form class='klaviyo-form newsletter' action='/contact#newsletter'><input type='email' name='contact[email]' placeholder='Email'>"
           "<input type='hidden' name='contact[tags]' value='newsletter'><button>Sign up</button></form>")
CL_ORG = {"@type": "Organization", "@id": f"{CL}/#org", "name": "Clean Leash", "url": f"{CL}/",
          "sameAs": ["https://www.instagram.com/cleanleash.example"]}


def _cl(title, main, head=""):
    return _page(f"{title} – Clean Leash", head, CL_NAV, main, CL_FOOT)


def _prod(name, price, desc):
    return _ld({"@type": "Product", "name": name, "description": desc, "brand": {"@type": "Brand", "name": "Clean Leash"},
                "offers": {"@type": "Offer", "price": f"{price:.2f}", "priceCurrency": "USD", "availability": "https://schema.org/InStock"}})


CLEANLEASH = {
    "name": "Clean Leash", "status": {}, "menu": [], "scripts": [], "robots": "User-agent: *\nDisallow: /checkout\nSitemap: {base}/sitemap.xml\n",
    "pages": {p: {} for p in ("/", "/shop", "/quick-start", "/collections/leashes", "/collections/cleaning-kits",
                              "/products/self-cleaning-leash", "/products/leash-wash-kit", "/m/create-account", "/cart",
                              "/policies/shipping-policy", "/policies/refund-policy", "/contact")},
    "raw": {
        "/": _cl("Clean Leash | Self-Cleaning Dog Leashes", "<h1>The leash that cleans itself</h1>"
                 "<p>Shop the Self-Cleaning Leash from $34.99 and the Leash Wash Kit for $14.99. Free shipping on US orders over $50.</p>"
                 "<p>Add to cart in two taps.</p>", _ld(CL_ORG)),
        "/shop": _cl("Shop", "<h1>Shop all</h1><p>Self-Cleaning Leash $34.99. Leash Wash Kit $14.99.</p>"),
        "/quick-start": _cl("Quick Start", "<h1>Quick Start</h1><p>Clip the leash, twist the cap, rinse after walks.</p>"),
        "/collections/leashes": _cl("Leashes", "<h1>Leashes</h1><p>Self-Cleaning Leash $34.99</p>"
                                    "<a href='/products/self-cleaning-leash'>Self-Cleaning Leash</a>"),
        "/collections/cleaning-kits": _cl("Cleaning Kits", "<h1>Cleaning Kits</h1><p>Leash Wash Kit $14.99</p>"
                                          "<a href='/products/leash-wash-kit'>Leash Wash Kit</a>"),
        "/products/self-cleaning-leash": _cl("Self-Cleaning Leash", "<h1>Self-Cleaning Leash</h1><p>$34.99. A waterproof leash with a "
                                             "built-in rinse channel.</p><form action='/cart/add' method='post'><input name='quantity' type='number'>"
                                             "<input type='hidden' name='id' value='1'><button>Add to cart</button></form>",
                                             _prod("Self-Cleaning Leash", 34.99, "A waterproof leash with a built-in rinse channel.")),
        "/products/leash-wash-kit": _cl("Leash Wash Kit", "<h1>Leash Wash Kit</h1><p>$14.99. Enzyme wash and brush.</p>"
                                        "<form action='/cart/add' method='post'><input name='quantity' type='number'><button>Add to cart</button></form>",
                                        _prod("Leash Wash Kit", 14.99, "Enzyme wash and brush.")),
        "/m/create-account": _cl("Create account", "<h1>Create account</h1><form id='create_customer' action='/m/create-account' method='post'>"
                                 "<input name='first_name' placeholder='First name'><input name='last_name' placeholder='Last name'>"
                                 "<input type='email' name='email' placeholder='Email'><input type='password' name='password'>"
                                 "<button>Create account</button></form>"),
        "/cart": _cl("Cart", "<h1>Your cart</h1><form action='/checkout' method='post'><button>Check out</button></form>"),
        "/policies/shipping-policy": _cl("Shipping Policy", "<h1>Shipping Policy</h1><p>We ship to the United States and Canada. "
                                         "Orders ship within 2 business days. We do not ship to PO boxes.</p>"),
        "/policies/refund-policy": _cl("Refund Policy", "<h1>Refund Policy</h1><p>Returns are accepted within 30 days of delivery "
                                       "for unused items.</p>"),
        "/contact": _cl("Contact", "<h1>Contact us</h1><form id='contact_form' action='/contact' method='post'><input name='contact[name]'>"
                        "<input type='email' name='contact[email]'><textarea name='contact[body]' placeholder='Message'></textarea>"
                        "<button>Send</button></form><p>support@cleanleash.example</p>"),
    },
}

REGRESSION_SITES = {"www.napollo.example": NAPOLLO, "www.softwaredeveloperspro.example": SOFTWAREDEVPRO,
                    "www.cleanleash.example": CLEANLEASH}
