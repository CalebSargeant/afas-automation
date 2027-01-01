"""Read-only dump of an InSite page: links, fields, actions, lookups.

InSite renders form controls as custom elements whose real ``<input>`` lives in
a shadow root, so the walk descends through open shadow roots. Nothing here
clicks; ``summary()`` drops every field value so a dump is safe to log.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse, urlunparse

# Walks light DOM and open shadow roots together, so a control rendered inside
# <afas-text-input> is reported with the id its shadow <input> actually carries.
JS_DUMP = r"""
() => {
  const out = {links: [], fields: [], customElements: [], frames: [], actions: [], references: [], text: ''};
  const seen = new Set();

  function walk(root, depth) {
    if (!root || depth > 40) return;
    let nodes;
    try { nodes = root.querySelectorAll('*'); } catch (e) { return; }
    for (const el of nodes) {
      if (seen.has(el)) continue;
      seen.add(el);
      const tag = el.tagName.toLowerCase();

      if (tag.includes('-')) {
        const rec = out.customElements.find(c => c.tag === tag);
        if (rec) rec.count++; else out.customElements.push({tag, count: 1});
      }
      if (tag === 'a' && el.href) {
        out.links.push({
          href: el.href,
          text: (el.innerText || el.textContent || '').trim().slice(0, 120),
        });
      }
      if ((el.id || '').includes('_Actions_')) {
        const text = [el, el.shadowRoot].filter(Boolean).map(n => n.textContent || '').join(' ');
        out.actions.push({id: el.id, tag, text: text.replace(/\s+/g, ' ').trim().slice(0, 60)});
      }
      if (tag === 'afas-reference') {
        out.references.push({
          id: el.id || '', label: el.getAttribute('label') || '', value: el.getAttribute('value') || '',
        });
      }
      if (tag === 'iframe') {
        out.frames.push({src: el.src || '', name: el.name || '', id: el.id || ''});
      }
      if (['input', 'select', 'textarea'].includes(tag)) {
        const opts = tag === 'select'
          ? Array.from(el.options || []).slice(0, 60).map(o => ({value: o.value, label: (o.text || '').trim()}))
          : undefined;
        out.fields.push({
          tag,
          id: el.id || '',
          name: el.name || '',
          type: el.type || '',
          ariaLabel: el.getAttribute('aria-label') || '',
          placeholder: el.placeholder || '',
          value: el.type === 'password' ? '<redacted>' : String(el.value ?? '').slice(0, 80),
          disabled: !!el.disabled,
          readOnly: !!el.readOnly,
          required: !!el.required,
          inShadow: root instanceof ShadowRoot,
          hostTag: root instanceof ShadowRoot ? root.host.tagName.toLowerCase() : '',
          hostId: root instanceof ShadowRoot ? (root.host.id || '') : '',
          options: opts,
        });
      }
      if (el.shadowRoot) walk(el.shadowRoot, depth + 1);
    }
  }

  walk(document, 0);
  out.text = (document.body ? document.body.innerText : '').slice(0, 6000);
  out.title = document.title;
  out.url = location.href;
  return out;
}
"""


# The items of the lookup menu that is open: (value, label).
MENU_JS = r"""
els => els.map(e => [
  e.getAttribute('value') || '',
  [e.getAttribute('label'), e.getAttribute('aria-label'), e.textContent,
   e.shadowRoot && e.shadowRoot.textContent]
    .filter(Boolean).join(' ').replace(/\s+/g, ' ').trim().slice(0, 80),
])
"""


def masked(text: str) -> list[str]:
    """A page's text lines with every digit as 9: headers and row shapes, no dates or amounts."""
    return [re.sub(r"\d", "9", line.strip()) for line in text.splitlines() if line.strip()]


def _local(url: str) -> str:
    """Path and query: InSite addresses many pages by query."""
    return urlunparse(urlparse(url)._replace(scheme="", netloc="", fragment=""))


def summary(data: dict, host: str) -> dict:
    """The dump without values: what a selector needs, nothing a form holds."""
    return {
        "url": _local(data.get("url", "")),
        "title": data.get("title", ""),
        "links": sorted(
            {
                (_local(link["href"]), link["text"])
                for link in data["links"]
                if urlparse(link["href"]).hostname == host
            }
        ),
        "actions": [(a["id"], a["text"]) for a in data["actions"]],
        "references": [(r["id"], r["label"]) for r in data["references"]],
        "fields": [
            {
                key: field[key]
                for key in ("tag", "id", "type", "ariaLabel", "hostTag", "hostId", "disabled")
                if field.get(key)
            }
            | {"filled": bool(field.get("value"))}
            for field in data["fields"]
            if field.get("type") != "hidden"
        ],
    }
