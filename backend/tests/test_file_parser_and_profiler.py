"""Tests for Excel/CSV parsing, encoding detection, profiling, and FK join recommendations."""

from io import BytesIO

import openpyxl

from metric_pilot.datasources.file_parser import (
    deduplicate_identifiers,
    parse_uploaded_file,
    slugify_identifier,
)
from metric_pilot.ingestion.profiler import profile_parsed_sheet, recommend_joins


def test_slugify_and_deduplicate_identifiers():
    assert slugify_identifier("销售金额(元)") == "xiao_shou_jin_e_yuan"
    assert slugify_identifier("2025年营收", prefix="col") == "col_2025_nian_ying_shou"
    assert deduplicate_identifiers(["品牌", "品牌", "123列"]) == [
        "pin_pai",
        "pin_pai_2",
        "col_3_123_lie",
    ]


def test_csv_utf8_and_gbk_decoding_and_profiling():
    csv_text = "门店编号,门店名称,城市,盘点日期,库存数量,单价\nST01,上海旗舰店,上海,2025-05-01,120,299.5\nST02,北京国贸店,北京,2025-05-02,85,199.0\n\nST03,杭州西湖店,杭州,2025-05-03,60,399.0\n"

    sheets_utf8 = parse_uploaded_file("store.csv", csv_text.encode("utf-8-sig"))
    assert len(sheets_utf8) == 1
    assert sheets_utf8[0].encoding == "utf-8-sig"
    assert sheets_utf8[0].row_count == 3

    sheets_gbk = parse_uploaded_file("store_gbk.csv", csv_text.encode("gbk"))
    assert len(sheets_gbk) == 1
    assert sheets_gbk[0].encoding in {"gb18030", "gbk"}
    assert sheets_gbk[0].original_headers == ["门店编号", "门店名称", "城市", "盘点日期", "库存数量", "单价"]

    profile = profile_parsed_sheet(sheets_gbk[0], "up_store_abc123")
    assert profile.row_count == 3
    assert profile.min_date == "2025-05-01"
    assert profile.max_date == "2025-05-03"
    col_by_orig = {c.original_name: c for c in profile.columns}
    assert col_by_orig["盘点日期"].data_type == "date"
    assert col_by_orig["盘点日期"].role == "time"
    assert col_by_orig["库存数量"].data_type == "bigint"
    assert col_by_orig["单价"].data_type == "numeric(18,4)"
    assert col_by_orig["城市"].is_enum_indexed is True
    assert col_by_orig["城市"].cardinality == 3


def test_multi_sheet_xlsx_parsing_and_join_recommendation():
    wb = openpyxl.Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "stores"
    ws1.append(["store_id", "store_name", "city"])
    ws1.append(["S1", "静安店", "上海"])
    ws1.append(["S2", "朝阳店", "北京"])

    ws2 = wb.create_sheet("sales")
    ws2.append(["sale_id", "store_id", "sale_date", "amount"])
    ws2.append(["TX1", "S1", "2025-04-01", 500.0])
    ws2.append(["TX2", "S2", "2025-04-02", 800.0])

    buf = BytesIO()
    wb.save(buf)
    wb.close()

    sheets = parse_uploaded_file("retail_multi.xlsx", buf.getvalue())
    assert len(sheets) == 2

    profiles = [
        profile_parsed_sheet(s, f"up_{s.suggested_table_name}") for s in sheets
    ]
    joins = recommend_joins(profiles)
    assert len(joins) == 1
    assert joins[0].from_column.endswith(".store_id")
    assert joins[0].to_column.endswith(".store_id")
    assert joins[0].from_column != joins[0].to_column
