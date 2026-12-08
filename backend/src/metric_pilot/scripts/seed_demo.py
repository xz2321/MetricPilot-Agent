"""Deterministic omnichannel retail demo dataset generator and PostgreSQL seeder."""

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

KB_ID = "retail_demo"
DATASOURCE_ID = "local_retail_dw"


def generate_retail_demo_data(seed: int = 202501) -> dict[str, list[dict[str, Any]]]:
    """Deterministically generate 5 relational tables for omnichannel retail analytics."""
    rng = random.Random(seed)

    dim_channels = [
        {"channel_id": "CH01", "channel_name": "天猫旗舰店", "channel_type": "线上平台", "region_scope": "全国"},
        {"channel_id": "CH02", "channel_name": "抖音直播间", "channel_type": "线上直播", "region_scope": "全国"},
        {"channel_id": "CH03", "channel_name": "微信官方小程序", "channel_type": "私域线上", "region_scope": "全国"},
        {"channel_id": "CH04", "channel_name": "京东自营旗舰店", "channel_type": "线上平台", "region_scope": "全国"},
        {"channel_id": "CH05", "channel_name": "自营城市旗舰店", "channel_type": "线下直营", "region_scope": "一二线城市"},
        {"channel_id": "CH06", "channel_name": "区域加盟门店", "channel_type": "线下加盟", "region_scope": "全国"},
    ]

    catalog_specs = [
        # (sku_id, product_name, category, brand, cost_price, list_price)
        ("SKU001", "声境 AirPro 降噪耳机", "音频设备", "声境", 320.0, 699.0),
        ("SKU002", "声境 Studio 头戴耳机", "音频设备", "声境", 540.0, 1199.0),
        ("SKU003", "声境 Mini 便携音箱", "音频设备", "声境", 130.0, 299.0),
        ("SKU004", "星岚 Pulse 运动耳机", "音频设备", "星岚", 210.0, 459.0),
        ("SKU005", "星岚 SoundBar 桌面音响", "音频设备", "星岚", 410.0, 899.0),
        ("SKU006", "星岚 ClearMic 领夹麦克风", "音频设备", "星岚", 160.0, 369.0),
        ("SKU007", "极光智造 Watch S4 智能手表", "智能穿戴", "极光智造", 680.0, 1499.0),
        ("SKU008", "极光智造 Band 8 健康手环", "智能穿戴", "极光智造", 110.0, 249.0),
        ("SKU009", "极光智造 Ring 智能指环", "智能穿戴", "极光智造", 490.0, 1099.0),
        ("SKU010", "跃动 FitPro 运动手表", "智能穿戴", "跃动", 520.0, 1149.0),
        ("SKU011", "跃动 PaceLite 跑步手环", "智能穿戴", "跃动", 145.0, 329.0),
        ("SKU012", "跃动 KidsGuard 儿童手表", "智能穿戴", "跃动", 260.0, 599.0),
        ("SKU013", "栖居 AromaX 智能香薰机", "家居生活", "栖居", 115.0, 279.0),
        ("SKU014", "栖居 PureAir 桌面净化器", "家居生活", "栖居", 290.0, 649.0),
        ("SKU015", "栖居 GlowLamp 护眼台灯", "家居生活", "栖居", 150.0, 349.0),
        ("SKU016", "栖居 ThermoCup 智能恒温杯", "家居生活", "栖居", 95.0, 229.0),
        ("SKU017", "栖居 SleepSense 助眠音箱", "家居生活", "栖居", 175.0, 399.0),
        ("SKU018", "极光智造 SmartPlug 计量插座", "家居生活", "极光智造", 42.0, 99.0),
        ("SKU019", "净颜 SonicBrush 声波牙刷", "个人护理", "净颜", 105.0, 269.0),
        ("SKU020", "净颜 HydroFloss 冲牙器", "个人护理", "净颜", 140.0, 339.0),
        ("SKU021", "净颜 AeroDry 高速吹风机", "个人护理", "净颜", 280.0, 699.0),
        ("SKU022", "净颜 SilkShave 便携剃须刀", "个人护理", "净颜", 165.0, 389.0),
        ("SKU023", "净颜 MistSpa 纳米补水仪", "个人护理", "净颜", 85.0, 199.0),
        ("SKU024", "跃动 DeepRelax 筋膜枪", "个人护理", "跃动", 230.0, 529.0),
    ]
    dim_products = [
        {
            "sku_id": sku_id,
            "product_name": name,
            "category": cat,
            "brand": brand,
            "cost_price": cost,
            "list_price": price,
        }
        for sku_id, name, cat, brand, cost, price in catalog_specs
    ]

    regions = ["华东", "华北", "华南", "西南"]
    region_weights = [0.36, 0.26, 0.24, 0.14]
    tiers = ["普通会员", "白银会员", "黄金会员", "黑金会员"]
    tier_weights = [0.42, 0.28, 0.20, 0.10]
    genders = ["女", "男"]
    channel_ids = [c["channel_id"] for c in dim_channels]

    dim_customers: list[dict[str, Any]] = []
    reg_start = date(2023, 1, 1)
    for i in range(1, 301):
        reg_dt = reg_start + timedelta(days=rng.randint(0, 720))
        dim_customers.append(
            {
                "customer_id": f"CUST{i:04d}",
                "region": rng.choices(regions, weights=region_weights, k=1)[0],
                "member_tier": rng.choices(tiers, weights=tier_weights, k=1)[0],
                "gender": rng.choice(genders),
                "register_channel": rng.choice(channel_ids),
                "register_date": reg_dt.isoformat(),
            }
        )

    dim_campaigns = [
        {
            "campaign_id": "CMP01",
            "campaign_name": "年货焕新节",
            "start_date": "2025-01-10",
            "end_date": "2025-01-28",
            "discount_rate": 0.12,
        },
        {
            "campaign_id": "CMP02",
            "campaign_name": "春季轻享季",
            "start_date": "2025-03-20",
            "end_date": "2025-03-31",
            "discount_rate": 0.08,
        },
        {
            "campaign_id": "CMP03",
            "campaign_name": "618 年中盛典",
            "start_date": "2025-06-01",
            "end_date": "2025-06-20",
            "discount_rate": 0.18,
        },
        {
            "campaign_id": "CMP04",
            "campaign_name": "夏末开学季",
            "start_date": "2025-08-18",
            "end_date": "2025-09-05",
            "discount_rate": 0.10,
        },
        {
            "campaign_id": "CMP05",
            "campaign_name": "双十一狂欢购",
            "start_date": "2025-11-01",
            "end_date": "2025-11-15",
            "discount_rate": 0.22,
        },
        {
            "campaign_id": "CMP06",
            "campaign_name": "双十二年终回馈",
            "start_date": "2025-12-08",
            "end_date": "2025-12-16",
            "discount_rate": 0.15,
        },
    ]

    monthly_order_targets = {
        1: 205,
        2: 180,
        3: 145,  # Intentional March dip
        4: 190,
        5: 205,
        6: 260,  # 618 surge
        7: 185,
        8: 195,
        9: 200,
        10: 195,
        11: 280,  # Double-11 surge
        12: 220,
    }

    customer_by_region: dict[str, list[dict[str, Any]]] = {r: [] for r in regions}
    for cust in dim_customers:
        customer_by_region[cust["region"]].append(cust)

    audio_products = [p for p in dim_products if p["category"] == "音频设备"]
    other_products = [p for p in dim_products if p["category"] != "音频设备"]

    def _find_campaign(order_day: date) -> dict[str, Any] | None:
        iso = order_day.isoformat()
        for cmp in dim_campaigns:
            if cmp["start_date"] <= iso <= cmp["end_date"]:
                return cmp
        return None

    fact_orders: list[dict[str, Any]] = []
    order_seq = 1
    for month, count in monthly_order_targets.items():
        month_start = date(2025, month, 1)
        next_month = date(2026, 1, 1) if month == 12 else date(2025, month + 1, 1)
        days_in_month = (next_month - month_start).days

        for _ in range(count):
            order_day = month_start + timedelta(days=rng.randint(0, days_in_month - 1))
            cmp = _find_campaign(order_day)

            # Intentional anomaly in March 2025: 华东 + 抖音直播间 volume drops and 音频设备 sees elevated refunds
            if month == 3:
                ch_weights = [0.34, 0.08, 0.20, 0.18, 0.12, 0.08]
                reg = rng.choices(regions, weights=[0.20, 0.30, 0.32, 0.18], k=1)[0]
                channel = rng.choices(dim_channels, weights=ch_weights, k=1)[0]
                if channel["channel_id"] == "CH02" or reg == "华东":
                    product = rng.choices(
                        [rng.choice(audio_products), rng.choice(other_products)],
                        weights=[0.65, 0.35],
                        k=1,
                    )[0]
                else:
                    product = rng.choice(dim_products)
            else:
                ch_weights = [0.28, 0.22, 0.14, 0.16, 0.12, 0.08]
                reg = rng.choices(regions, weights=region_weights, k=1)[0]
                channel = rng.choices(dim_channels, weights=ch_weights, k=1)[0]
                product = rng.choice(dim_products)

            customer = rng.choice(customer_by_region[reg])
            quantity = rng.choices([1, 2, 3], weights=[0.74, 0.20, 0.06], k=1)[0]
            discount_rate = cmp["discount_rate"] if cmp else rng.choice([0.0, 0.0, 0.05])
            unit_paid = round(product["list_price"] * (1.0 - discount_rate), 2)
            gmv = round(unit_paid * quantity, 2)

            if month == 3 and product["category"] == "音频设备" and (
                channel["channel_id"] == "CH02" or reg == "华东"
            ):
                is_refund = rng.random() < 0.38
            else:
                is_refund = rng.random() < 0.05

            if is_refund:
                refund_ratio = rng.choice([1.0, 1.0, 0.5])
                refund_amount = round(gmv * refund_ratio, 2)
                order_status = "已退款" if refund_ratio == 1.0 else "部分退款"
            else:
                refund_amount = 0.0
                order_status = "已完成"

            net_sales = round(gmv - refund_amount, 2)
            total_cost = round(product["cost_price"] * quantity, 2)
            gross_profit = round(net_sales - total_cost, 2)

            fact_orders.append(
                {
                    "order_id": f"ORD2025{order_seq:05d}",
                    "order_date": order_day.isoformat(),
                    "customer_id": customer["customer_id"],
                    "sku_id": product["sku_id"],
                    "channel_id": channel["channel_id"],
                    "campaign_id": cmp["campaign_id"] if cmp else None,
                    "quantity": quantity,
                    "gmv": gmv,
                    "refund_amount": refund_amount,
                    "net_sales": net_sales,
                    "gross_profit": gross_profit,
                    "order_status": order_status,
                }
            )
            order_seq += 1

    return {
        "dim_channels": dim_channels,
        "dim_products": dim_products,
        "dim_customers": dim_customers,
        "dim_campaigns": dim_campaigns,
        "fact_orders": fact_orders,
    }


def _metadata_definitions(data: dict[str, list[dict[str, Any]]]) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    order_dates = [row["order_date"] for row in data["fact_orders"]]
    min_order_date = min(order_dates)
    max_order_date = max(order_dates)

    reg_dates = [row["register_date"] for row in data["dim_customers"]]

    tables = [
        {
            "id": f"{KB_ID}.fact_orders",
            "name": "fact_orders",
            "role": "fact",
            "description": "全渠道零售订单明细事实表，记录每笔订单的下单日期、客户、商品SKU、销售渠道、活动、销量、成交总额(GMV)、退款金额、净销售额与毛利额。",
            "row_count": len(data["fact_orders"]),
            "time_column": "order_date",
            "min_date": min_order_date,
            "max_date": max_order_date,
        },
        {
            "id": f"{KB_ID}.dim_channels",
            "name": "dim_channels",
            "role": "dimension",
            "description": "销售渠道维度表，包含线上平台、直播、私域及线下直营/加盟门店信息。",
            "row_count": len(data["dim_channels"]),
            "time_column": None,
            "min_date": None,
            "max_date": None,
        },
        {
            "id": f"{KB_ID}.dim_products",
            "name": "dim_products",
            "role": "dimension",
            "description": "商品SKU维度表，包含商品名称、所属品类、品牌、成本价与吊牌零售价。",
            "row_count": len(data["dim_products"]),
            "time_column": None,
            "min_date": None,
            "max_date": None,
        },
        {
            "id": f"{KB_ID}.dim_customers",
            "name": "dim_customers",
            "role": "dimension",
            "description": "客户维度表，记录客户所在大区、会员等级、性别、注册渠道和注册日期。",
            "row_count": len(data["dim_customers"]),
            "time_column": "register_date",
            "min_date": min(reg_dates),
            "max_date": max(reg_dates),
        },
        {
            "id": f"{KB_ID}.dim_campaigns",
            "name": "dim_campaigns",
            "role": "dimension",
            "description": "促销活动维度表，记录大促名称、活动起止日期与折扣力度。",
            "row_count": len(data["dim_campaigns"]),
            "time_column": "start_date",
            "min_date": min(r["start_date"] for r in data["dim_campaigns"]),
            "max_date": max(r["end_date"] for r in data["dim_campaigns"]),
        },
    ]

    def _col(
        table_name: str,
        name: str,
        data_type: str,
        role: str,
        description: str,
        *,
        aliases: list[str] | None = None,
        enum_indexed: bool = False,
        references: str | None = None,
    ) -> dict[str, Any]:
        vals = [row[name] for row in data[table_name] if row[name] is not None]
        distinct_vals = list(dict.fromkeys(vals))
        return {
            "id": f"{KB_ID}.{table_name}.{name}",
            "table_id": f"{KB_ID}.{table_name}",
            "table_name": table_name,
            "name": name,
            "data_type": data_type,
            "role": role,
            "description": description,
            "aliases": aliases or [],
            "sample_values": distinct_vals[:8],
            "cardinality": len(distinct_vals),
            "null_ratio": round(
                sum(1 for row in data[table_name] if row[name] is None)
                / max(len(data[table_name]), 1),
                4,
            ),
            "is_enum_indexed": enum_indexed,
            "enum_values": [str(v) for v in distinct_vals] if enum_indexed else [],
            "references_column_id": references,
        }

    columns = [
        _col("fact_orders", "order_id", "varchar(32)", "pk", "订单唯一编号", aliases=["订单号", "单号"]),
        _col("fact_orders", "order_date", "date", "time", "下单日期", aliases=["订单日期", "交易日期", "时间"]),
        _col(
            "fact_orders",
            "customer_id",
            "varchar(32)",
            "fk",
            "下单客户ID",
            aliases=["客户编号", "用户ID"],
            references="dim_customers.customer_id",
        ),
        _col(
            "fact_orders",
            "sku_id",
            "varchar(32)",
            "fk",
            "购买商品SKU编码",
            aliases=["商品编号", "SKU"],
            references="dim_products.sku_id",
        ),
        _col(
            "fact_orders",
            "channel_id",
            "varchar(16)",
            "fk",
            "下单所属销售渠道ID",
            aliases=["渠道编号"],
            references="dim_channels.channel_id",
        ),
        _col(
            "fact_orders",
            "campaign_id",
            "varchar(16)",
            "fk",
            "关联促销活动ID（无活动时为NULL）",
            aliases=["活动编号"],
            references="dim_campaigns.campaign_id",
        ),
        _col("fact_orders", "quantity", "integer", "measure", "购买商品件数", aliases=["销量", "购买数量", "件数"]),
        _col("fact_orders", "gmv", "numeric(12,2)", "measure", "订单成交总额（未扣退款）", aliases=["成交额", "GMV", "销售额"]),
        _col("fact_orders", "refund_amount", "numeric(12,2)", "measure", "订单退款金额", aliases=["退款额"]),
        _col("fact_orders", "net_sales", "numeric(12,2)", "measure", "净销售额（成交总额减去退款）", aliases=["净销售", "实收销售额"]),
        _col("fact_orders", "gross_profit", "numeric(12,2)", "measure", "订单毛利额", aliases=["毛利", "利润"]),
        _col(
            "fact_orders",
            "order_status",
            "varchar(16)",
            "dimension",
            "订单状态（已完成/已退款/部分退款）",
            aliases=["状态"],
            enum_indexed=True,
        ),
        _col("dim_channels", "channel_id", "varchar(16)", "pk", "销售渠道唯一ID"),
        _col(
            "dim_channels",
            "channel_name",
            "varchar(64)",
            "dimension",
            "销售渠道名称（如天猫旗舰店、抖音直播间、自营城市旗舰店）",
            aliases=["渠道", "销售渠道", "平台"],
            enum_indexed=True,
        ),
        _col(
            "dim_channels",
            "channel_type",
            "varchar(32)",
            "dimension",
            "渠道类型（线上平台/线上直播/私域线上/线下直营/线下加盟）",
            aliases=["渠道分类", "线上线下"],
            enum_indexed=True,
        ),
        _col("dim_channels", "region_scope", "varchar(32)", "dimension", "渠道覆盖区域范围", enum_indexed=True),
        _col("dim_products", "sku_id", "varchar(32)", "pk", "商品SKU编码"),
        _col(
            "dim_products",
            "product_name",
            "varchar(128)",
            "dimension",
            "商品名称",
            aliases=["商品名", "产品名称", "SKU名称"],
            enum_indexed=True,
        ),
        _col(
            "dim_products",
            "category",
            "varchar(64)",
            "dimension",
            "商品一级品类（音频设备/智能穿戴/家居生活/个人护理）",
            aliases=["品类", "类目", "分类"],
            enum_indexed=True,
        ),
        _col(
            "dim_products",
            "brand",
            "varchar(64)",
            "dimension",
            "商品品牌（声境/星岚/极光智造/跃动/栖居/净颜）",
            aliases=["品牌"],
            enum_indexed=True,
        ),
        _col("dim_products", "cost_price", "numeric(10,2)", "measure", "商品单位成本价", aliases=["成本价"]),
        _col("dim_products", "list_price", "numeric(10,2)", "measure", "商品吊牌零售价", aliases=["单价", "零售价"]),
        _col("dim_customers", "customer_id", "varchar(32)", "pk", "客户唯一ID"),
        _col(
            "dim_customers",
            "region",
            "varchar(32)",
            "dimension",
            "客户所属大区（华东/华北/华南/西南）",
            aliases=["大区", "地区", "区域"],
            enum_indexed=True,
        ),
        _col(
            "dim_customers",
            "member_tier",
            "varchar(32)",
            "dimension",
            "客户会员等级（普通会员/白银会员/黄金会员/黑金会员）",
            aliases=["会员等级", "会员"],
            enum_indexed=True,
        ),
        _col(
            "dim_customers",
            "gender",
            "varchar(16)",
            "dimension",
            "客户性别（男/女）",
            aliases=["性别"],
            enum_indexed=True,
        ),
        _col("dim_customers", "register_channel", "varchar(16)", "dimension", "客户注册来源渠道ID"),
        _col("dim_customers", "register_date", "date", "time", "客户注册日期"),
        _col("dim_campaigns", "campaign_id", "varchar(16)", "pk", "促销活动唯一ID"),
        _col(
            "dim_campaigns",
            "campaign_name",
            "varchar(64)",
            "dimension",
            "促销活动名称（如年货焕新节、618 年中盛典、双十一狂欢购）",
            aliases=["活动名称", "大促活动"],
            enum_indexed=True,
        ),
        _col("dim_campaigns", "start_date", "date", "time", "活动开始日期"),
        _col("dim_campaigns", "end_date", "date", "time", "活动结束日期"),
        _col("dim_campaigns", "discount_rate", "numeric(5,2)", "measure", "活动折扣率", aliases=["折扣力度"]),
    ]

    metrics = [
        {
            "id": f"{KB_ID}.gmv",
            "name": "成交总额",
            "aliases": ["GMV", "销售额", "成交金额", "总销售额"],
            "description": "未扣除退款前的订单成交总金额，对应 fact_orders.gmv 汇总。",
            "formula_sql": "SUM(fact_orders.gmv)",
            "dependent_columns": ["fact_orders.gmv"],
            "is_default": True,
        },
        {
            "id": f"{KB_ID}.net_sales",
            "name": "净销售额",
            "aliases": ["净销售", "实收金额", "扣除退款后销售额"],
            "description": "成交总额扣除退款金额后的实际销售收入。",
            "formula_sql": "SUM(fact_orders.net_sales)",
            "dependent_columns": ["fact_orders.net_sales"],
            "is_default": False,
        },
        {
            "id": f"{KB_ID}.gross_profit",
            "name": "毛利额",
            "aliases": ["毛利", "总毛利", "利润"],
            "description": "净销售额扣除商品成本后的毛利总额。",
            "formula_sql": "SUM(fact_orders.gross_profit)",
            "dependent_columns": ["fact_orders.gross_profit"],
            "is_default": False,
        },
        {
            "id": f"{KB_ID}.gross_margin",
            "name": "毛利率",
            "aliases": ["利润率"],
            "description": "毛利额占净销售额的百分比，分母为0时返回NULL。",
            "formula_sql": "ROUND(SUM(fact_orders.gross_profit) / NULLIF(SUM(fact_orders.net_sales), 0) * 100, 2)",
            "dependent_columns": ["fact_orders.gross_profit", "fact_orders.net_sales"],
            "is_default": False,
        },
        {
            "id": f"{KB_ID}.order_count",
            "name": "订单数",
            "aliases": ["订单量", "订单总数", "成交单数"],
            "description": "订单明细表的唯一订单数量。",
            "formula_sql": "COUNT(DISTINCT fact_orders.order_id)",
            "dependent_columns": ["fact_orders.order_id"],
            "is_default": False,
        },
        {
            "id": f"{KB_ID}.aov",
            "name": "客单价",
            "aliases": ["平均订单金额", "AOV", "笔单价"],
            "description": "平均每笔订单的成交金额（GMV / 订单数）。",
            "formula_sql": "ROUND(SUM(fact_orders.gmv) / NULLIF(COUNT(DISTINCT fact_orders.order_id), 0), 2)",
            "dependent_columns": ["fact_orders.gmv", "fact_orders.order_id"],
            "is_default": False,
        },
        {
            "id": f"{KB_ID}.refund_rate",
            "name": "退款率",
            "aliases": ["退货率", "退款占比"],
            "description": "退款金额占成交总额(GMV)的百分比。",
            "formula_sql": "ROUND(SUM(fact_orders.refund_amount) / NULLIF(SUM(fact_orders.gmv), 0) * 100, 2)",
            "dependent_columns": ["fact_orders.refund_amount", "fact_orders.gmv"],
            "is_default": False,
        },
    ]
    return tables, columns, metrics


async def seed_demo_database(settings: Settings, *, reset: bool = False) -> dict[str, int]:
    """Create DW tables, insert generated retail demo rows, and atomically publish app metadata."""
    db = DatabaseManager(settings.database_url)
    embedding_provider = create_embedding_provider(settings)
    data = generate_retail_demo_data()
    tables_meta, columns_meta, metrics_meta = _metadata_definitions(data)

    try:
        await db.init_schema()

        # 1. Create and populate DW tables
        async with db.engine.begin() as conn:
            if reset:
                for tbl in (
                    "fact_orders",
                    "dim_campaigns",
                    "dim_customers",
                    "dim_products",
                    "dim_channels",
                ):
                    await conn.execute(text(f"DROP TABLE IF EXISTS dw.{tbl} CASCADE"))

            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dw.dim_channels (
                        channel_id VARCHAR(16) PRIMARY KEY,
                        channel_name VARCHAR(64) NOT NULL,
                        channel_type VARCHAR(32) NOT NULL,
                        region_scope VARCHAR(32) NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dw.dim_products (
                        sku_id VARCHAR(32) PRIMARY KEY,
                        product_name VARCHAR(128) NOT NULL,
                        category VARCHAR(64) NOT NULL,
                        brand VARCHAR(64) NOT NULL,
                        cost_price NUMERIC(10, 2) NOT NULL,
                        list_price NUMERIC(10, 2) NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dw.dim_customers (
                        customer_id VARCHAR(32) PRIMARY KEY,
                        region VARCHAR(32) NOT NULL,
                        member_tier VARCHAR(32) NOT NULL,
                        gender VARCHAR(16) NOT NULL,
                        register_channel VARCHAR(16) NOT NULL,
                        register_date DATE NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dw.dim_campaigns (
                        campaign_id VARCHAR(16) PRIMARY KEY,
                        campaign_name VARCHAR(64) NOT NULL,
                        start_date DATE NOT NULL,
                        end_date DATE NOT NULL,
                        discount_rate NUMERIC(5, 2) NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dw.fact_orders (
                        order_id VARCHAR(32) PRIMARY KEY,
                        order_date DATE NOT NULL,
                        customer_id VARCHAR(32) NOT NULL REFERENCES dw.dim_customers(customer_id),
                        sku_id VARCHAR(32) NOT NULL REFERENCES dw.dim_products(sku_id),
                        channel_id VARCHAR(16) NOT NULL REFERENCES dw.dim_channels(channel_id),
                        campaign_id VARCHAR(16) NULL REFERENCES dw.dim_campaigns(campaign_id),
                        quantity INTEGER NOT NULL,
                        gmv NUMERIC(12, 2) NOT NULL,
                        refund_amount NUMERIC(12, 2) NOT NULL,
                        net_sales NUMERIC(12, 2) NOT NULL,
                        gross_profit NUMERIC(12, 2) NOT NULL,
                        order_status VARCHAR(16) NOT NULL
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fact_orders_date ON dw.fact_orders (order_date)"
                )
            )

            existing_orders = await conn.scalar(text("SELECT COUNT(*) FROM dw.fact_orders"))
            if existing_orders == 0:
                await conn.execute(
                    text(
                        "INSERT INTO dw.dim_channels (channel_id, channel_name, channel_type, region_scope) "
                        "VALUES (:channel_id, :channel_name, :channel_type, :region_scope)"
                    ),
                    data["dim_channels"],
                )
                await conn.execute(
                    text(
                        "INSERT INTO dw.dim_products (sku_id, product_name, category, brand, cost_price, list_price) "
                        "VALUES (:sku_id, :product_name, :category, :brand, :cost_price, :list_price)"
                    ),
                    data["dim_products"],
                )
                await conn.execute(
                    text(
                        "INSERT INTO dw.dim_customers (customer_id, region, member_tier, gender, register_channel, register_date) "
                        "VALUES (:customer_id, :region, :member_tier, :gender, :register_channel, :register_date)"
                    ),
                    [
                        {**row, "register_date": date.fromisoformat(row["register_date"])}
                        for row in data["dim_customers"]
                    ],
                )
                await conn.execute(
                    text(
                        "INSERT INTO dw.dim_campaigns (campaign_id, campaign_name, start_date, end_date, discount_rate) "
                        "VALUES (:campaign_id, :campaign_name, :start_date, :end_date, :discount_rate)"
                    ),
                    [
                        {
                            **row,
                            "start_date": date.fromisoformat(row["start_date"]),
                            "end_date": date.fromisoformat(row["end_date"]),
                        }
                        for row in data["dim_campaigns"]
                    ],
                )
                await conn.execute(
                    text(
                        "INSERT INTO dw.fact_orders "
                        "(order_id, order_date, customer_id, sku_id, channel_id, campaign_id, quantity, gmv, refund_amount, net_sales, gross_profit, order_status) "
                        "VALUES (:order_id, :order_date, :customer_id, :sku_id, :channel_id, :campaign_id, :quantity, :gmv, :refund_amount, :net_sales, :gross_profit, :order_status)"
                    ),
                    [
                        {**row, "order_date": date.fromisoformat(row["order_date"])}
                        for row in data["fact_orders"]
                    ],
                )

        # 2. Prepare vector entries in one batched embedding call
        vector_specs: list[dict[str, Any]] = []
        for tbl in tables_meta:
            vector_specs.append(
                {
                    "id": f"table::{tbl['id']}",
                    "entity_type": "table",
                    "entity_id": tbl["id"],
                    "table_name": tbl["name"],
                    "content": f"表 {tbl['name']}: {tbl['description']}",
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
                    "content": f"{col['table_name']}.{col['name']} {col['description']}{alias_part}",
                }
            )
            for idx, alias in enumerate(col["aliases"]):
                vector_specs.append(
                    {
                        "id": f"col::{col['id']}::alias::{idx}",
                        "entity_type": "column",
                        "entity_id": col["id"],
                        "table_name": col["table_name"],
                        "content": f"{alias} ({col['name']})",
                    }
                )
        for metric in metrics_meta:
            alias_part = f" 别名: {' '.join(metric['aliases'])}" if metric["aliases"] else ""
            vector_specs.append(
                {
                    "id": f"metric::{metric['id']}::desc",
                    "entity_type": "metric",
                    "entity_id": metric["id"],
                    "table_name": "",
                    "content": f"指标 {metric['name']}{alias_part}: {metric['description']}",
                }
            )
            for idx, alias in enumerate(metric["aliases"]):
                vector_specs.append(
                    {
                        "id": f"metric::{metric['id']}::alias::{idx}",
                        "entity_type": "metric",
                        "entity_id": metric["id"],
                        "table_name": "",
                        "content": alias,
                    }
                )

        embeddings = await embedding_provider.embed_documents(
            [item["content"] for item in vector_specs]
        )

        # 3. Atomically upsert app metadata, vectors, and enum values in one transaction
        async with db.session() as session:
            async with session.begin():
                ds = await session.get(DataSourceModel, DATASOURCE_ID)
                if ds is None:
                    session.add(
                        DataSourceModel(
                            id=DATASOURCE_ID,
                            name="内置全渠道零售数仓",
                            kind="local_dw",
                            dialect="postgres",
                            schema_name="dw",
                            is_read_only=True,
                        )
                    )

                kb = await session.get(KnowledgeBaseModel, KB_ID)
                if kb is None:
                    session.add(
                        KnowledgeBaseModel(
                            id=KB_ID,
                            name="全渠道零售经营数据",
                            description="涵盖2025年全渠道零售订单、商品SKU、销售渠道、客户会员及促销活动数据。",
                            datasource_id=DATASOURCE_ID,
                        )
                    )
                await session.flush()

                # Clean previous KB metadata so seed is cleanly idempotent
                await session.execute(
                    delete(MetadataVectorModel).where(MetadataVectorModel.knowledge_base_id == KB_ID)
                )
                await session.execute(
                    delete(EnumValueIndexModel).where(EnumValueIndexModel.knowledge_base_id == KB_ID)
                )
                await session.execute(
                    delete(MetricMetaModel).where(MetricMetaModel.knowledge_base_id == KB_ID)
                )
                await session.execute(
                    delete(ColumnMetaModel).where(ColumnMetaModel.knowledge_base_id == KB_ID)
                )
                await session.execute(
                    delete(TableMetaModel).where(TableMetaModel.knowledge_base_id == KB_ID)
                )
                await session.flush()

                for tbl in tables_meta:
                    session.add(
                        TableMetaModel(
                            id=tbl["id"],
                            knowledge_base_id=KB_ID,
                            name=tbl["name"],
                            role=tbl["role"],
                            description=tbl["description"],
                            row_count=tbl["row_count"],
                            time_column=tbl["time_column"],
                            min_date=tbl["min_date"],
                            max_date=tbl["max_date"],
                            profile_json={"source": "seed_demo"},
                        )
                    )
                await session.flush()

                for col in columns_meta:
                    session.add(
                        ColumnMetaModel(
                            id=col["id"],
                            knowledge_base_id=KB_ID,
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

                for metric in metrics_meta:
                    session.add(
                        MetricMetaModel(
                            id=metric["id"],
                            knowledge_base_id=KB_ID,
                            name=metric["name"],
                            aliases=metric["aliases"],
                            description=metric["description"],
                            formula_sql=metric["formula_sql"],
                            dependent_columns=metric["dependent_columns"],
                            is_default=metric["is_default"],
                        )
                    )

                for spec, vec in zip(vector_specs, embeddings, strict=True):
                    session.add(
                        MetadataVectorModel(
                            id=spec["id"],
                            knowledge_base_id=KB_ID,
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
                    if not col["is_enum_indexed"]:
                        continue
                    for val in col["enum_values"]:
                        session.add(
                            EnumValueIndexModel(
                                knowledge_base_id=KB_ID,
                                table_name=col["table_name"],
                                column_name=col["name"],
                                column_id=col["id"],
                                value_text=val,
                            )
                        )
                        enum_count += 1

        return {
            "tables": len(tables_meta),
            "columns": len(columns_meta),
            "metrics": len(metrics_meta),
            "vectors": len(vector_specs),
            "enum_values": enum_count,
            "fact_orders": len(data["fact_orders"]),
        }
    finally:
        await embedding_provider.aclose()
        await db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed MetricPilot omnichannel retail demo dataset")
    parser.add_argument("--reset", action="store_true", help="Drop and recreate DW demo tables")
    parser.add_argument(
        "--embedding-provider",
        choices=["tei", "openai_compatible", "deterministic"],
        default=None,
        help="Override EMBEDDING_PROVIDER from settings",
    )
    args = parser.parse_args()

    settings = get_settings()
    if args.embedding_provider is not None:
        settings = settings.model_copy(update={"embedding_provider": args.embedding_provider})

    summary = asyncio.run(seed_demo_database(settings, reset=args.reset))
    print(f"Seeded MetricPilot demo database: {summary}")


if __name__ == "__main__":
    main()
