from labels import normalize_label


def test_strip_and_lowercase_labels():
    assert normalize_label("  New Order  ") == "new order"
    assert normalize_label("   ") == ""
