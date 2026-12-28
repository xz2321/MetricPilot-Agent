"""Tests verifying integrity and baked-in anomalies for ERP and B2B SaaS demo datasets."""

from metric_pilot.scripts.seed_industry_demos import (
    generate_erp_demo_data,
    generate_saas_demo_data,
)


def test_erp_demo_data_integrity_and_q3_anomaly() -> None:
    data = generate_erp_demo_data()
    assert len(data["dim_suppliers"]) == 12
    assert len(data["dim_warehouses"]) == 5
    assert len(data["dim_materials"]) == 24
    assert len(data["fact_purchase_orders"]) == 1800
    assert len(data["fact_inventory_snapshots"]) == 1440

    sup_ids = {s["supplier_id"] for s in data["dim_suppliers"]}
    wh_ids = {w["warehouse_id"] for w in data["dim_warehouses"]}
    mat_ids = {m["material_id"] for m in data["dim_materials"]}
    for po in data["fact_purchase_orders"]:
        assert po["supplier_id"] in sup_ids
        assert po["warehouse_id"] in wh_ids
        assert po["material_id"] in mat_ids

    crisis_pos = [
        p
        for p in data["fact_purchase_orders"]
        if p["supplier_id"] == "SUP003" and p["order_date"][:7] in {"2025-07", "2025-08"}
    ]
    normal_pos = [
        p
        for p in data["fact_purchase_orders"]
        if p["supplier_id"] != "SUP003"
    ]
    assert len(crisis_pos) >= 20
    crisis_otd = sum(1 for p in crisis_pos if p["is_on_time"]) / len(crisis_pos)
    normal_otd = sum(1 for p in normal_pos if p["is_on_time"]) / len(normal_pos)
    assert crisis_otd < normal_otd - 0.35

    crisis_defect = sum(p["defect_qty"] for p in crisis_pos) / sum(p["received_qty"] for p in crisis_pos)
    normal_defect = sum(p["defect_qty"] for p in normal_pos) / sum(p["received_qty"] for p in normal_pos)
    assert crisis_defect > normal_defect * 2.5


def test_saas_demo_data_integrity_and_q3_churn_anomaly() -> None:
    data = generate_saas_demo_data()
    assert len(data["dim_plans"]) == 4
    assert len(data["dim_accounts"]) == 240
    assert len(data["fact_subscriptions"]) > 1500
    assert len(data["fact_product_usage"]) == len(data["fact_subscriptions"])
    assert len(data["fact_support_tickets"]) > 500

    acc_map = {a["account_id"]: a for a in data["dim_accounts"]}
    plan_ids = {p["plan_id"] for p in data["dim_plans"]}
    for sub in data["fact_subscriptions"]:
        assert sub["account_id"] in acc_map
        assert sub["plan_id"] in plan_ids

    q3_target_tickets = [
        t
        for t in data["fact_support_tickets"]
        if t["created_date"][:7] in {"2025-07", "2025-08", "2025-09"}
        and acc_map[t["account_id"]]["industry"] == "先进制造"
        and acc_map[t["account_id"]]["company_size"] == "中腰部"
    ]
    other_tickets = [
        t
        for t in data["fact_support_tickets"]
        if not (
            t["created_date"][:7] in {"2025-07", "2025-08", "2025-09"}
            and acc_map[t["account_id"]]["industry"] == "先进制造"
            and acc_map[t["account_id"]]["company_size"] == "中腰部"
        )
    ]
    assert len(q3_target_tickets) >= 20
    q3_avg_hours = sum(t["resolution_hours"] for t in q3_target_tickets) / len(q3_target_tickets)
    other_avg_hours = sum(t["resolution_hours"] for t in other_tickets) / len(other_tickets)
    assert q3_avg_hours > other_avg_hours * 2.0
