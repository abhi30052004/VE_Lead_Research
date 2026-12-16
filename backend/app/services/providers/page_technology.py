"""Technologies recognised in the code of pages that were already fetched. Makes no requests of its own.

Only tags that load something, the generator tag and framework markers are read. Page text and ordinary links
are ignored, because an article about WordPress, or a link to a client's WordPress site, proves nothing.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from app.services.pipeline.normalization import normalize_domain_psl

CMS, FRAMEWORK, ANALYTICS, SERVICES = (
    "Website platform", "Frameworks and libraries", "Analytics and marketing tools", "Chat, support and payment tools")

# Path of a file served from the company's own domain.
_OWN_FILES = (
    ("WordPress", CMS, r"/wp-(?:content|includes)/"),
    ("Drupal", CMS, r"/sites/[\w.-]+/(?:files|themes|modules)/|/core/misc/drupal"),
    ("Adobe Experience Manager", CMS, r"/etc\.clientlibs/"),
    ("Magento", CMS, r"/static/version\d+/frontend/"),
    ("Next.js", FRAMEWORK, r"/_next/static/"),
    ("Nuxt", FRAMEWORK, r"/_nuxt/"),
)
# Library file, whoever serves it.
_ANY_FILES = (
    ("jQuery", FRAMEWORK, r"/jquery(?:[.-]\d[\w.]*)?(?:\.slim)?(?:\.min)?\.js$"),
    ("Bootstrap", FRAMEWORK, r"/bootstrap(?:[.-]\d[\w.]*)?(?:\.bundle)?(?:\.min)?\.(?:js|css)$"),
    ("Tailwind CSS", FRAMEWORK, r"/tailwind(?:css)?(?:[.-]\d[\w.]*)?(?:\.min)?\.css$"),
    ("Font Awesome", FRAMEWORK, r"/font-?awesome(?:[.-]\d[\w.]*)?/.*\.(?:css|js)$"),
    ("Matomo", ANALYTICS, r"/(?:matomo|piwik)\.js$"),
)
# Address of an outside service, in a tag or in the page's own start-up script.
_LOADED_FROM = (
    ("Shopify", CMS, r"//cdn\.shopify\.com/"),
    ("WooCommerce", CMS, r"/wp-content/plugins/woocommerce/"),
    ("Elementor", CMS, r"/wp-content/plugins/elementor/"),
    ("Wix", CMS, r"//static\.(?:wixstatic|parastorage)\.com/"),
    ("Squarespace", CMS, r"//(?:static1|assets)\.squarespace\.com/"),
    ("Cloudflare", SERVICES, r"//(?:cdnjs\.cloudflare\.com|challenges\.cloudflare\.com|static\.cloudflareinsights\.com)/"),
    ("Google Tag Manager", ANALYTICS, r"//www\.googletagmanager\.com/gtm\.js"),
    ("Google Analytics", ANALYTICS, r"//www\.googletagmanager\.com/gtag/js\?id=(?:G|UA)-|//(?:www|ssl)\.google-analytics\.com/"),
    ("Adobe Experience Platform tags", ANALYTICS, r"//assets\.adobedtm\.com/"),
    ("Hotjar", ANALYTICS, r"//static\.hotjar\.com/"),
    ("Microsoft Clarity", ANALYTICS, r"//www\.clarity\.ms/tag/"),
    ("Mixpanel", ANALYTICS, r"//cdn\.mxpnl\.com/"),
    ("Amplitude", ANALYTICS, r"//cdn\.amplitude\.com/"),
    ("PostHog", ANALYTICS, r"//(?:app|us|eu)\.posthog\.com/"),
    ("Segment", ANALYTICS, r"//cdn\.segment\.com/"),
    ("HubSpot", ANALYTICS, r"//js(?:-\w+)?\.(?:hs-scripts\.com|hs-analytics\.net|hsforms\.net)/"),
    ("Marketo", ANALYTICS, r"//munchkin\.marketo\.net/"),
    ("Salesforce Account Engagement (Pardot)", ANALYTICS, r"//(?:pi|cdn)\.pardot\.com/"),
    ("LinkedIn Insight Tag", ANALYTICS, r"//snap\.licdn\.com/"),
    ("Meta Pixel", ANALYTICS, r"//connect\.facebook\.net/[\w-]+/fbevents\.js"),
    ("Sentry", SERVICES, r"//browser\.sentry-cdn\.com/"),
    ("Intercom", SERVICES, r"//widget\.intercom\.io/"),
    ("Drift", SERVICES, r"//js\.driftt\.com/"),
    ("Crisp", SERVICES, r"//client\.crisp\.chat/"),
    ("Tawk.to", SERVICES, r"//embed\.tawk\.to/"),
    ("Zendesk", SERVICES, r"//static\.zdassets\.com/"),
    ("Freshdesk", SERVICES, r"//widget\.freshworks\.com/"),
    ("Calendly", SERVICES, r"//assets\.calendly\.com/"),
    ("Stripe", SERVICES, r"//js\.stripe\.com/"),
    ("Razorpay", SERVICES, r"//checkout\.razorpay\.com/"),
    ("PayPal", SERVICES, r"//www\.paypal\.com/sdk/js"),
)
_MARKERS = (
    ("Webflow", CMS, "html[data-wf-site]"),
    ("Next.js", FRAMEWORK, "script#__NEXT_DATA__"),
    ("Gatsby", FRAMEWORK, "#___gatsby"),
    ("React", FRAMEWORK, "[data-reactroot]"),
    ("Angular", FRAMEWORK, "[ng-version]"),
    ("Vue", FRAMEWORK, "[data-v-app]"),
)
_GENERATORS = ("WordPress", "Drupal", "Joomla", "Wix", "Squarespace", "Webflow", "Ghost", "HubSpot", "Hugo", "Gatsby", "TYPO3")
_CATEGORY = {name: category for name, category, _ in (*_OWN_FILES, *_ANY_FILES, *_LOADED_FROM, *_MARKERS)}


def _site(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return normalize_domain_psl(host).get("registered_domain") or host


def find_page_technologies(soup: BeautifulSoup, page_url: str) -> list[str]:
    files = [urljoin(page_url, str(tag.get("src") or tag.get("href")).strip())
             for tag in soup.select("script[src], link[href]:not([rel~=alternate]):not([rel~=canonical])")]
    site = _site(page_url)
    own_paths = [urlparse(url).path for url in files if _site(url) == site]
    paths = [urlparse(url).path for url in files]
    inline = "\n".join(tag.string or "" for tag in soup.select("script:not([src])")
                       if tag.get("type") in (None, "", "text/javascript", "module")).replace("\\/", "/")
    loaded = "\n".join(files) + "\n" + inline

    found = [name for name, _, pattern in _OWN_FILES if any(re.search(pattern, path, re.I) for path in own_paths)]
    found += [name for name, _, pattern in _ANY_FILES if any(re.search(pattern, path, re.I) for path in paths)]
    found += [name for name, _, pattern in _LOADED_FROM if re.search(pattern, loaded, re.I)]
    found += [name for name, _, selector in _MARKERS if soup.select_one(selector)]
    for tag in soup.select('meta[name="generator" i]'):
        made_with = str(tag.get("content") or "").strip().lower()
        found += [name for name in _GENERATORS if made_with.startswith(name.lower())]
    return list(dict.fromkeys(found))


def group_technologies(names: list[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {category: [] for category in (CMS, FRAMEWORK, ANALYTICS, SERVICES)}
    for name in names:
        groups[_CATEGORY.get(name, CMS)].append(name)  # generator-only names are all website platforms
    return {category: members for category, members in groups.items() if members}
