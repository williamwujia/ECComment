from __future__ import annotations

import pandas as pd
from streamlit.testing.v1 import AppTest

from extractor.platform_detect import detect_platform
from extractor.review_csv import extract_csv_contents
from tracker_ui import discover_project_workbooks, filter_brand_query, sort_reviews_newest
from ui.sales_progress import build_sales_history, sales_date_coverage
from ui.tracker_metrics import build_month_summary


def test_csv_import_uses_capture_date_for_short_and_relative_review_dates(tmp_path):
    source = tmp_path / "reviews_20260102.csv"
    source.write_text(
        "platform,product_id,review_text_raw,review_time\n"
        "tmall,123,跨年评论,12月31日 08:30\n"
        "tmall,123,昨天评论,昨天\n"
        "tmall,123,完整日期,2025-11-12 09:15\n",
        encoding="utf-8",
    )

    rows = extract_csv_contents(source)

    assert [row["content_date"] for row in rows] == ["2025-12-31", "2026-01-01", "2025-11-12"]
    assert rows[0]["content_time"] == "2025-12-31 08:30"


def test_dashboard_months_recover_legacy_short_dates():
    content = pd.DataFrame([
        {"item_key": "tmall:123", "content_role": "review", "content_time": "12-31",
         "first_seen_at": "2026-01-02"},
        {"item_key": "tmall:123", "content_role": "review", "content_date": "2026-01-01"},
    ])

    sales = build_sales_history(content, pd.DataFrame(), review_rate=0.10)
    assert sales["sales_month"].tolist() == ["2025-12", "2026-01"]
    assert sales["estimated_sales"].tolist() == [10, 10]
    assert sales_date_coverage(content)["dated_reviews"] == 2
    assert build_month_summary(content)["review_month"].tolist() == ["2025-12", "2026-01"]


def test_review_search_and_recent_sort_support_existing_records():
    frame = pd.DataFrame([
        {"content_date": "", "content_time": ""},
        {"content_date": "2026-01-02", "content_time": "08:00"},
        {"content_date": "2026-01-02", "content_time": "2026-01-02 09:00"},
    ])

    assert sort_reviews_newest(frame).index.tolist() == [2, 1, 0]
    assert filter_brand_query(frame, "2026-01-02").index.tolist() == [1, 2]


def test_dashboard_rate_is_session_local_and_survives_page_changes():
    def dashboard():
        import streamlit as st
        from tracker_ui import current_sales_review_rate, render_sales_progress

        if st.radio("页面", ["销售进展", "品牌总览"]) == "销售进展":
            render_sales_progress({}, "sample")
        else:
            st.write(f"{current_sales_review_rate():.0%}")

    app = AppTest.from_function(dashboard).run()
    assert not app.exception
    assert app.slider[0].value == 5
    app.slider[0].set_value(10).run()
    app.radio[0].set_value("品牌总览").run()
    assert app.markdown[0].value == "10%"
    app.radio[0].set_value("销售进展").run()
    assert app.slider[0].value == 10


def test_singlefile_saved_url_takes_priority_over_mixed_platform_markers():
    page = "<!-- Page saved with SingleFile\n url: https://detail.tmall.com/item.htm?id=123\n -->"
    assert detect_platform(page + " item.taobao.com item.jd.com", "taobao.html") == "tmall"


def test_workbook_discovery_excludes_atomic_write_temp_files(tmp_path):
    workbook = tmp_path / "Project.xlsx"
    workbook.touch()
    (tmp_path / ".Project_e7sx00fj.xlsx").touch()
    (tmp_path / "~$Project.xlsx").touch()
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "Project.xlsx").touch()

    assert discover_project_workbooks(tmp_path) == [workbook]
