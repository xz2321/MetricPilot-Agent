"""Tests for deterministic omnichannel retail demo dataset generator."""

from metric_pilot.scripts.seed_demo import generate_retail_demo_data


def test_demo_data_is_deterministic():
    first = generate_retail_demo_data(seed=202501)
    second = generate_retail_demo_data(seed=202501)
    assert first == second


def test_demo_data_integrity_and_march_anomaly():
    data = generate_retail_demo_data(seed=202501)
    assert set(data.keys()) == {
        "dim_channels",
        "dim_products",
        "dim_customers",
        "dim_campaigns",
        "fact_orders",
    }

    channels = {c["channel_id"]: c for c in data["dim_channels"]}
    products = {p["sku_id"]: p for p in data["dim_products"]}
    customers = {c["customer_id"]: c for c in data["dim_customers"]}
    campaigns = {c["campaign_id"]: c for c in data["dim_campaigns"]}

    assert len(channels) == 6
    assert len(products) == 24
    assert len(customers) == 300
    assert len(campaigns) == 6
    assert len(data["fact_orders"]) >= 2400

    march_gmv = 0.0
    feb_gmv = 0.0
    for order in data["fact_orders"]:
        assert "2025-01-01" <= order["order_date"] <= "2025-12-31"
        assert order["channel_id"] in channels
        assert order["sku_id"] in products
        assert order["customer_id"] in customers
        if order["campaign_id"] is not None:
            assert order["campaign_id"] in campaigns

        expected_net = round(order["gmv"] - order["refund_amount"], 2)
        assert order["net_sales"] == expected_net
        cost = round(products[order["sku_id"]]["cost_price"] * order["quantity"], 2)
        assert order["gross_profit"] == round(expected_net - cost, 2)

        if order["order_date"].startswith("2025-03"):
            march_gmv += order["gmv"]
        elif order["order_date"].startswith("2025-02"):
            feb_gmv += order["gmv"]

    assert march_gmv < feb_gmv
