"""Deterministic multi-industry demo dataset generators and seeders (Supply Chain ERP & B2B SaaS)."""

import argparse
import asyncio
import random
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, text

from metric_pilot.config.settings import Settings, get_settings
from metric_pilot.db.engine import DatabaseManager
from metric_pilot.db.models import (
    ColumnMetaModel,
    DataSourceModel,
    EnumValueIndexModel,
    KnowledgeBaseModel,
    MetadataVectorModel,
    MetricMetaModel,
    TableMetaModel,
)
from metric_pilot.retrieval.embeddings import create_embedding_provider

ERP_KB_ID = "supply_chain_erp"
ERP_DS_ID = "local_erp_dw"
ERP_SCHEMA = "dw_erp"

SAAS_KB_ID = "saas_metrics_demo"
SAAS_DS_ID = "local_saas_dw"
SAAS_SCHEMA = "dw_saas"


def generate_erp_demo_data(seed: int = 202502) -> dict[str, list[dict[str, Any]]]:
    """Generate 5 relational tables for Supply Chain & ERP operations with a Q3 chip delay anomaly."""
    rng = random.Random(seed)

    dim_suppliers = [
        {"supplier_id": "SUP001", "supplier_name": "华芯科技", "supplier_tier": "战略", "region": "华东", "category_focus": "核心芯片", "payment_terms_days": 60},
        {"supplier_id": "SUP002", "supplier_name": "精工智造", "supplier_tier": "战略", "region": "华东", "category_focus": "精密结构件", "payment_terms_days": 45},
        {"supplier_id": "SUP003", "supplier_name": "芯源半导体", "supplier_tier": "核心", "region": "华南", "category_focus": "核心芯片", "payment_terms_days": 45},
        {"supplier_id": "SUP004", "supplier_name": "天能动力", "supplier_tier": "战略", "region": "华东", "category_focus": "电池模组", "payment_terms_days": 60},
        {"supplier_id": "SUP005", "supplier_name": "蓝海精密", "supplier_tier": "核心", "region": "华南", "category_focus": "精密结构件", "payment_terms_days": 30},
        {"supplier_id": "SUP006", "supplier_name": "恒通包装", "supplier_tier": "普通", "region": "华北", "category_focus": "包装耗材", "payment_terms_days": 30},
        {"supplier_id": "SUP007", "supplier_name": "宏微电子", "supplier_tier": "核心", "region": "华东", "category_focus": "核心芯片", "payment_terms_days": 45},
        {"supplier_id": "SUP008", "supplier_name": "绿源电芯", "supplier_tier": "核心", "region": "华南", "category_focus": "电池模组", "payment_terms_days": 45},
        {"supplier_id": "SUP009", "supplier_name": "北方铝材", "supplier_tier": "普通", "region": "华北", "category_focus": "精密结构件", "payment_terms_days": 30},
        {"supplier_id": "SUP010", "supplier_name": "绿印环保", "supplier_tier": "普通", "region": "西南", "category_focus": "包装耗材", "payment_terms_days": 30},
        {"supplier_id": "SUP011", "supplier_name": "星科能源", "supplier_tier": "普通", "region": "西南", "category_focus": "电池模组", "payment_terms_days": 30},
        {"supplier_id": "SUP012", "supplier_name": "盛达包材", "supplier_tier": "核心", "region": "华南", "category_focus": "包装耗材", "payment_terms_days": 45},
    ]
    sup_by_cat: dict[str, list[dict[str, Any]]] = {}
    for s in dim_suppliers:
        sup_by_cat.setdefault(s["category_focus"], []).append(s)

    dim_warehouses = [
        {"warehouse_id": "WH01", "warehouse_name": "华东总仓", "region": "华东", "warehouse_type": "中心仓", "capacity_units": 120000},
        {"warehouse_id": "WH02", "warehouse_name": "华北枢纽仓", "region": "华北", "warehouse_type": "区域仓", "capacity_units": 75000},
        {"warehouse_id": "WH03", "warehouse_name": "华南中心仓", "region": "华南", "warehouse_type": "中心仓", "capacity_units": 100000},
        {"warehouse_id": "WH04", "warehouse_name": "西南区域仓", "region": "西南", "warehouse_type": "区域仓", "capacity_units": 55000},
        {"warehouse_id": "WH05", "warehouse_name": "上海前置仓", "region": "华东", "warehouse_type": "前置仓", "capacity_units": 30000},
    ]

    material_specs = [
        ("MAT001", "主控 SoC 芯片 A1", "核心芯片", 185.0, 1200, 14),
        ("MAT002", "蓝牙音频芯片 B5", "核心芯片", 68.0, 2000, 12),
        ("MAT003", "电源管理芯片 P3", "核心芯片", 42.0, 2500, 10),
        ("MAT004", "传感器阵列 S7", "核心芯片", 95.0, 1500, 14),
        ("MAT005", "低功耗 MCU M2", "核心芯片", 36.0, 2800, 10),
        ("MAT006", "存储闪存模组 F8", "核心芯片", 112.0, 1600, 12),
        ("MAT007", "CNC 铝合金中框", "精密结构件", 54.0, 1800, 9),
        ("MAT008", "钛合金表壳", "精密结构件", 88.0, 900, 12),
        ("MAT009", "声学腔体支架", "精密结构件", 24.0, 2600, 7),
        ("MAT010", "磁吸充电底座壳", "精密结构件", 19.0, 3000, 7),
        ("MAT011", "防水硅胶密封圈", "精密结构件", 6.5, 6000, 5),
        ("MAT012", "钢化玻璃面板", "精密结构件", 31.0, 2400, 8),
        ("MAT013", "高密锂电芯 420mAh", "电池模组", 28.0, 3200, 10),
        ("MAT014", "聚合物电池 850mAh", "电池模组", 44.0, 2000, 11),
        ("MAT015", "快充保护板 PCM", "电池模组", 15.0, 3500, 8),
        ("MAT016", "无线充电线圈", "电池模组", 22.0, 2800, 8),
        ("MAT017", "双电芯电源包", "电池模组", 76.0, 1200, 12),
        ("MAT018", "温控 NTC 模组", "电池模组", 8.5, 4500, 6),
        ("MAT019", "高端磁吸礼盒", "包装耗材", 11.0, 4000, 5),
        ("MAT020", "环保纸浆内托", "包装耗材", 4.2, 6500, 4),
        ("MAT021", "瓦楞运输外箱", "包装耗材", 5.8, 5500, 4),
        ("MAT022", "防静电保护袋", "包装耗材", 0.9, 12000, 3),
        ("MAT023", "多语言说明书", "包装耗材", 2.1, 8000, 4),
        ("MAT024", "防伪溯源标签", "包装耗材", 0.6, 15000, 3),
    ]
    dim_materials = [
        {
            "material_id": mid,
            "material_name": name,
            "category": cat,
            "unit_cost": cost,
            "safety_stock": ss,
            "lead_time_days": lt,
        }
        for mid, name, cat, cost, ss, lt in material_specs
    ]

    fact_purchase_orders: list[dict[str, Any]] = []
    po_seq = 1
    monthly_inbound: dict[tuple[str, str, str], int] = {}

    for month in range(1, 13):
        days_in_month = 28 if month == 2 else (30 if month in {4, 6, 9, 11} else 31)
        orders_this_month = 150
        for _ in range(orders_this_month):
            mat = rng.choice(dim_materials)
            cat = mat["category"]
            candidates = sup_by_cat[cat]
            if cat == "核心芯片" and month in {7, 8}:
                sup = rng.choices(candidates, weights=[0.25, 0.55, 0.20], k=1)[0]
            elif cat == "核心芯片" and month >= 9:
                sup = rng.choices(candidates, weights=[0.35, 0.15, 0.50], k=1)[0]
            else:
                sup = rng.choice(candidates)

            if sup["supplier_id"] == "SUP003" and month in {7, 8}:
                wh = rng.choices(dim_warehouses, weights=[0.18, 0.10, 0.54, 0.10, 0.08], k=1)[0]
            else:
                wh = rng.choices(dim_warehouses, weights=[0.28, 0.18, 0.26, 0.16, 0.12], k=1)[0]

            ord_day = rng.randint(1, days_in_month)
            ord_date = date(2025, month, ord_day)
            expected_date = ord_date + timedelta(days=mat["lead_time_days"])

            # Baked-in Q3 supply crunch anomaly for SUP003 + 核心芯片 + WH03
            is_crisis = (
                sup["supplier_id"] == "SUP003"
                and month in {7, 8}
                and cat == "核心芯片"
            )
            if is_crisis:
                delay_days = rng.randint(5, 14) if rng.random() < 0.72 else rng.randint(0, 2)
                defect_rate = rng.uniform(0.038, 0.082)
                fill_ratio = rng.uniform(0.76, 0.94)
            else:
                if rng.random() < 0.08:
                    delay_days = rng.randint(1, 5)
                else:
                    delay_days = rng.randint(-2, 0)
                defect_rate = rng.uniform(0.004, 0.020)
                fill_ratio = rng.uniform(0.95, 1.0)

            actual_date = expected_date + timedelta(days=delay_days)
            base_qty = max(80, int(mat["safety_stock"] * rng.uniform(0.18, 0.52)))
            received_qty = max(1, int(round(base_qty * fill_ratio)))
            defect_qty = int(round(received_qty * defect_rate))
            unit_price = round(mat["unit_cost"] * rng.uniform(0.97, 1.04), 2)
            po_amount = round(base_qty * unit_price, 2)
            is_on_time = delay_days <= 0
            status = "延期入库" if delay_days > 0 else ("质检异常" if defect_qty / max(1, received_qty) > 0.035 else "按时入库")

            fact_purchase_orders.append(
                {
                    "po_id": f"PO2025{po_seq:05d}",
                    "order_date": ord_date.isoformat(),
                    "expected_date": expected_date.isoformat(),
                    "actual_delivery_date": actual_date.isoformat(),
                    "supplier_id": sup["supplier_id"],
                    "warehouse_id": wh["warehouse_id"],
                    "material_id": mat["material_id"],
                    "order_qty": base_qty,
                    "received_qty": received_qty,
                    "defect_qty": defect_qty,
                    "unit_price": unit_price,
                    "po_amount": po_amount,
                    "delay_days": max(0, delay_days),
                    "is_on_time": is_on_time,
                    "status": status,
                }
            )
            m_key = (f"2025-{month:02d}", wh["warehouse_id"], mat["material_id"])
            monthly_inbound[m_key] = monthly_inbound.get(m_key, 0) + received_qty
            po_seq += 1

    fact_inventory_snapshots: list[dict[str, Any]] = []
    snap_seq = 1
    for month in range(1, 13):
        m_str = f"2025-{month:02d}"
        for wh in dim_warehouses:
            wh_scale = 1.2 if wh["warehouse_type"] == "中心仓" else (0.75 if wh["warehouse_type"] == "区域仓" else 0.45)
            for mat in dim_materials:
                ss_qty = max(100, int(round(mat["safety_stock"] * wh_scale * 0.4)))
                inbound = monthly_inbound.get((m_str, wh["warehouse_id"], mat["material_id"]), 0)
                outbound = max(40, int(round(ss_qty * rng.uniform(0.55, 0.95))))
                is_wh03_chip_crisis = (
                    wh["warehouse_id"] == "WH03"
                    and mat["category"] == "核心芯片"
                    and month in {7, 8}
                )
                if is_wh03_chip_crisis:
                    on_hand = max(0, int(round(ss_qty * rng.uniform(0.25, 0.65))))
                    stockout_days = rng.randint(5, 13)
                    turnover_days = round(rng.uniform(42.0, 62.0), 1)
                else:
                    on_hand = int(round(ss_qty * rng.uniform(0.85, 1.85)))
                    stockout_days = rng.randint(0, 2) if on_hand < ss_qty else 0
                    turnover_days = round(rng.uniform(18.0, 36.0), 1)
                inv_value = round(on_hand * mat["unit_cost"], 2)
                fact_inventory_snapshots.append(
                    {
                        "snapshot_id": f"INV{snap_seq:05d}",
                        "snapshot_month": m_str,
                        "warehouse_id": wh["warehouse_id"],
                        "material_id": mat["material_id"],
                        "on_hand_qty": on_hand,
                        "safety_stock_qty": ss_qty,
                        "stockout_days": stockout_days,
                        "inbound_qty": inbound,
                        "outbound_qty": outbound,
                        "inventory_value": inv_value,
                        "turnover_days": turnover_days,
                    }
                )
                snap_seq += 1

    return {
        "dim_suppliers": dim_suppliers,
        "dim_warehouses": dim_warehouses,
        "dim_materials": dim_materials,
        "fact_purchase_orders": fact_purchase_orders,
        "fact_inventory_snapshots": fact_inventory_snapshots,
    }


def generate_saas_demo_data(seed: int = 202503) -> dict[str, list[dict[str, Any]]]:
    """Generate 5 relational tables for B2B SaaS subscriptions with a Q3 churn/ticket spike."""
    rng = random.Random(seed)

    dim_plans = [
        {"plan_id": "PL01", "plan_name": "基础版", "billing_cycle": "月付", "list_mrr": 1200.0, "seat_limit": 10},
        {"plan_id": "PL02", "plan_name": "专业版", "billing_cycle": "月付", "list_mrr": 3800.0, "seat_limit": 30},
        {"plan_id": "PL03", "plan_name": "企业版", "billing_cycle": "年付折算", "list_mrr": 9800.0, "seat_limit": 100},
        {"plan_id": "PL04", "plan_name": "旗舰定制版", "billing_cycle": "年付折算", "list_mrr": 24000.0, "seat_limit": 300},
    ]
    plan_map = {p["plan_id"]: p for p in dim_plans}

    industries = ["零售消费", "先进制造", "互联网科技", "金融服务", "医疗健康"]
    sizes = ["SMB", "中腰部", "KA大客户"]
    regions = ["华东", "华北", "华南", "西南"]
    channels = ["官网自然流量", "SEM投放", "渠道代理", "大客户直销"]
    csms = ["林致远", "陈思琪", "王海涛", "周敏", "赵子墨", "孙语桐"]

    dim_accounts: list[dict[str, Any]] = []
    for i in range(1, 241):
        size = rng.choices(sizes, weights=[0.44, 0.36, 0.20], k=1)[0]
        industry = rng.choices(industries, weights=[0.24, 0.24, 0.22, 0.16, 0.14], k=1)[0]
        reg_year = 2023 if i <= 70 else (2024 if i <= 185 else 2025)
        reg_month = rng.randint(1, 12) if reg_year < 2025 else rng.randint(1, 10)
        reg_day = rng.randint(1, 28)
        signup_dt = date(reg_year, reg_month, reg_day)
        dim_accounts.append(
            {
                "account_id": f"ACC{i:04d}",
                "company_name": f"{industry[:2]}示例企业-{i:03d}",
                "industry": industry,
                "company_size": size,
                "region": rng.choices(regions, weights=[0.38, 0.26, 0.24, 0.12], k=1)[0],
                "signup_date": signup_dt.isoformat(),
                "signup_cohort": signup_dt.strftime("%Y-%m"),
                "acquisition_channel": rng.choices(channels, weights=[0.28, 0.25, 0.22, 0.25], k=1)[0],
                "csm_owner": rng.choice(csms),
            }
        )

    fact_subscriptions: list[dict[str, Any]] = []
    fact_product_usage: list[dict[str, Any]] = []
    fact_support_tickets: list[dict[str, Any]] = []

    sub_seq = 1
    usage_seq = 1
    ticket_seq = 1

    for acc in dim_accounts:
        s_year, s_month, _ = [int(x) for x in acc["signup_date"].split("-")]
        start_month = 1 if s_year < 2025 else s_month
        if acc["company_size"] == "SMB":
            plan_id = rng.choices(["PL01", "PL02"], weights=[0.70, 0.30], k=1)[0]
        elif acc["company_size"] == "中腰部":
            plan_id = rng.choices(["PL02", "PL03"], weights=[0.55, 0.45], k=1)[0]
        else:
            plan_id = rng.choices(["PL03", "PL04"], weights=[0.45, 0.55], k=1)[0]

        current_mrr = round(plan_map[plan_id]["list_mrr"] * rng.uniform(0.92, 1.15), 2)
        seats = max(5, int(round(plan_map[plan_id]["seat_limit"] * rng.uniform(0.6, 1.0))))
        churned = False

        for month in range(start_month, 13):
            if churned:
                break
            m_str = f"2025-{month:02d}"
            bill_date = date(2025, month, min(28, int(acc["signup_date"].split("-")[2])))
            is_new = s_year == 2025 and month == s_month

            # Baked-in Q3 anomaly: 中腰部 + 先进制造 sync outage tickets -> health drops -> churn spikes
            is_q3_affected = (
                acc["industry"] == "先进制造"
                and acc["company_size"] == "中腰部"
                and month in {7, 8, 9}
            )
            if is_q3_affected:
                weekly_active = round(rng.uniform(0.28, 0.52), 3)
                health = round(rng.uniform(36.0, 56.0), 1)
                feature_score = round(rng.uniform(38.0, 58.0), 1)
                api_calls = rng.randint(1800, 6500)
                exports = rng.randint(4, 18)
                t_count = rng.choices([2, 3, 4], weights=[0.45, 0.35, 0.20], k=1)[0]
                churn_prob = 0.24 if month in {8, 9} else 0.08
            else:
                weekly_active = round(rng.uniform(0.58, 0.92), 3)
                health = round(rng.uniform(68.0, 95.0), 1)
                feature_score = round(rng.uniform(62.0, 94.0), 1)
                api_calls = rng.randint(8000, 48000)
                exports = rng.randint(16, 95)
                t_count = rng.choices([0, 1, 2], weights=[0.62, 0.30, 0.08], k=1)[0]
                churn_prob = 0.012 if acc["company_size"] == "KA大客户" else 0.024

            for _ in range(t_count):
                if is_q3_affected:
                    cat = rng.choices(
                        ["数据同步异常", "性能卡顿", "权限配置", "新需求咨询", "账单问题"],
                        weights=[0.62, 0.18, 0.10, 0.06, 0.04],
                        k=1,
                    )[0]
                    prio = rng.choices(["P0", "P1", "P2"], weights=[0.35, 0.45, 0.20], k=1)[0]
                    res_hours = round(rng.uniform(14.0, 32.0), 1)
                    csat = round(rng.uniform(2.1, 3.4), 1)
                else:
                    cat = rng.choices(
                        ["数据同步异常", "性能卡顿", "权限配置", "新需求咨询", "账单问题"],
                        weights=[0.12, 0.14, 0.24, 0.34, 0.16],
                        k=1,
                    )[0]
                    prio = rng.choices(["P0", "P1", "P2"], weights=[0.06, 0.28, 0.66], k=1)[0]
                    res_hours = round(rng.uniform(2.0, 10.5), 1)
                    csat = round(rng.uniform(3.9, 4.9), 1)
                t_date = date(2025, month, rng.randint(1, 28))
                fact_support_tickets.append(
                    {
                        "ticket_id": f"TK{ticket_seq:05d}",
                        "created_date": t_date.isoformat(),
                        "account_id": acc["account_id"],
                        "category": cat,
                        "priority": prio,
                        "resolution_hours": res_hours,
                        "csat_score": csat,
                    }
                )
                ticket_seq += 1

            expansion = 0.0
            contraction = 0.0
            churned_mrr = 0.0
            is_churned = False

            if not is_new and rng.random() < churn_prob:
                is_churned = True
                churned_mrr = current_mrr
                churned = True
                billed_mrr = 0.0
            else:
                if not is_new and not is_q3_affected and rng.random() < 0.09:
                    expansion = round(current_mrr * rng.uniform(0.10, 0.28), 2)
                    current_mrr = round(current_mrr + expansion, 2)
                    seats += rng.randint(2, 12)
                elif not is_new and rng.random() < (0.14 if is_q3_affected else 0.03):
                    contraction = round(current_mrr * rng.uniform(0.08, 0.18), 2)
                    current_mrr = round(max(600.0, current_mrr - contraction), 2)
                billed_mrr = current_mrr

            fact_subscriptions.append(
                {
                    "sub_bill_id": f"BILL{sub_seq:05d}",
                    "billing_month": m_str,
                    "bill_date": bill_date.isoformat(),
                    "account_id": acc["account_id"],
                    "plan_id": plan_id,
                    "mrr": billed_mrr,
                    "arr": round(billed_mrr * 12.0, 2),
                    "seats_purchased": seats,
                    "expansion_mrr": expansion,
                    "contraction_mrr": contraction,
                    "churned_mrr": churned_mrr,
                    "is_churned": is_churned,
                    "is_new_logo": is_new,
                }
            )
            fact_product_usage.append(
                {
                    "usage_id": f"USG{usage_seq:05d}",
                    "usage_month": m_str,
                    "account_id": acc["account_id"],
                    "active_users": max(1, int(round(seats * weekly_active))),
                    "weekly_active_rate": weekly_active,
                    "api_calls": api_calls,
                    "report_exports": exports,
                    "feature_adoption_score": feature_score,
                    "health_score": health,
                }
            )
            sub_seq += 1
            usage_seq += 1

    return {
        "dim_plans": dim_plans,
        "dim_accounts": dim_accounts,
        "fact_subscriptions": fact_subscriptions,
        "fact_product_usage": fact_product_usage,
        "fact_support_tickets": fact_support_tickets,
    }


def _col_spec(
    kb_id: str,
    tbl: str,
    name: str,
    data_type: str,
    role: str,
    desc: str,
    aliases: list[str],
    rows: list[dict[str, Any]],
    *,
    is_enum: bool = False,
    fk: str | None = None,
) -> dict[str, Any]:
    vals = [r.get(name) for r in rows]
    non_null = [v for v in vals if v is not None]
    uniq = list(dict.fromkeys(str(v) for v in non_null))
    return {
        "id": f"{kb_id}.{tbl}.{name}",
        "table_id": f"{kb_id}.{tbl}",
        "table_name": tbl,
        "name": name,
        "data_type": data_type,
        "role": role,
        "description": desc,
        "aliases": aliases,
        "sample_values": uniq[:6],
        "cardinality": len(uniq),
        "null_ratio": round(1.0 - len(non_null) / max(1, len(vals)), 4),
        "is_enum_indexed": is_enum,
        "enum_values": uniq[:40] if is_enum else [],
        "references_column_id": fk,
    }


async def _seed_generic_kb(
    db: DatabaseManager,
    embedding_provider: Any,
    *,
    kb_id: str,
    kb_name: str,
    kb_desc: str,
    ds_id: str,
    ds_name: str,
    schema: str,
    ddl_statements: list[str],
    insert_specs: list[tuple[str, str, list[dict[str, Any]]]],
    tables_meta: list[dict[str, Any]],
    columns_meta: list[dict[str, Any]],
    metrics_meta: list[dict[str, Any]],
) -> dict[str, Any]:
    async with db.session() as session:
        async with session.begin():
            await session.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
            for tbl_name, _, _ in reversed(insert_specs):
                await session.execute(text(f"DROP TABLE IF EXISTS {schema}.{tbl_name} CASCADE"))
            for stmt in ddl_statements:
                await session.execute(text(stmt))
            for _, insert_sql, rows in insert_specs:
                if rows:
                    date_fields = {
                        k
                        for k in rows[0].keys()
                        if k.endswith("_date")
                    }
                    prepared = (
                        [
                            {
                                k: (
                                    date.fromisoformat(v)
                                    if k in date_fields and isinstance(v, str)
                                    else v
                                )
                                for k, v in row.items()
                            }
                            for row in rows
                        ]
                        if date_fields
                        else rows
                    )
                    await session.execute(text(insert_sql), prepared)

    vector_specs: list[dict[str, Any]] = []
    for tbl in tables_meta:
        vector_specs.append(
            {
                "id": f"table::{tbl['id']}::desc",
                "entity_type": "table",
                "entity_id": tbl["id"],
                "table_name": tbl["name"],
                "content": f"表 {tbl['name']} ({tbl['role']}): {tbl['description']}",
            }
        )
    for col in columns_meta:
        alias_part = f" 别名: {' '.join(col['aliases'])}" if col["aliases"] else ""
        vector_specs.append(
            {
                "id": f"col::{col['id']}::desc",
                "entity_type": "column",
                "entity_id": col["id"],
                "table_name": col["table_name"],
                "content": f"表 {col['table_name']} 字段 {col['name']}{alias_part}: {col['description']}",
            }
        )
    for m in metrics_meta:
        alias_part = f" 别名: {' '.join(m['aliases'])}" if m["aliases"] else ""
        vector_specs.append(
            {
                "id": f"metric::{m['id']}::desc",
                "entity_type": "metric",
                "entity_id": m["id"],
                "table_name": "",
                "content": f"指标 {m['name']}{alias_part}: {m['description']}",
            }
        )

    embeddings = await embedding_provider.embed_documents([v["content"] for v in vector_specs])

    async with db.session() as session:
        async with session.begin():
            ds = await session.get(DataSourceModel, ds_id)
            if ds is None:
                session.add(
                    DataSourceModel(
                        id=ds_id,
                        name=ds_name,
                        kind="local_dw",
                        dialect="postgres",
                        schema_name=schema,
                        is_read_only=True,
                    )
                )
            kb = await session.get(KnowledgeBaseModel, kb_id)
            if kb is None:
                session.add(
                    KnowledgeBaseModel(
                        id=kb_id,
                        name=kb_name,
                        description=kb_desc,
                        datasource_id=ds_id,
                        visibility="public",
                    )
                )
            await session.flush()

            await session.execute(delete(MetadataVectorModel).where(MetadataVectorModel.knowledge_base_id == kb_id))
            await session.execute(delete(EnumValueIndexModel).where(EnumValueIndexModel.knowledge_base_id == kb_id))
            await session.execute(delete(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == kb_id))
            await session.execute(delete(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == kb_id))
            await session.execute(delete(TableMetaModel).where(TableMetaModel.knowledge_base_id == kb_id))
            await session.flush()

            for tbl in tables_meta:
                session.add(
                    TableMetaModel(
                        id=tbl["id"],
                        knowledge_base_id=kb_id,
                        name=tbl["name"],
                        role=tbl["role"],
                        description=tbl["description"],
                        row_count=tbl["row_count"],
                        time_column=tbl["time_column"],
                        min_date=tbl["min_date"],
                        max_date=tbl["max_date"],
                        profile_json={"source": "seed_industry_demos"},
                    )
                )
            await session.flush()
            for col in columns_meta:
                session.add(
                    ColumnMetaModel(
                        id=col["id"],
                        knowledge_base_id=kb_id,
                        table_id=col["table_id"],
                        name=col["name"],
                        data_type=col["data_type"],
                        role=col["role"],
                        description=col["description"],
                        aliases=col["aliases"],
                        sample_values=col["sample_values"],
                        cardinality=col["cardinality"],
                        null_ratio=col["null_ratio"],
                        is_enum_indexed=col["is_enum_indexed"],
                        references_column_id=col["references_column_id"],
                    )
                )
            await session.flush()
            for m in metrics_meta:
                session.add(
                    MetricMetaModel(
                        id=m["id"],
                        knowledge_base_id=kb_id,
                        name=m["name"],
                        aliases=m["aliases"],
                        description=m["description"],
                        formula_sql=m["formula_sql"],
                        dependent_columns=m["dependent_columns"],
                        is_default=m["is_default"],
                    )
                )
            for spec, vec in zip(vector_specs, embeddings, strict=True):
                session.add(
                    MetadataVectorModel(
                        id=spec["id"],
                        knowledge_base_id=kb_id,
                        entity_type=spec["entity_type"],
                        entity_id=spec["entity_id"],
                        table_name=spec["table_name"],
                        content=spec["content"],
                        embedding=vec,
                        metadata_json={},
                    )
                )
            enum_count = 0
            for col in columns_meta:
                if col["is_enum_indexed"]:
                    for val in col["enum_values"]:
                        session.add(
                            EnumValueIndexModel(
                                knowledge_base_id=kb_id,
                                table_name=col["table_name"],
                                column_name=col["name"],
                                column_id=col["id"],
                                value_text=val,
                            )
                        )
                        enum_count += 1

    return {
        "kb_id": kb_id,
        "schema": schema,
        "tables": len(tables_meta),
        "columns": len(columns_meta),
        "metrics": len(metrics_meta),
        "vectors": len(vector_specs),
        "enum_values": enum_count,
    }


async def seed_erp(db: DatabaseManager, embedding_provider: Any) -> dict[str, Any]:
    data = generate_erp_demo_data()
    s = ERP_SCHEMA
    ddl = [
        f"CREATE TABLE {s}.dim_suppliers (supplier_id TEXT PRIMARY KEY, supplier_name TEXT NOT NULL, supplier_tier TEXT NOT NULL, region TEXT NOT NULL, category_focus TEXT NOT NULL, payment_terms_days INT NOT NULL)",
        f"CREATE TABLE {s}.dim_warehouses (warehouse_id TEXT PRIMARY KEY, warehouse_name TEXT NOT NULL, region TEXT NOT NULL, warehouse_type TEXT NOT NULL, capacity_units INT NOT NULL)",
        f"CREATE TABLE {s}.dim_materials (material_id TEXT PRIMARY KEY, material_name TEXT NOT NULL, category TEXT NOT NULL, unit_cost DOUBLE PRECISION NOT NULL, safety_stock INT NOT NULL, lead_time_days INT NOT NULL)",
        f"CREATE TABLE {s}.fact_purchase_orders (po_id TEXT PRIMARY KEY, order_date DATE NOT NULL, expected_date DATE NOT NULL, actual_delivery_date DATE NOT NULL, supplier_id TEXT REFERENCES {s}.dim_suppliers(supplier_id), warehouse_id TEXT REFERENCES {s}.dim_warehouses(warehouse_id), material_id TEXT REFERENCES {s}.dim_materials(material_id), order_qty INT NOT NULL, received_qty INT NOT NULL, defect_qty INT NOT NULL, unit_price DOUBLE PRECISION NOT NULL, po_amount DOUBLE PRECISION NOT NULL, delay_days INT NOT NULL, is_on_time BOOLEAN NOT NULL, status TEXT NOT NULL)",
        f"CREATE TABLE {s}.fact_inventory_snapshots (snapshot_id TEXT PRIMARY KEY, snapshot_month TEXT NOT NULL, warehouse_id TEXT REFERENCES {s}.dim_warehouses(warehouse_id), material_id TEXT REFERENCES {s}.dim_materials(material_id), on_hand_qty INT NOT NULL, safety_stock_qty INT NOT NULL, stockout_days INT NOT NULL, inbound_qty INT NOT NULL, outbound_qty INT NOT NULL, inventory_value DOUBLE PRECISION NOT NULL, turnover_days DOUBLE PRECISION NOT NULL)",
    ]
    inserts = [
        ("dim_suppliers", f"INSERT INTO {s}.dim_suppliers VALUES (:supplier_id, :supplier_name, :supplier_tier, :region, :category_focus, :payment_terms_days)", data["dim_suppliers"]),
        ("dim_warehouses", f"INSERT INTO {s}.dim_warehouses VALUES (:warehouse_id, :warehouse_name, :region, :warehouse_type, :capacity_units)", data["dim_warehouses"]),
        ("dim_materials", f"INSERT INTO {s}.dim_materials VALUES (:material_id, :material_name, :category, :unit_cost, :safety_stock, :lead_time_days)", data["dim_materials"]),
        ("fact_purchase_orders", f"INSERT INTO {s}.fact_purchase_orders VALUES (:po_id, CAST(:order_date AS DATE), CAST(:expected_date AS DATE), CAST(:actual_delivery_date AS DATE), :supplier_id, :warehouse_id, :material_id, :order_qty, :received_qty, :defect_qty, :unit_price, :po_amount, :delay_days, :is_on_time, :status)", data["fact_purchase_orders"]),
        ("fact_inventory_snapshots", f"INSERT INTO {s}.fact_inventory_snapshots VALUES (:snapshot_id, :snapshot_month, :warehouse_id, :material_id, :on_hand_qty, :safety_stock_qty, :stockout_days, :inbound_qty, :outbound_qty, :inventory_value, :turnover_days)", data["fact_inventory_snapshots"]),
    ]
    tables_meta = [
        {"id": f"{ERP_KB_ID}.dim_suppliers", "name": "dim_suppliers", "role": "dimension", "description": "供应商主数据表，含分层、区域与主供品类", "row_count": len(data["dim_suppliers"]), "time_column": None, "min_date": None, "max_date": None},
        {"id": f"{ERP_KB_ID}.dim_warehouses", "name": "dim_warehouses", "role": "dimension", "description": "仓库主数据表，含中心仓、区域仓与前置仓", "row_count": len(data["dim_warehouses"]), "time_column": None, "min_date": None, "max_date": None},
        {"id": f"{ERP_KB_ID}.dim_materials", "name": "dim_materials", "role": "dimension", "description": "物料 SKU 字典表，含分类、标准成本与安全库存", "row_count": len(data["dim_materials"]), "time_column": None, "min_date": None, "max_date": None},
        {"id": f"{ERP_KB_ID}.fact_purchase_orders", "name": "fact_purchase_orders", "role": "fact", "description": "2025年采购订单与交付质检事实表（记录准时率、延期天数与不良数）", "row_count": len(data["fact_purchase_orders"]), "time_column": "order_date", "min_date": "2025-01-01", "max_date": "2025-12-31"},
        {"id": f"{ERP_KB_ID}.fact_inventory_snapshots", "name": "fact_inventory_snapshots", "role": "fact", "description": "2025年月度分仓物料库存快照表（含在手库存、缺货天数与周转天数）", "row_count": len(data["fact_inventory_snapshots"]), "time_column": "snapshot_month", "min_date": "2025-01", "max_date": "2025-12"},
    ]
    k = ERP_KB_ID
    cols_meta = [
        _col_spec(k, "dim_suppliers", "supplier_id", "text", "pk", "供应商编码", ["供应商ID"], data["dim_suppliers"]),
        _col_spec(k, "dim_suppliers", "supplier_name", "text", "dimension", "供应商名称", ["供应商"], data["dim_suppliers"], is_enum=True),
        _col_spec(k, "dim_suppliers", "supplier_tier", "text", "dimension", "供应商等级（战略/核心/普通）", ["等级"], data["dim_suppliers"], is_enum=True),
        _col_spec(k, "dim_suppliers", "region", "text", "dimension", "供应商所属大区", ["区域"], data["dim_suppliers"], is_enum=True),
        _col_spec(k, "dim_suppliers", "category_focus", "text", "dimension", "主供物料品类", ["主供品类"], data["dim_suppliers"], is_enum=True),
        _col_spec(k, "dim_suppliers", "payment_terms_days", "integer", "measure", "账期天数", ["账期"], data["dim_suppliers"]),
        _col_spec(k, "dim_warehouses", "warehouse_id", "text", "pk", "仓库编码", ["仓库ID"], data["dim_warehouses"]),
        _col_spec(k, "dim_warehouses", "warehouse_name", "text", "dimension", "仓库名称", ["仓库"], data["dim_warehouses"], is_enum=True),
        _col_spec(k, "dim_warehouses", "region", "text", "dimension", "仓库所在区域", ["大区"], data["dim_warehouses"], is_enum=True),
        _col_spec(k, "dim_warehouses", "warehouse_type", "text", "dimension", "仓库类型（中心仓/区域仓/前置仓）", ["仓类型"], data["dim_warehouses"], is_enum=True),
        _col_spec(k, "dim_warehouses", "capacity_units", "integer", "measure", "库容上限（件）", ["库容"], data["dim_warehouses"]),
        _col_spec(k, "dim_materials", "material_id", "text", "pk", "物料编码", ["物料ID"], data["dim_materials"]),
        _col_spec(k, "dim_materials", "material_name", "text", "dimension", "物料名称", ["物料"], data["dim_materials"], is_enum=True),
        _col_spec(k, "dim_materials", "category", "text", "dimension", "物料品类（核心芯片/精密结构件/电池模组/包装耗材）", ["物料分类", "品类"], data["dim_materials"], is_enum=True),
        _col_spec(k, "dim_materials", "unit_cost", "double", "measure", "标准单位成本（元）", ["单价", "成本"], data["dim_materials"]),
        _col_spec(k, "dim_materials", "safety_stock", "integer", "measure", "安全库存基准", ["安全库存"], data["dim_materials"]),
        _col_spec(k, "dim_materials", "lead_time_days", "integer", "measure", "标准交付周期（天）", ["交期"], data["dim_materials"]),
        _col_spec(k, "fact_purchase_orders", "po_id", "text", "pk", "采购单号", ["PO单号"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "order_date", "date", "time", "下单日期", ["采购日期"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "expected_date", "date", "time", "承诺交货日期", ["预计到货日期"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "actual_delivery_date", "date", "time", "实际到货日期", ["到货日期"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "supplier_id", "text", "fk", "关联供应商编码", [], data["fact_purchase_orders"], fk=f"{k}.dim_suppliers.supplier_id"),
        _col_spec(k, "fact_purchase_orders", "warehouse_id", "text", "fk", "收货仓库编码", [], data["fact_purchase_orders"], fk=f"{k}.dim_warehouses.warehouse_id"),
        _col_spec(k, "fact_purchase_orders", "material_id", "text", "fk", "采购物料编码", [], data["fact_purchase_orders"], fk=f"{k}.dim_materials.material_id"),
        _col_spec(k, "fact_purchase_orders", "order_qty", "integer", "measure", "订购数量", ["采购数量"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "received_qty", "integer", "measure", "实收数量", ["到货数量"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "defect_qty", "integer", "measure", "质检不良数量", ["不良数"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "unit_price", "double", "measure", "采购成交单价（元）", ["成交单价"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "po_amount", "double", "measure", "采购订单金额（元）", ["采购额", "PO金额"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "delay_days", "integer", "measure", "交付延期天数（准时为0）", ["延期天数"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "is_on_time", "boolean", "dimension", "是否准时交付", ["准时标志"], data["fact_purchase_orders"]),
        _col_spec(k, "fact_purchase_orders", "status", "text", "dimension", "订单交付状态（按时入库/延期入库/质检异常）", ["采购状态"], data["fact_purchase_orders"], is_enum=True),
        _col_spec(k, "fact_inventory_snapshots", "snapshot_id", "text", "pk", "快照ID", [], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "snapshot_month", "text", "time", "库存快照月份（YYYY-MM）", ["月份"], data["fact_inventory_snapshots"], is_enum=True),
        _col_spec(k, "fact_inventory_snapshots", "warehouse_id", "text", "fk", "仓库编码", [], data["fact_inventory_snapshots"], fk=f"{k}.dim_warehouses.warehouse_id"),
        _col_spec(k, "fact_inventory_snapshots", "material_id", "text", "fk", "物料编码", [], data["fact_inventory_snapshots"], fk=f"{k}.dim_materials.material_id"),
        _col_spec(k, "fact_inventory_snapshots", "on_hand_qty", "integer", "measure", "月末在手库存量", ["库存数量"], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "safety_stock_qty", "integer", "measure", "仓库安全库存量", ["安全库存"], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "stockout_days", "integer", "measure", "当月缺货天数", ["缺货天数"], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "inbound_qty", "integer", "measure", "当月入库数量", ["入库量"], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "outbound_qty", "integer", "measure", "当月领用出库数量", ["出库量"], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "inventory_value", "double", "measure", "库存货值（元）", ["库存金额"], data["fact_inventory_snapshots"]),
        _col_spec(k, "fact_inventory_snapshots", "turnover_days", "double", "measure", "库存周转天数", ["周转天数"], data["fact_inventory_snapshots"]),
    ]
    metrics_meta = [
        {"id": f"{k}.po_amount", "name": "采购总额", "aliases": ["PO总额", "采购金额", "purchase_amount"], "description": "采购订单总金额之和（元）。", "formula_sql": "SUM(po_amount)", "dependent_columns": ["fact_purchase_orders.po_amount"], "is_default": True},
        {"id": f"{k}.otd_rate", "name": "准时交付率", "aliases": ["OTD", "交付准时率", "otd_rate"], "description": "准时到货采购单数占总采购单数的百分比。", "formula_sql": "ROUND(100.0 * AVG(CASE WHEN is_on_time THEN 1.0 ELSE 0.0 END), 2)", "dependent_columns": ["fact_purchase_orders.is_on_time"], "is_default": True},
        {"id": f"{k}.defect_rate", "name": "质检不良率", "aliases": ["不良率", "次品率", "defect_rate"], "description": "质检不良数量占实收总数量的百分比。", "formula_sql": "ROUND(100.0 * SUM(defect_qty) / NULLIF(SUM(received_qty), 0), 2)", "dependent_columns": ["fact_purchase_orders.defect_qty", "fact_purchase_orders.received_qty"], "is_default": False},
        {"id": f"{k}.avg_delay_days", "name": "平均交付延迟天数", "aliases": ["延期天数", "平均延期"], "description": "采购订单平均延期交付天数（准时计为0）。", "formula_sql": "ROUND(AVG(delay_days)::numeric, 2)", "dependent_columns": ["fact_purchase_orders.delay_days"], "is_default": False},
        {"id": f"{k}.inventory_value", "name": "库存货值", "aliases": ["库存总额", "库存金额", "inventory_value"], "description": "分仓物料在手库存货值总额（元）。", "formula_sql": "SUM(inventory_value)", "dependent_columns": ["fact_inventory_snapshots.inventory_value"], "is_default": True},
        {"id": f"{k}.avg_turnover_days", "name": "平均库存周转天数", "aliases": ["周转天数", "turnover_days"], "description": "分仓物料库存平均周转天数。", "formula_sql": "ROUND(AVG(turnover_days)::numeric, 1)", "dependent_columns": ["fact_inventory_snapshots.turnover_days"], "is_default": False},
    ]
    return await _seed_generic_kb(
        db,
        embedding_provider,
        kb_id=ERP_KB_ID,
        kb_name="供应链与ERP运营数据",
        kb_desc="涵盖2025年采购订单、供应商分层、质检交付(OTD/不良率)及分仓物料库存周转快照，内置Q3华南芯片断供延期埋点。",
        ds_id=ERP_DS_ID,
        ds_name="内置供应链ERP数仓",
        schema=ERP_SCHEMA,
        ddl_statements=ddl,
        insert_specs=inserts,
        tables_meta=tables_meta,
        columns_meta=cols_meta,
        metrics_meta=metrics_meta,
    )


async def seed_saas(db: DatabaseManager, embedding_provider: Any) -> dict[str, Any]:
    data = generate_saas_demo_data()
    s = SAAS_SCHEMA
    ddl = [
        f"CREATE TABLE {s}.dim_plans (plan_id TEXT PRIMARY KEY, plan_name TEXT NOT NULL, billing_cycle TEXT NOT NULL, list_mrr DOUBLE PRECISION NOT NULL, seat_limit INT NOT NULL)",
        f"CREATE TABLE {s}.dim_accounts (account_id TEXT PRIMARY KEY, company_name TEXT NOT NULL, industry TEXT NOT NULL, company_size TEXT NOT NULL, region TEXT NOT NULL, signup_date DATE NOT NULL, signup_cohort TEXT NOT NULL, acquisition_channel TEXT NOT NULL, csm_owner TEXT NOT NULL)",
        f"CREATE TABLE {s}.fact_subscriptions (sub_bill_id TEXT PRIMARY KEY, billing_month TEXT NOT NULL, bill_date DATE NOT NULL, account_id TEXT REFERENCES {s}.dim_accounts(account_id), plan_id TEXT REFERENCES {s}.dim_plans(plan_id), mrr DOUBLE PRECISION NOT NULL, arr DOUBLE PRECISION NOT NULL, seats_purchased INT NOT NULL, expansion_mrr DOUBLE PRECISION NOT NULL, contraction_mrr DOUBLE PRECISION NOT NULL, churned_mrr DOUBLE PRECISION NOT NULL, is_churned BOOLEAN NOT NULL, is_new_logo BOOLEAN NOT NULL)",
        f"CREATE TABLE {s}.fact_product_usage (usage_id TEXT PRIMARY KEY, usage_month TEXT NOT NULL, account_id TEXT REFERENCES {s}.dim_accounts(account_id), active_users INT NOT NULL, weekly_active_rate DOUBLE PRECISION NOT NULL, api_calls INT NOT NULL, report_exports INT NOT NULL, feature_adoption_score DOUBLE PRECISION NOT NULL, health_score DOUBLE PRECISION NOT NULL)",
        f"CREATE TABLE {s}.fact_support_tickets (ticket_id TEXT PRIMARY KEY, created_date DATE NOT NULL, account_id TEXT REFERENCES {s}.dim_accounts(account_id), category TEXT NOT NULL, priority TEXT NOT NULL, resolution_hours DOUBLE PRECISION NOT NULL, csat_score DOUBLE PRECISION NOT NULL)",
    ]
    inserts = [
        ("dim_plans", f"INSERT INTO {s}.dim_plans VALUES (:plan_id, :plan_name, :billing_cycle, :list_mrr, :seat_limit)", data["dim_plans"]),
        ("dim_accounts", f"INSERT INTO {s}.dim_accounts VALUES (:account_id, :company_name, :industry, :company_size, :region, CAST(:signup_date AS DATE), :signup_cohort, :acquisition_channel, :csm_owner)", data["dim_accounts"]),
        ("fact_subscriptions", f"INSERT INTO {s}.fact_subscriptions VALUES (:sub_bill_id, :billing_month, CAST(:bill_date AS DATE), :account_id, :plan_id, :mrr, :arr, :seats_purchased, :expansion_mrr, :contraction_mrr, :churned_mrr, :is_churned, :is_new_logo)", data["fact_subscriptions"]),
        ("fact_product_usage", f"INSERT INTO {s}.fact_product_usage VALUES (:usage_id, :usage_month, :account_id, :active_users, :weekly_active_rate, :api_calls, :report_exports, :feature_adoption_score, :health_score)", data["fact_product_usage"]),
        ("fact_support_tickets", f"INSERT INTO {s}.fact_support_tickets VALUES (:ticket_id, CAST(:created_date AS DATE), :account_id, :category, :priority, :resolution_hours, :csat_score)", data["fact_support_tickets"]),
    ]
    tables_meta = [
        {"id": f"{SAAS_KB_ID}.dim_plans", "name": "dim_plans", "role": "dimension", "description": "SaaS 订阅版本套餐表（基础版/专业版/企业版/旗舰定制版）", "row_count": len(data["dim_plans"]), "time_column": None, "min_date": None, "max_date": None},
        {"id": f"{SAAS_KB_ID}.dim_accounts", "name": "dim_accounts", "role": "dimension", "description": "B2B 企业客户主数据表，含行业、规模、获客渠道与客户成功经理", "row_count": len(data["dim_accounts"]), "time_column": "signup_date", "min_date": "2023-01-01", "max_date": "2025-10-28"},
        {"id": f"{SAAS_KB_ID}.fact_subscriptions", "name": "fact_subscriptions", "role": "fact", "description": "2025年月度订阅账单事实表（含 MRR/ARR、扩容、缩容与流失金额）", "row_count": len(data["fact_subscriptions"]), "time_column": "bill_date", "min_date": "2025-01-01", "max_date": "2025-12-28"},
        {"id": f"{SAAS_KB_ID}.fact_product_usage", "name": "fact_product_usage", "role": "fact", "description": "2025年月度客户产品活跃与健康分表（含 WAU 比率、API 调用与健康分）", "row_count": len(data["fact_product_usage"]), "time_column": "usage_month", "min_date": "2025-01", "max_date": "2025-12"},
        {"id": f"{SAAS_KB_ID}.fact_support_tickets", "name": "fact_support_tickets", "role": "fact", "description": "2025年售后技术工单事实表（含问题分类、优先级、响应时长与 CSAT）", "row_count": len(data["fact_support_tickets"]), "time_column": "created_date", "min_date": "2025-01-01", "max_date": "2025-12-28"},
    ]
    k = SAAS_KB_ID
    cols_meta = [
        _col_spec(k, "dim_plans", "plan_id", "text", "pk", "套餐编码", [], data["dim_plans"]),
        _col_spec(k, "dim_plans", "plan_name", "text", "dimension", "套餐名称（基础版/专业版/企业版/旗舰定制版）", ["版本", "套餐"], data["dim_plans"], is_enum=True),
        _col_spec(k, "dim_plans", "billing_cycle", "text", "dimension", "计费周期", ["付费周期"], data["dim_plans"], is_enum=True),
        _col_spec(k, "dim_plans", "list_mrr", "double", "measure", "标准月费刊例价（元）", ["刊例价"], data["dim_plans"]),
        _col_spec(k, "dim_plans", "seat_limit", "integer", "measure", "标准席位数上限", ["席位上限"], data["dim_plans"]),
        _col_spec(k, "dim_accounts", "account_id", "text", "pk", "企业客户ID", ["客户ID"], data["dim_accounts"]),
        _col_spec(k, "dim_accounts", "company_name", "text", "dimension", "企业客户名称", ["公司名"], data["dim_accounts"]),
        _col_spec(k, "dim_accounts", "industry", "text", "dimension", "所属行业（零售消费/先进制造/互联网科技/金融服务/医疗健康）", ["行业"], data["dim_accounts"], is_enum=True),
        _col_spec(k, "dim_accounts", "company_size", "text", "dimension", "客户规模（SMB/中腰部/KA大客户）", ["规模", "客群"], data["dim_accounts"], is_enum=True),
        _col_spec(k, "dim_accounts", "region", "text", "dimension", "客户所在区域", ["大区"], data["dim_accounts"], is_enum=True),
        _col_spec(k, "dim_accounts", "signup_date", "date", "time", "签约日期", ["注册日期"], data["dim_accounts"]),
        _col_spec(k, "dim_accounts", "signup_cohort", "text", "dimension", "签约队列月份（YYYY-MM）", ["队列"], data["dim_accounts"]),
        _col_spec(k, "dim_accounts", "acquisition_channel", "text", "dimension", "获客渠道", ["来源渠道"], data["dim_accounts"], is_enum=True),
        _col_spec(k, "dim_accounts", "csm_owner", "text", "dimension", "负责的客户成功经理", ["CSM"], data["dim_accounts"], is_enum=True),
        _col_spec(k, "fact_subscriptions", "sub_bill_id", "text", "pk", "账单ID", [], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "billing_month", "text", "time", "账单月份（YYYY-MM）", ["月份"], data["fact_subscriptions"], is_enum=True),
        _col_spec(k, "fact_subscriptions", "bill_date", "date", "time", "出账日期", [], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "account_id", "text", "fk", "企业客户ID", [], data["fact_subscriptions"], fk=f"{k}.dim_accounts.account_id"),
        _col_spec(k, "fact_subscriptions", "plan_id", "text", "fk", "套餐编码", [], data["fact_subscriptions"], fk=f"{k}.dim_plans.plan_id"),
        _col_spec(k, "fact_subscriptions", "mrr", "double", "measure", "当月经常性收入（元）", ["月经常性收入", "MRR"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "arr", "double", "measure", "年化经常性收入（元）", ["ARR"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "seats_purchased", "integer", "measure", "购买席位数", ["席位数"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "expansion_mrr", "double", "measure", "当月增购扩容 MRR", ["扩容金额"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "contraction_mrr", "double", "measure", "当月降级缩容 MRR", ["缩容金额"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "churned_mrr", "double", "measure", "当月流失 MRR", ["流失金额"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "is_churned", "boolean", "dimension", "是否当月流失", ["流失标志"], data["fact_subscriptions"]),
        _col_spec(k, "fact_subscriptions", "is_new_logo", "boolean", "dimension", "是否当月新签客户", ["新签标志"], data["fact_subscriptions"]),
        _col_spec(k, "fact_product_usage", "usage_id", "text", "pk", "活跃记录ID", [], data["fact_product_usage"]),
        _col_spec(k, "fact_product_usage", "usage_month", "text", "time", "活跃统计月份（YYYY-MM）", ["月份"], data["fact_product_usage"], is_enum=True),
        _col_spec(k, "fact_product_usage", "account_id", "text", "fk", "企业客户ID", [], data["fact_product_usage"], fk=f"{k}.dim_accounts.account_id"),
        _col_spec(k, "fact_product_usage", "active_users", "integer", "measure", "当月活跃用户数", ["活跃人数"], data["fact_product_usage"]),
        _col_spec(k, "fact_product_usage", "weekly_active_rate", "double", "measure", "周活跃席位比率（0~1）", ["周活率"], data["fact_product_usage"]),
        _col_spec(k, "fact_product_usage", "api_calls", "integer", "measure", "API 调用次数", ["接口调用"], data["fact_product_usage"]),
        _col_spec(k, "fact_product_usage", "report_exports", "integer", "measure", "报表导出次数", ["导出次数"], data["fact_product_usage"]),
        _col_spec(k, "fact_product_usage", "feature_adoption_score", "double", "measure", "核心功能采纳分（0~100）", ["功能采纳分"], data["fact_product_usage"]),
        _col_spec(k, "fact_product_usage", "health_score", "double", "measure", "客户健康度评分（0~100）", ["健康分"], data["fact_product_usage"]),
        _col_spec(k, "fact_support_tickets", "ticket_id", "text", "pk", "工单编号", [], data["fact_support_tickets"]),
        _col_spec(k, "fact_support_tickets", "created_date", "date", "time", "工单创建日期", ["建单日期"], data["fact_support_tickets"]),
        _col_spec(k, "fact_support_tickets", "account_id", "text", "fk", "企业客户ID", [], data["fact_support_tickets"], fk=f"{k}.dim_accounts.account_id"),
        _col_spec(k, "fact_support_tickets", "category", "text", "dimension", "工单分类（数据同步异常/权限配置/性能卡顿/新需求咨询/账单问题）", ["工单类型"], data["fact_support_tickets"], is_enum=True),
        _col_spec(k, "fact_support_tickets", "priority", "text", "dimension", "优先级（P0/P1/P2）", ["紧急度"], data["fact_support_tickets"], is_enum=True),
        _col_spec(k, "fact_support_tickets", "resolution_hours", "double", "measure", "工单解决耗时（小时）", ["解决时长"], data["fact_support_tickets"]),
        _col_spec(k, "fact_support_tickets", "csat_score", "double", "measure", "客户满意度评分（1~5）", ["CSAT", "满意度"], data["fact_support_tickets"]),
    ]
    metrics_meta = [
        {"id": f"{k}.mrr", "name": "月度经常性收入", "aliases": ["MRR", "月订阅收入"], "description": "有效订阅账单的月度经常性收入总额（元）。", "formula_sql": "SUM(mrr)", "dependent_columns": ["fact_subscriptions.mrr"], "is_default": True},
        {"id": f"{k}.arr", "name": "年度经常性收入", "aliases": ["ARR", "年化订阅收入"], "description": "年化经常性收入总额（MRR × 12）。", "formula_sql": "SUM(arr)", "dependent_columns": ["fact_subscriptions.arr"], "is_default": False},
        {"id": f"{k}.expansion_mrr", "name": "扩展MRR", "aliases": ["增购MRR", "扩容收入", "expansion_mrr"], "description": "老客户增购席位或升级套餐带来的新增 MRR。", "formula_sql": "SUM(expansion_mrr)", "dependent_columns": ["fact_subscriptions.expansion_mrr"], "is_default": True},
        {"id": f"{k}.churned_mrr", "name": "流失MRR", "aliases": ["退订金额", "churned_mrr"], "description": "因客户流失损失的月度经常性收入总额。", "formula_sql": "SUM(churned_mrr)", "dependent_columns": ["fact_subscriptions.churned_mrr"], "is_default": True},
        {"id": f"{k}.churn_rate", "name": "客户流失率", "aliases": ["月流失率", "churn_rate"], "description": "当月流失账单数占总账单数的百分比。", "formula_sql": "ROUND(100.0 * AVG(CASE WHEN is_churned THEN 1.0 ELSE 0.0 END), 2)", "dependent_columns": ["fact_subscriptions.is_churned"], "is_default": False},
        {"id": f"{k}.avg_health_score", "name": "平均客户健康分", "aliases": ["健康分", "health_score"], "description": "客户月度产品健康度评分均值（0~100）。", "formula_sql": "ROUND(AVG(health_score)::numeric, 1)", "dependent_columns": ["fact_product_usage.health_score"], "is_default": False},
    ]
    return await _seed_generic_kb(
        db,
        embedding_provider,
        kb_id=SAAS_KB_ID,
        kb_name="B2B SaaS订阅与留存数据",
        kb_desc="涵盖2025年企业客户订阅账单(MRR/ARR/扩容/流失)、产品活跃健康分及售后工单数据，内置Q3先进制造客户数据同步异常引发流失埋点。",
        ds_id=SAAS_DS_ID,
        ds_name="内置SaaS订阅分析数仓",
        schema=SAAS_SCHEMA,
        ddl_statements=ddl,
        insert_specs=inserts,
        tables_meta=tables_meta,
        columns_meta=cols_meta,
        metrics_meta=metrics_meta,
    )


async def seed_industry_demos(settings: Settings, *, dataset: str = "all") -> dict[str, Any]:
    db = DatabaseManager(settings.database_url)
    db.init()
    await db.init_schema()
    embedding_provider = create_embedding_provider(settings)
    results: dict[str, Any] = {}
    try:
        if dataset in {"all", "erp"}:
            results["erp"] = await seed_erp(db, embedding_provider)
        if dataset in {"all", "saas"}:
            results["saas"] = await seed_saas(db, embedding_provider)
        return results
    finally:
        await embedding_provider.aclose()
        await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Supply Chain ERP and B2B SaaS demo datasets")
    parser.add_argument("--dataset", choices=["all", "erp", "saas"], default="all")
    parser.add_argument(
        "--embedding-provider",
        choices=["tei", "openai_compatible", "deterministic"],
        default=None,
    )
    args = parser.parse_args()
    settings = get_settings()
    if args.embedding_provider is not None:
        settings = settings.model_copy(update={"embedding_provider": args.embedding_provider})
    summary = asyncio.run(seed_industry_demos(settings, dataset=args.dataset))
    print(f"Seeded industry demo datasets: {summary}")


if __name__ == "__main__":
    main()
