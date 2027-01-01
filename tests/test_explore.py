from afas_declaraties.explore import summary


def test_summary_keeps_selectors_and_drops_values():
    data = {
        "url": "https://portal.example/claims?x=1",
        "title": "Claims",
        "links": [
            {"href": "https://portal.example/form?id=3#top", "text": "Form"},
            {"href": "https://elsewhere.example/x", "text": "Other"},
        ],
        "actions": [{"id": "Window_0_Actions_Save", "text": "Save"}],
        "references": [{"id": "Window_0_T_Code", "label": "Code", "value": "7"}],
        "fields": [
            {"tag": "input", "id": "Window_0_T_Amount", "type": "text", "value": "secret"},
            {"tag": "input", "id": "token", "type": "hidden", "value": "abc"},
        ],
    }
    out = summary(data, "portal.example")
    assert out["url"] == "/claims?x=1"
    assert out["links"] == [("/form?id=3", "Form")]
    assert out["references"] == [("Window_0_T_Code", "Code")]
    assert out["fields"] == [
        {"tag": "input", "id": "Window_0_T_Amount", "type": "text", "filled": True}
    ]
    assert "secret" not in repr(out)


def test_masked_keeps_words_and_hides_numbers():
    from afas_declaraties.explore import masked

    out = masked("Datum\tUren\n\n 12-01-2027\t8,00 \n")
    assert out == ["Datum\tUren", "99-99-9999\t9,99"]
