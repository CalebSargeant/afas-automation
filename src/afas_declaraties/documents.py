"""Fetching the yearly jaaropgaaf from AFAS InSite and handing it to a tax pack.

Where InSite lists the jaaropgaaf differs per employer, so its page comes from
DOCUMENTS_PAGE_PATH, found once with ``jaaropgaaf --list``. Links can sit inside
shadow roots, so the harvest walks them. The file comes over the signed-in
browser context, never a second sign-in, and goes to the tax pack's intake
(TAX_INTAKE_URL) with its token.

The harvest, the pick and the post are unit-tested. Which link on the real page
carries the file has not been seen yet: the first ``--list`` run shows it.
"""

from __future__ import annotations

import logging
import re
import uuid
from urllib.parse import urljoin
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

LIKELY = re.compile(r"jaaropga|loonstro|salaris|document|payslip|annual statement", re.IGNORECASE)

#: Every link with an href, light DOM and open shadow roots alike.
_LINKS_JS = """() => {
  const out = []; const seen = new Set();
  const walk = (root, d) => {
    if (!root || d > 25) return;
    for (const el of root.querySelectorAll('*')) {
      if (seen.has(el)) continue; seen.add(el);
      const href = el.tagName === 'A' ? (el.getAttribute('href') || '') : '';
      if (href) out.push([(el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 160), href]);
      if (el.shadowRoot) walk(el.shadowRoot, d + 1);
    }
  };
  walk(document, 0);
  return out;
}"""


class DocumentError(RuntimeError):
    """The link did not give a PDF, or the tax pack refused it."""


def links(page) -> list[tuple[str, str]]:
    return [(text, href) for text, href in page.evaluate(_LINKS_JS)]


def likely(found: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The links that look like payroll documents, for ``--list``."""
    return [(t, h) for t, h in found if LIKELY.search(t) or LIKELY.search(h)]


def pick(found: list[tuple[str, str]], year: int) -> tuple[str, str] | None:
    """That year's jaaropgaaf: a link whose text or address says jaaropgaaf and the year."""
    for text, href in found:
        both = f"{text} {href}"
        # The year right after the word, so a document id or a created-on date can't pass for it.
        if re.search(
            rf"jaaropga\w*\W{{0,3}}{year}(?!\d)", both, re.IGNORECASE
        ) and not href.startswith("javascript:"):
            return text, href
    return None


def fetch(page, href: str) -> bytes:
    """The file behind a link, over the page's own signed-in context."""
    url = urljoin(page.url, href)
    resp = page.context.request.get(url, timeout=60_000)
    body = resp.body()
    if not resp.ok or not body.startswith(b"%PDF"):
        kind = resp.headers.get("content-type", "?")
        raise DocumentError(f"the jaaropgaaf link answered {resp.status} with {kind}, not a PDF")
    return body


def deliver(url: str, token: str, year: int, item: str, name: str, data: bytes) -> int:
    """Post the file to the tax pack's intake. 201 is new, 200 was there already."""
    b = uuid.uuid4().hex
    fields = b"".join(
        f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in (("year", year), ("item", item))
    )
    head = f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: application/pdf\r\n\r\n'
    body = fields + head.encode() + data + f"\r\n--{b}--\r\n".encode()
    headers = {
        "Content-Type": f"multipart/form-data; boundary={b}",
        "Authorization": f"Bearer {token}",
    }
    with urlopen(Request(url, data=body, headers=headers, method="POST"), timeout=60) as resp:
        return resp.status
