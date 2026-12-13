from shipping import qualifies_for_free_shipping


def test_minimum_order_total():
    assert qualifies_for_free_shipping(50)
    assert not qualifies_for_free_shipping(49)
