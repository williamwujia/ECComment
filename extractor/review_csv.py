from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from security.upload_limits import PUBLIC_UPLOAD_LIMITS, UploadLimitError


REQUIRED_COLUMNS = {"platform", "product_id", "review_text_raw"}
INVALID_PRODUCT_TITLES = {"最小单价计算器"}
MAX_RELATIVE_DAYS = 36500


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def read_review_csv(path: str | Path) -> pd.DataFrame:
    source = Path(path)
    if source.stat().st_size > PUBLIC_UPLOAD_LIMITS.max_file_bytes:
        raise UploadLimitError(
            f"{source.name} 超过单文件 "
            f"{PUBLIC_UPLOAD_LIMITS.max_file_bytes // (1024 * 1024)} MB 限制。"
        )
    try:
        frame = pd.read_csv(source, encoding="utf-8-sig", dtype=str).fillna("")
    except UnicodeDecodeError:
        frame = pd.read_csv(source, encoding="gb18030", dtype=str).fillna("")
    frame.columns = [str(column).strip() for column in frame.columns]
    if len(frame) > PUBLIC_UPLOAD_LIMITS.max_csv_rows:
        raise UploadLimitError(
            f"{source.name} 超过 {PUBLIC_UPLOAD_LIMITS.max_csv_rows:,} 行限制。"
        )
    missing = sorted(REQUIRED_COLUMNS - set(frame.columns))
    if missing:
        raise ValueError(f"评论 CSV 缺少必要列：{', '.join(missing)}")
    frame["platform"] = frame["platform"].astype(str).str.strip().str.casefold()
    frame["product_id"] = frame["product_id"].astype(str).str.strip()
    frame["review_text_raw"] = frame["review_text_raw"].astype(str).str.strip()
    frame = frame[
        frame["platform"].ne("")
        & frame["product_id"].ne("")
        & frame["review_text_raw"].ne("")
    ].copy()
    if frame.empty:
        raise ValueError("评论 CSV 中没有有效评论")
    return frame


def split_review_csv(path: str | Path, output_dir: str | Path) -> list[Path]:
    source = Path(path)
    frame = read_review_csv(source)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for index, ((platform, product_id), group) in enumerate(
        frame.groupby(["platform", "product_id"], sort=False), 1
    ):
        safe_platform = "".join(ch for ch in platform if ch.isalnum() or ch in "_-") or "unknown"
        safe_id = "".join(ch for ch in product_id if ch.isalnum() or ch in "_-")
        target = output / f"{source.stem}__{index}_{safe_platform}_{safe_id}.csv"
        group.to_csv(target, index=False, encoding="utf-8-sig")
        paths.append(target)
    return paths


def extract_csv_identity(path: str | Path) -> dict:
    source = Path(path).expanduser().resolve()
    raw = source.read_bytes()
    frame = read_review_csv(source)
    pairs = frame[["platform", "product_id"]].drop_duplicates()
    if len(pairs) != 1:
        raise ValueError("一个逻辑评论 CSV 必须只包含一个 platform + product_id")
    first = frame.iloc[0]
    return {
        "platform": _text(first.get("platform")),
        "product_id": _text(first.get("product_id")),
        "title": (
            ""
            if _text(first.get("product_title")) in INVALID_PRODUCT_TITLES
            else _text(first.get("product_title"))
        ),
        "shop": _text(first.get("shop_name")),
        "saved_url": _text(first.get("product_url")),
        "capture_time": datetime.fromtimestamp(source.stat().st_mtime)
        .replace(microsecond=0)
        .isoformat(sep=" "),
        "file_hash": hashlib.sha256(raw).hexdigest(),
        "source_file": source.name,
        "source_path": str(source),
    }


def parse_reference_date(source_path: str | Path | None = None) -> datetime:
    if source_path:
        p = Path(source_path)
        match = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", p.name)
        if match:
            try:
                y, m, d = int(match.group(1)), int(match.group(2)), int(match.group(3))
                return datetime(y, m, d)
            except ValueError:
                pass
        try:
            return datetime.fromtimestamp(p.stat().st_mtime)
        except Exception:
            pass
    return datetime.now()


def normalize_csv_date(
    time_value: str,
    date_value: str = "",
    reference_date: datetime | None = None,
) -> tuple[str, str]:
    """Normalize raw review_time and review_date into (content_time, content_date [YYYY-MM-DD])."""
    time_str = _text(time_value)
    date_str = _text(date_value)
    ref = reference_date or datetime.now()

    def _format_time_with_year(raw_time: str, norm_d: str) -> str:
        if not raw_time:
            return norm_d
        if re.search(r"20\d{2}", raw_time):
            return raw_time
        time_part = re.search(r"\d{1,2}:\d{2}(?::\d{2})?", raw_time)
        if time_part:
            return f"{norm_d} {time_part.group(0)}"
        return norm_d

    # 1. Check date_str for explicit full date
    if date_str:
        m = re.search(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", date_str)
        if m:
            try:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                norm_d = datetime(y, mo, d).strftime("%Y-%m-%d")
                return _format_time_with_year(time_str, norm_d), norm_d
            except ValueError:
                pass

    # 2. Check time_str for explicit full date
    if time_str:
        m = re.search(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", time_str)
        if m:
            try:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
                norm_d = datetime(y, mo, d).strftime("%Y-%m-%d")
                return time_str, norm_d
            except ValueError:
                pass

    # 3. Check for MM-DD or MM/DD or MM.DD or MM月DD日
    candidate = date_str or time_str
    if candidate:
        m = re.search(r"(?:^|[^\d])(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?", candidate)
        if m:
            mo, d = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                year = ref.year if mo <= ref.month else ref.year - 1
                try:
                    norm_d = datetime(year, mo, d).strftime("%Y-%m-%d")
                    return _format_time_with_year(time_str, norm_d), norm_d
                except ValueError:
                    pass

        # 4. Check for relative dates
        clean_c = candidate.strip()
        rel_date: datetime | None = None
        if "今天" in clean_c:
            rel_date = ref
        elif "昨天" in clean_c:
            rel_date = ref - timedelta(days=1)
        elif "前天" in clean_c:
            rel_date = ref - timedelta(days=2)
        else:
            m_days = re.search(r"(\d+)\s*天前", clean_c)
            if m_days:
                days = int(m_days.group(1))
                if 0 <= days <= MAX_RELATIVE_DAYS:
                    try:
                        rel_date = ref - timedelta(days=days)
                    except (OverflowError, ValueError):
                        rel_date = None
        if rel_date is not None:
            norm_d = rel_date.strftime("%Y-%m-%d")
            return _format_time_with_year(time_str, norm_d), norm_d

    return time_str, date_str if len(date_str) == 10 and date_str[:4].isdigit() else ""


def extract_csv_contents(
    path: str | Path,
    reference_date: datetime | None = None,
) -> list[dict]:
    ref = reference_date or parse_reference_date(path)
    frame = read_review_csv(path)
    rows: list[dict] = []
    for order, record in enumerate(frame.to_dict("records"), 1):
        raw_text = _text(record.get("review_text_raw"))
        clean_text = _text(record.get("review_text_clean")) or raw_text
        raw_time = _text(record.get("review_time"))
        raw_date = _text(record.get("review_date"))
        content_time, content_date = normalize_csv_date(
            raw_time, raw_date, reference_date=ref
        )
        rows.append(
            {
                "content_role": "review",
                "platform_content_id": _text(record.get("platform_content_id")),
                "content_text_raw": raw_text,
                "content_text_clean": clean_text,
                "parent_text_clean": "",
                "user_name_masked": _text(record.get("user_name_masked")),
                "content_time": content_time,
                "content_date": content_date,
                "sku": _text(record.get("sku")),
                "content_order": order,
            }
        )
    return rows
