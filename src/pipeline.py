import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.classifier import classify_company
from src.research import ApiLimitError, research_company

OUTPUT_COLUMNS = ["Company Name", "Origin", "Event", "Category", "Company Type"]
CACHE_FILE = os.path.join("data", "research_cache_v3.json")
JOBS_DIR = os.path.join("data", "jobs")

os.makedirs("data", exist_ok=True)
os.makedirs(JOBS_DIR, exist_ok=True)

_cache_lock = threading.Lock()


def normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", str(name).strip().lower())


def save_json_atomic(data: dict, filepath: str) -> None:
    temp_file = filepath + f".{threading.get_ident()}.tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    for attempt in range(5):
        try:
            os.replace(temp_file, filepath)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05)


def load_research_cache() -> dict:
    with _cache_lock:
        if not os.path.exists(CACHE_FILE):
            return {}
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            return {}


def update_research_cache(normalized_name: str, research_results: list[dict]) -> None:
    with _cache_lock:
        cache = {}
        if os.path.exists(CACHE_FILE):
            try:
                with open(CACHE_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        cache = loaded
            except Exception:
                cache = {}
        cache[normalized_name] = research_results
        save_json_atomic(cache, CACHE_FILE)


def parse_company_excel(filepath: str) -> dict:
    """Read an Excel file, locate 'Company name' case-insensitively, and deduplicate."""
    df = pd.read_excel(filepath)

    matched_col = None
    for col in df.columns:
        if str(col).strip().lower() == "company name":
            matched_col = col
            break

    if matched_col is None:
        available = [str(c) for c in df.columns]
        raise ValueError(
            "Column 'Company name' (case-insensitive) not found. "
            f"Found columns: {', '.join(available) if available else 'none'}"
        )

    original_count = len(df)
    df = df.dropna(subset=[matched_col]).copy()

    seen: set[str] = set()
    companies: list[str] = []
    for raw_val in df[matched_col].tolist():
        cleaned = re.sub(r"\s+", " ", str(raw_val).strip())
        if not cleaned or cleaned.lower() == "nan":
            continue
        norm = normalize_name(cleaned)
        if norm not in seen:
            seen.add(norm)
            companies.append(cleaned)

    return {
        "original_count": int(original_count),
        "unique_count": len(companies),
        "duplicates_removed": int(original_count - len(companies)),
        "companies": companies,
    }


def export_formatted_excel(results: list[dict], output_path: str) -> None:
    """Export classified results into a cleanly formatted two-sheet Excel workbook."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Classified Companies"

    header_fill = PatternFill(start_color="14532D", end_color="14532D", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    even_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    odd_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
    thin_side = Side(style="thin", color="E2E8F0")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    indian_font = Font(name="Calibri", size=11, bold=True, color="166534")
    foreign_font = Font(name="Calibri", size=11, bold=True, color="1D4ED8")
    unverified_font = Font(name="Calibri", size=11, bold=True, color="B45309")
    default_font = Font(name="Calibri", size=11, color="0F172A")

    ws.append(OUTPUT_COLUMNS)
    ws.row_dimensions[1].height = 28
    for col_idx in range(1, len(OUTPUT_COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = cell_border

    col_max_widths = [len(h) for h in OUTPUT_COLUMNS]

    for row_idx, item in enumerate(results, start=2):
        row_values = [
            item.get("Company Name", ""),
            item.get("Origin", "Unverified"),
            item.get("Event", "N/A"),
            item.get("Category", "N/A"),
            item.get("Company Type", "N/A"),
        ]
        ws.append(row_values)
        ws.row_dimensions[row_idx].height = 22
        row_fill = even_fill if row_idx % 2 == 0 else odd_fill

        for col_idx, val in enumerate(row_values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.fill = row_fill
            cell.border = cell_border
            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            if col_idx == 2:
                if val == "Indian":
                    cell.font = indian_font
                elif val == "Unverified":
                    cell.font = unverified_font
                else:
                    cell.font = foreign_font
            else:
                cell.font = default_font

            text_len = len(str(val))
            if text_len > col_max_widths[col_idx - 1]:
                col_max_widths[col_idx - 1] = text_len

    for col_idx, max_len in enumerate(col_max_widths, start=1):
        width = min(max(max_len + 5, 16), 48)
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    ws.freeze_panes = "A2"
    last_row = max(len(results) + 1, 1)
    ws.auto_filter.ref = f"A1:E{last_row}"

    # Sheet 2: Summary
    summary_ws = wb.create_sheet(title="Summary")
    summary_header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    summary_ws.append(["Metric", "Count"])
    for col_idx in (1, 2):
        c = summary_ws.cell(row=1, column=col_idx)
        c.fill = summary_header_fill
        c.font = header_font
        c.border = cell_border
        c.alignment = Alignment(horizontal="left", vertical="center")
    summary_ws.row_dimensions[1].height = 26

    df_res = pd.DataFrame(results, columns=OUTPUT_COLUMNS) if results else pd.DataFrame(columns=OUTPUT_COLUMNS)
    summary_rows: list[tuple[str, int]] = [("Total Classified", len(df_res))]

    if not df_res.empty:
        summary_rows.append(("", 0))
        summary_rows.append(("Origin Breakdown", -1))
        for k, v in df_res["Origin"].value_counts().items():
            summary_rows.append((f"  {k}", int(v)))

        summary_rows.append(("", 0))
        summary_rows.append(("Event Breakdown", -1))
        for k, v in df_res["Event"].str.split(", ").explode().value_counts().items():
            summary_rows.append((f"  {k}", int(v)))

        summary_rows.append(("", 0))
        summary_rows.append(("Category Breakdown", -1))
        for k, v in df_res["Category"].str.split(", ").explode().value_counts().items():
            summary_rows.append((f"  {k}", int(v)))

        summary_rows.append(("", 0))
        summary_rows.append(("Company Type Breakdown", -1))
        for k, v in df_res["Company Type"].str.split(", ").explode().value_counts().items():
            summary_rows.append((f"  {k}", int(v)))

    for r_idx, (label, count) in enumerate(summary_rows, start=2):
        if count == 0 and label == "":
            summary_ws.append(["", ""])
            continue
        if count == -1:
            summary_ws.append([label, ""])
            c = summary_ws.cell(row=r_idx, column=1)
            c.font = Font(name="Calibri", size=11, bold=True, color="14532D")
            continue
        summary_ws.append([label, count])
        for col_idx in (1, 2):
            c = summary_ws.cell(row=r_idx, column=col_idx)
            c.font = default_font
            c.border = cell_border

    summary_ws.column_dimensions["A"].width = 32
    summary_ws.column_dimensions["B"].width = 14

    temp_xlsx = output_path + ".tmp.xlsx"
    wb.save(temp_xlsx)
    os.replace(temp_xlsx, output_path)


class JobManager:
    """Manages persistent, resumable classification jobs."""

    def __init__(self, max_workers: int = 3):
        self.max_workers = max_workers
        self._lock = threading.Lock()
        self._active_threads: dict[str, threading.Thread] = {}
        self._stop_events: dict[str, threading.Event] = {}
        self._runtime_keys: dict[str, dict[str, str]] = {}
        self._current_company: dict[str, str | None] = {}
        self._recover_interrupted_jobs()

    def _job_dir(self, job_id: str) -> str:
        return os.path.join(JOBS_DIR, job_id)

    def _meta_path(self, job_id: str) -> str:
        return os.path.join(self._job_dir(job_id), "meta.json")

    def _state_path(self, job_id: str) -> str:
        return os.path.join(self._job_dir(job_id), "state.json")

    def output_xlsx_path(self, job_id: str) -> str:
        return os.path.join(self._job_dir(job_id), "classified_companies.xlsx")

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def _recover_interrupted_jobs(self) -> None:
        """If the server restarted while a job was running, mark it paused so it can resume."""
        if not os.path.exists(JOBS_DIR):
            return
        for entry in os.listdir(JOBS_DIR):
            meta_file = self._meta_path(entry)
            if os.path.exists(meta_file):
                try:
                    with open(meta_file, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    if meta.get("status") == "running":
                        meta["status"] = "paused"
                        meta["updated_at"] = self._now()
                        save_json_atomic(meta, meta_file)
                except Exception:
                    pass

    def _read_meta(self, job_id: str) -> dict:
        path = self._meta_path(job_id)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Job not found: {job_id}")
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _read_state(self, job_id: str) -> dict:
        path = self._state_path(job_id)
        if not os.path.exists(path):
            return {"results": {}, "errors": {}}
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def create_job(
        self,
        filename: str,
        parsed_excel: dict,
        gemini_key: str | None = None,
        tavily_key: str | None = None,
    ) -> dict:
        job_id = uuid.uuid4().hex[:12]
        job_dir = self._job_dir(job_id)
        os.makedirs(job_dir, exist_ok=True)

        meta = {
            "job_id": job_id,
            "filename": filename,
            "original_count": parsed_excel["original_count"],
            "unique_count": parsed_excel["unique_count"],
            "duplicates_removed": parsed_excel["duplicates_removed"],
            "companies": parsed_excel["companies"],
            "status": "queued",
            "limit_provider": None,
            "limit_message": None,
            "current_company": None,
            "created_at": self._now(),
            "updated_at": self._now(),
        }
        state = {"results": {}, "errors": {}}

        save_json_atomic(meta, self._meta_path(job_id))
        save_json_atomic(state, self._state_path(job_id))

        with self._lock:
            self._runtime_keys[job_id] = {}
            if gemini_key:
                self._runtime_keys[job_id]["gemini"] = gemini_key.strip()
            if tavily_key:
                self._runtime_keys[job_id]["tavily"] = tavily_key.strip()

        self.start_job(job_id)
        return self.get_status(job_id)

    def start_job(self, job_id: str) -> None:
        with self._lock:
            existing = self._active_threads.get(job_id)
            if existing and existing.is_alive():
                return
            stop_event = threading.Event()
            self._stop_events[job_id] = stop_event

            meta = self._read_meta(job_id)
            meta["status"] = "running"
            meta["limit_provider"] = None
            meta["limit_message"] = None
            meta["updated_at"] = self._now()
            save_json_atomic(meta, self._meta_path(job_id))

            t = threading.Thread(
                target=self._run_job,
                args=(job_id, stop_event),
                daemon=True,
            )
            self._active_threads[job_id] = t
            t.start()

    def resume_job(
        self,
        job_id: str,
        gemini_key: str | None = None,
        tavily_key: str | None = None,
    ) -> dict:
        self._read_meta(job_id)  # Ensure exists
        with self._lock:
            keys = self._runtime_keys.setdefault(job_id, {})
            if gemini_key and gemini_key.strip():
                keys["gemini"] = gemini_key.strip()
            if tavily_key and tavily_key.strip():
                keys["tavily"] = tavily_key.strip()
        self.start_job(job_id)
        return self.get_status(job_id)

    def pause_job(self, job_id: str) -> dict:
        with self._lock:
            stop_event = self._stop_events.get(job_id)
            if stop_event:
                stop_event.set()
            meta = self._read_meta(job_id)
            if meta["status"] == "running":
                meta["status"] = "paused"
                meta["updated_at"] = self._now()
                save_json_atomic(meta, self._meta_path(job_id))
        return self.get_status(job_id)

    def end_job(self, job_id: str) -> dict:
        """Stop an active or paused job permanently so a new task can be started."""
        with self._lock:
            stop_event = self._stop_events.get(job_id)
            if stop_event:
                stop_event.set()
            self._current_company.pop(job_id, None)
            meta = self._read_meta(job_id)
            meta["status"] = "ended"
            meta["limit_provider"] = None
            meta["limit_message"] = None
            meta["current_company"] = None
            meta["updated_at"] = self._now()
            save_json_atomic(meta, self._meta_path(job_id))
        return self.get_status(job_id)

    def get_status(self, job_id: str) -> dict:
        with self._lock:
            meta = self._read_meta(job_id)
            state = self._read_state(job_id)

        results_map = state.get("results", {})
        errors_map = state.get("errors", {})
        total = meta["unique_count"]
        successful = len(results_map)
        failed = len(errors_map)
        processed = successful + failed
        percent = round((processed / total) * 100, 1) if total > 0 else 100.0

        return {
            "job_id": job_id,
            "filename": meta["filename"],
            "original_count": meta["original_count"],
            "unique_count": total,
            "duplicates_removed": meta["duplicates_removed"],
            "processed_count": processed,
            "successful_count": successful,
            "failed_count": failed,
            "percent": percent,
            "status": meta["status"],
            "limit_provider": meta.get("limit_provider"),
            "limit_message": meta.get("limit_message"),
            "current_company": self._current_company.get(job_id) or meta.get("current_company"),
            "errors": list(errors_map.values())[:25],
            "has_download": successful > 0,
            "updated_at": meta.get("updated_at"),
        }

    def get_snapshot(self, job_id: str) -> dict:
        """Return full resumable state so the browser can back it up in localStorage."""
        with self._lock:
            meta = self._read_meta(job_id)
            state = self._read_state(job_id)
        return {
            "job_id": job_id,
            "filename": meta["filename"],
            "original_count": meta["original_count"],
            "unique_count": meta["unique_count"],
            "duplicates_removed": meta["duplicates_removed"],
            "companies": meta["companies"],
            "results": state.get("results", {}),
            "errors": state.get("errors", {}),
            "status": meta["status"],
            "limit_provider": meta.get("limit_provider"),
            "limit_message": meta.get("limit_message"),
        }

    def restore_job(
        self,
        snapshot: dict,
        gemini_key: str | None = None,
        tavily_key: str | None = None,
        start: bool = True,
    ) -> dict:
        """Recreate a job on disk from a browser snapshot and optionally resume remaining companies."""
        raw_id = str(snapshot.get("job_id") or "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{4,32}", raw_id):
            raw_id = uuid.uuid4().hex[:12]

        job_dir = self._job_dir(raw_id)
        os.makedirs(job_dir, exist_ok=True)

        companies = [str(c) for c in snapshot.get("companies", []) if str(c).strip()]
        results = snapshot.get("results") or {}
        errors = snapshot.get("errors") or {}
        unique_count = int(snapshot.get("unique_count") or len(companies))

        status = snapshot.get("status") or "paused"
        if status == "running":
            status = "paused"

        meta = {
            "job_id": raw_id,
            "filename": snapshot.get("filename") or "companies.xlsx",
            "original_count": int(snapshot.get("original_count") or unique_count),
            "unique_count": unique_count,
            "duplicates_removed": int(snapshot.get("duplicates_removed") or 0),
            "companies": companies,
            "status": status,
            "limit_provider": snapshot.get("limit_provider"),
            "limit_message": snapshot.get("limit_message"),
            "current_company": None,
            "created_at": self._now(),
            "updated_at": self._now(),
        }
        state = {"results": results, "errors": errors}

        save_json_atomic(meta, self._meta_path(raw_id))
        save_json_atomic(state, self._state_path(raw_id))

        with self._lock:
            keys = self._runtime_keys.setdefault(raw_id, {})
            if gemini_key and gemini_key.strip():
                keys["gemini"] = gemini_key.strip()
            if tavily_key and tavily_key.strip():
                keys["tavily"] = tavily_key.strip()

        if start:
            self.start_job(raw_id)

        return self.get_status(raw_id)

    def build_download_file(self, job_id: str) -> str:
        with self._lock:
            meta = self._read_meta(job_id)
            state = self._read_state(job_id)
        ordered_results = self._ordered_results(meta["companies"], state["results"])
        out_path = self.output_xlsx_path(job_id)
        export_formatted_excel(ordered_results, out_path)
        return out_path

    def _ordered_results(self, companies: list[str], results_map: dict) -> list[dict]:
        ordered = []
        for company in companies:
            norm = normalize_name(company)
            if norm in results_map:
                ordered.append(results_map[norm])
        return ordered

    def _run_job(self, job_id: str, stop_event: threading.Event) -> None:
        meta = self._read_meta(job_id)
        companies: list[str] = meta["companies"]
        state = self._read_state(job_id)
        results_map: dict = state.get("results", {})
        errors_map: dict = state.get("errors", {})

        # Only process companies not yet successfully classified
        pending = [c for c in companies if normalize_name(c) not in results_map]

        research_cache = load_research_cache()

        with self._lock:
            keys = dict(self._runtime_keys.get(job_id, {}))

        gemini_key = keys.get("gemini")
        tavily_key = keys.get("tavily")

        limit_hit: tuple[str, str] | None = None
        state_lock = threading.Lock()
        processed_since_export = 0

        def process_one(company: str) -> None:
            nonlocal limit_hit, processed_since_export
            if stop_event.is_set():
                return

            norm = normalize_name(company)
            self._current_company[job_id] = company

            try:
                cached = research_cache.get(norm)
                if cached is not None:
                    research_results = cached
                else:
                    research_results = research_company(company, api_key=tavily_key)
                    research_cache[norm] = research_results
                    update_research_cache(norm, research_results)

                if stop_event.is_set():
                    return

                classification = classify_company(
                    company,
                    research_results,
                    api_key=gemini_key,
                )

                row = {
                    "Company Name": company,
                    "Origin": classification["origin"],
                    "Event": ", ".join(classification["event"]) or "N/A",
                    "Category": ", ".join(classification["category"]) or "N/A",
                    "Company Type": ", ".join(classification.get("company_type", [])) or "N/A",
                }

                with state_lock:
                    results_map[norm] = row
                    errors_map.pop(norm, None)
                    save_json_atomic(
                        {"results": results_map, "errors": errors_map},
                        self._state_path(job_id),
                    )
                    processed_since_export += 1
                    if processed_since_export >= 15:
                        processed_since_export = 0
                        ordered = self._ordered_results(companies, results_map)
                        export_formatted_excel(ordered, self.output_xlsx_path(job_id))

            except ApiLimitError as e:
                stop_event.set()
                with state_lock:
                    if limit_hit is None:
                        limit_hit = (e.provider, str(e))
            except Exception as e:
                with state_lock:
                    errors_map[norm] = {"company": company, "error": str(e)}
                    save_json_atomic(
                        {"results": results_map, "errors": errors_map},
                        self._state_path(job_id),
                    )

        if pending:
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = [executor.submit(process_one, c) for c in pending]
                for future in as_completed(futures):
                    try:
                        future.result()
                    except Exception:
                        pass

        # Finalize state & export formatted Excel
        with state_lock:
            ordered = self._ordered_results(companies, results_map)
            if ordered:
                export_formatted_excel(ordered, self.output_xlsx_path(job_id))

        with self._lock:
            self._current_company.pop(job_id, None)
            meta = self._read_meta(job_id)
            meta["current_company"] = None
            meta["updated_at"] = self._now()
            if meta.get("status") == "ended":
                pass
            elif limit_hit is not None:
                meta["status"] = "paused_for_keys"
                meta["limit_provider"] = limit_hit[0]
                meta["limit_message"] = limit_hit[1]
            elif stop_event.is_set():
                meta["status"] = "paused"
            else:
                meta["status"] = "completed"
            save_json_atomic(meta, self._meta_path(job_id))
            self._active_threads.pop(job_id, None)
