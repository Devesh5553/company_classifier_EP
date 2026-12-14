import os
import shutil
import tempfile
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.classifier import classify_company, identify_ceo
from src.pipeline import (
    JobManager,
    load_research_cache,
    normalize_name,
    parse_company_excel,
    update_research_cache,
)
from src.research import ApiLimitError, research_ceo, research_company

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, "static")
os.makedirs(STATIC_DIR, exist_ok=True)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB

app = FastAPI(title="Company Classifier", version="2.0.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

job_manager = JobManager(max_workers=3)


class ResumeRequest(BaseModel):
    gemini_key: Optional[str] = None
    tavily_key: Optional[str] = None


class RestoreRequest(BaseModel):
    job_id: Optional[str] = None
    filename: str = "companies.xlsx"
    original_count: int = 0
    unique_count: int = 0
    duplicates_removed: int = 0
    companies: list[str]
    results: dict = {}
    errors: dict = {}
    status: str = "paused"
    limit_provider: Optional[str] = None
    limit_message: Optional[str] = None
    gemini_key: Optional[str] = None
    tavily_key: Optional[str] = None
    start: bool = True


@app.get("/", response_class=HTMLResponse)
async def index() -> FileResponse:
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-store"},
    )


class SingleClassifyRequest(BaseModel):
    company_name: str
    gemini_key: Optional[str] = None
    tavily_key: Optional[str] = None


@app.post("/api/classify-single")
async def classify_single(body: SingleClassifyRequest):
    company_name = body.company_name.strip()
    if not company_name:
        raise HTTPException(status_code=400, detail="Please enter a company name.")

    norm = normalize_name(company_name)
    cache = load_research_cache()

    try:
        research_results = cache.get(norm)
        from_cache = research_results is not None
        if research_results is None:
            research_results = research_company(company_name, api_key=body.tavily_key)
            update_research_cache(norm, research_results)

        classification = classify_company(
            company_name,
            research_results,
            api_key=body.gemini_key,
        )

        ceo_name = "N/A"
        if classification["origin"] != "Unverified":
            ceo_results = research_ceo(company_name, api_key=body.tavily_key)
            ceo_name = identify_ceo(
                company_name,
                ceo_results + research_results[:2],
                api_key=body.gemini_key,
            )

        return {
            "company_name": company_name,
            "origin": classification["origin"],
            "event": ", ".join(classification["event"]) or "N/A",
            "category": ", ".join(classification["category"]) or "N/A",
            "company_type": ", ".join(classification.get("company_type", [])) or "N/A",
            "ceo": ceo_name,
            "from_cache": from_cache,
            "sources": [
                {"title": r.get("title", ""), "url": r.get("url", "")}
                for r in research_results
                if r.get("url")
            ],
        }
    except ApiLimitError as e:
        return JSONResponse(
            status_code=429,
            content={"detail": str(e), "limit_provider": e.provider},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Classification failed: {e}") from e


@app.post("/api/jobs")
async def create_job(
    file: UploadFile = File(...),
    gemini_key: Optional[str] = Form(default=None),
    tavily_key: Optional[str] = Form(default=None),
):
    filename = file.filename or "companies.xlsx"
    ext = os.path.splitext(filename)[1].lower()
    if ext not in {".xlsx", ".xls"}:
        raise HTTPException(
            status_code=400,
            detail="Please upload a valid Excel file (.xlsx or .xls).",
        )

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp_path = tmp.name
            shutil.copyfileobj(file.file, tmp)

        if os.path.getsize(tmp_path) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=400,
                detail="File exceeds the 20 MB size limit.",
            )

        parsed = parse_company_excel(tmp_path)
        if parsed["unique_count"] == 0:
            raise HTTPException(
                status_code=400,
                detail="No valid company names were found in the uploaded file.",
            )

        status = job_manager.create_job(
            filename=filename,
            parsed_excel=parsed,
            gemini_key=gemini_key,
            tavily_key=tavily_key,
        )
        return status

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to process file: {e}") from e
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


@app.get("/api/jobs/{job_id}/status")
async def get_job_status(job_id: str):
    try:
        return job_manager.get_status(job_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/api/jobs/{job_id}/snapshot")
async def get_job_snapshot(job_id: str):
    try:
        return job_manager.get_snapshot(job_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/jobs/restore")
async def restore_job(body: RestoreRequest):
    if not body.companies:
        raise HTTPException(status_code=400, detail="Snapshot has no companies.")
    return job_manager.restore_job(
        snapshot=body.model_dump(exclude={"gemini_key", "tavily_key", "start"}),
        gemini_key=body.gemini_key,
        tavily_key=body.tavily_key,
        start=body.start,
    )


@app.post("/api/jobs/{job_id}/resume")
async def resume_job(job_id: str, body: ResumeRequest):
    try:
        return job_manager.resume_job(
            job_id=job_id,
            gemini_key=body.gemini_key,
            tavily_key=body.tavily_key,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/jobs/{job_id}/pause")
async def pause_job(job_id: str):
    try:
        return job_manager.pause_job(job_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.post("/api/jobs/{job_id}/end")
async def end_job(job_id: str):
    try:
        return job_manager.end_job(job_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@app.get("/api/jobs/{job_id}/download")
async def download_results(job_id: str):
    try:
        status = job_manager.get_status(job_id)
        if not status["has_download"]:
            raise HTTPException(
                status_code=400,
                detail="No classified companies are available to download yet.",
            )
        xlsx_path = job_manager.build_download_file(job_id)
        return FileResponse(
            xlsx_path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="classified_companies.xlsx",
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
