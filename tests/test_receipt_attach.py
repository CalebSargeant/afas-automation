"""The receipt photo upload, against a file component shaped like the form's."""

import os
from datetime import date

import pytest

from afas_declaraties import insite
from afas_declaraties.insite import PortalChanged, ReceiptLine

sync_api = pytest.importorskip("playwright.sync_api")

# Shows the chosen file's name cut to 16 characters, inside its shadow root.
PAGE = """
<script>
customElements.define('fake-files', class extends HTMLElement {
  constructor() {
    super();
    const root = this.attachShadow({mode: 'open'});
    // Files set on the input itself are ignored: only its own chooser counts.
    root.innerHTML = '<input type="file" hidden><a>kies bestanden</a><span class="list"></span>';
    const input = root.querySelector('input');
    root.querySelector('a').addEventListener('click', () => { input.dataset.picked = '1'; input.click(); });
    root.querySelector('input').addEventListener('change', e => {
      if (input.dataset.picked && this.hasAttribute('shows')) root.querySelector('.list').textContent = e.target.files[0].name.slice(0, 16) + '...';
    });
  }
});
</script>
<fake-files id="Window_0_Declaratie_HrZ50_MultiFile_search" %s></fake-files>
"""

LINE = ReceiptLine(
    day=date(2026, 12, 17),
    quantity="5,00",
    note="P",
    file_name="74C8E037-920F-4AE4-BBA8-99A03909C35E_1_102_o.jpeg",
    file_data=b"\xff\xd8x",
)


@pytest.fixture
def page():
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no browser: {exc}")
        yield browser.new_page()
        browser.close()


def test_a_name_the_form_cuts_short_still_counts(page, monkeypatch):
    monkeypatch.setattr(insite, "ROUTE_POLLS", 2)
    page.set_content(PAGE % "shows")
    insite._attach(page, LINE)


def test_a_photo_the_form_never_shows_fails_and_says_what_it_saw(page, monkeypatch, caplog):
    monkeypatch.setattr(insite, "ROUTE_POLLS", 2)
    page.set_content(PAGE % "")
    with pytest.raises(PortalChanged, match="does not show the attached file"):
        insite._attach(page, LINE)
    assert "Window_0_Declaratie_HrZ50_MultiFile_search" in caplog.text


def test_a_component_without_the_chooser_link_fails_and_says_so(page, caplog):
    page.set_default_timeout(500)
    page.set_content((PAGE % "").replace("kies bestanden", "choose"))
    with pytest.raises(PortalChanged, match="could not attach the photo"):
        insite._attach(page, LINE)
    assert "Window_0_Declaratie_HrZ50_MultiFile_search" in caplog.text
