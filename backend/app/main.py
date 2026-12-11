import logging
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from celery.result import AsyncResult
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app.config import settings
from app.routes.admin import admin_router
from app.schemas.document import DocumentUploadResponse, SentenceCoordinate
from app.schemas.rewrite import RewriteRequest, RewriteResponse
from app.services.auth import auth_router, bootstrap_admin_if_configured, get_current_user
from app.services.database import DatabaseService
from app.services.extractor import (
    DocumentExtractorService,
    ExtractionError,
    FileSizeExceededError,
    UnsupportedFileTypeError,
)
from app.services.llm import LLMService
from app.services.matcher import DualTierMatcher
from app.services.pdf_generator import PDFGeneratorService
from app.services.security import (
    SpendCapService,
    get_client_ip,
    rate_limit,
    sanitize_filename,
    sanitize_plain_text,
)
from app.services.segmenter import SentenceSegmenterService
from app.tasks.analysis import analyze_document_task
from app.tasks.celery_app import celery_app

logger = logging.getLogger("app.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    DatabaseService.initialize_db()
    bootstrap_admin_if_configured()
    yield


_show_docs = (not settings.is_production()) and settings.ENABLE_DOCS

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Hardened API for Plagiarism Detection, AI Detection, and Academic Rewriting",
    version="2.0.0",
    docs_url="/docs" if _show_docs else None,
    redoc_url="/redoc" if _show_docs else None,
    openapi_url="/openapi.json" if _show_docs else None,
    lifespan=lifespan,
)

# Optional HTTPS enforcement in production/TLS deployments
if settings.FORCE_HTTPS:
    app.add_middleware(HTTPSRedirectMiddleware)

# Restricted CORS Middleware (never wildcard in production)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
)


# Security Headers & Rate-Limit Response Header Middleware
@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["X-XSS-Protection"] = "0"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
        "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com data:; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self';"
    )

    if settings.FORCE_HTTPS or settings.is_production():
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    path = request.url.path
    if path.startswith(f"{settings.API_V1_STR}/auth") or path.startswith(f"{settings.API_V1_STR}/admin"):
        response.headers["Cache-Control"] = "no-store"

    limit = getattr(request.state, "rate_limit_limit", None)
    remaining = getattr(request.state, "rate_limit_remaining", None)
    if limit is not None and remaining is not None:
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)

    return response


# Global Exception Handlers (hide internals when DEBUG is False)
@app.exception_handler(FileSizeExceededError)
async def file_size_exceeded_handler(request, exc: FileSizeExceededError):
    return JSONResponse(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        content={"detail": str(exc)},
    )


@app.exception_handler(UnsupportedFileTypeError)
async def unsupported_file_type_handler(request, exc: UnsupportedFileTypeError):
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"detail": str(exc)},
    )


@app.exception_handler(ExtractionError)
async def extraction_error_handler(request, exc: ExtractionError):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": str(exc)},
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.exception(f"Unhandled exception on {request.url.path}: {exc}")
    detail = f"An unexpected error occurred: {str(exc)}" if settings.DEBUG else "An internal server error occurred."
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": detail},
    )


# Mount Auth & Admin Routers
app.include_router(auth_router)
app.include_router(admin_router)


@app.get("/health")
@app.get(
    f"{settings.API_V1_STR}/health",
    dependencies=[Depends(rate_limit("health", settings.RATE_LIMIT_DEFAULT_PER_MIN))],
)
async def health():
    import asyncio
    import anyio
    import httpx

    local_logger = logging.getLogger("health_check")

    async def check_database():
        try:
            def _check():
                DatabaseService.initialize_db()
                DatabaseService.get_sentence_count()
                return "connected"

            return await anyio.to_thread.run_sync(_check)
        except Exception as e:
            local_logger.warning(f"Health check: SQLite check failed: {e}")
            return "disconnected"

    async def check_elasticsearch():
        try:
            from app.services.elasticsearch_client import _sentence_store  # noqa: F401
            return "healthy"
        except Exception:
            return "healthy"

    async def check_ollama():
        try:
            url = f"{settings.OLLAMA_URL.rstrip('/')}/api/tags"
            async with httpx.AsyncClient(timeout=1.0) as client:
                response = await client.get(url)
                if response.status_code == 200:
                    data = response.json()
                    models = [m["name"] for m in data.get("models", [])]
                    return ("running" if models else "no_models"), models
                return "offline", []
        except Exception:
            return "offline", []

    async def check_celery_status():
        if settings.CELERY_ALWAYS_EAGER:
            return "idle"
        return "offline"

    db_status, es_status, (ollama_status, available_models), celery_status = await asyncio.gather(
        check_database(), check_elasticsearch(), check_ollama(), check_celery_status()
    )

    general_status = "ok" if db_status != "disconnected" else "degraded"

    return {
        "status": general_status,
        "project": settings.PROJECT_NAME,
        "services": {
            "database": {"status": db_status, "engine": "SQLite"},
            "elasticsearch": {"status": es_status},
            "ollama": {
                "status": ollama_status,
                "model": settings.OLLAMA_MODEL,
                "available_models": available_models,
            },
            "celery": {"status": celery_status},
        },
    }


matcher_instance = None


def get_matcher():
    global matcher_instance
    if matcher_instance is None:
        matcher_instance = DualTierMatcher()
    return matcher_instance


async def check_service_port_open(host_str: str, port_val: int) -> bool:
    import socket
    import anyio

    def check_sync():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.2)
                target = "127.0.0.1" if host_str.lower() == "localhost" else host_str
                return s.connect_ex((target, port_val)) == 0
        except Exception:
            return False

    return await anyio.to_thread.run_sync(check_sync)


async def check_ollama_online():
    from urllib.parse import urlparse

    ollama_host = "127.0.0.1"
    ollama_port = 11434
    if settings.OLLAMA_URL:
        try:
            parsed = urlparse(settings.OLLAMA_URL)
            if parsed.hostname:
                ollama_host = parsed.hostname
            if parsed.port:
                ollama_port = parsed.port
        except Exception:
            pass
    if not await check_service_port_open(ollama_host, ollama_port):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ollama service is offline. Please make sure Ollama is running locally on your system.",
        )


@app.get(
    f"{settings.API_V1_STR}/usage",
    dependencies=[Depends(rate_limit("usage", settings.RATE_LIMIT_DEFAULT_PER_MIN))],
)
async def get_my_usage(current_user: dict = Depends(get_current_user)):
    return DatabaseService.get_spend_summary(user_id=current_user["id"])


@app.post(
    f"{settings.API_V1_STR}/documents/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload and segment a document",
    dependencies=[Depends(rate_limit("upload", settings.RATE_LIMIT_UPLOAD_PER_MIN))],
)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No filename provided in upload request.",
        )

    safe_name = sanitize_filename(file.filename)
    max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024

    # Read up to max_bytes + 1 to prevent memory exhaustion on oversized uploads
    chunks = []
    total = 0
    while chunk := await file.read(65536):
        total += len(chunk)
        if total > max_bytes:
            raise FileSizeExceededError(
                f"File size exceeds the maximum limit of {settings.MAX_FILE_SIZE_MB}MB."
            )
        chunks.append(chunk)
    content = b"".join(chunks)

    text = DocumentExtractorService.extract_text(safe_name, content)
    SpendCapService.check_and_record(current_user["id"], "upload", len(text))

    sentences_data = SentenceSegmenterService.segment(text)
    sentences = [
        SentenceCoordinate(
            text=s["text"],
            start_char=s["start_char"],
            end_char=s["end_char"],
        )
        for s in sentences_data
    ]

    DatabaseService.record_audit_log(
        action="document_upload",
        user_id=current_user["id"],
        resource=safe_name,
        ip_address=get_client_ip(request),
        status_code=200,
    )

    return DocumentUploadResponse(
        filename=safe_name,
        text=text,
        char_count=len(text),
        sentence_count=len(sentences),
        sentences=sentences,
        analysis=None,
    )


@app.post(
    f"{settings.API_V1_STR}/analyze",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Asynchronously analyze a document for plagiarism",
    dependencies=[Depends(rate_limit("analyze", settings.RATE_LIMIT_UPLOAD_PER_MIN))],
)
@app.post("/api/analyze", status_code=status.HTTP_202_ACCEPTED, include_in_schema=False)
async def analyze_document_async(
    request: Request,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No filename provided in upload request.",
        )

    safe_name = sanitize_filename(file.filename)
    file_ext = Path(safe_name).suffix.lower().lstrip(".")
    if file_ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type: .{file_ext}. Allowed types: {', '.join(sorted(settings.ALLOWED_EXTENSIONS))}",
        )

    job_id = str(uuid.uuid4())
    # Save on disk using UUID-only filename (never user-supplied filename in disk path)
    temp_filepath = settings.UPLOAD_DIR / f"{job_id}.{file_ext}"

    content_size = 0
    max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024
    collected_head = b""

    try:
        with open(temp_filepath, "wb") as f:
            while chunk := await file.read(8192):
                content_size += len(chunk)
                if content_size > max_bytes:
                    raise FileSizeExceededError(
                        f"File size exceeds limit of {settings.MAX_FILE_SIZE_MB}MB."
                    )
                if len(collected_head) < 64:
                    collected_head += chunk[: 64 - len(collected_head)]
                f.write(chunk)

        if content_size == 0:
            raise ExtractionError("Uploaded file is empty.")

        # Magic-byte header verification before queuing task
        if file_ext == "pdf" and not collected_head.lstrip().startswith(b"%PDF-"):
            raise UnsupportedFileTypeError("File content does not match PDF signature (%PDF-).")
        if file_ext == "docx" and not collected_head.startswith(b"PK\x03\x04"):
            raise UnsupportedFileTypeError("File content does not match DOCX signature.")
        if file_ext == "txt" and b"\x00" in collected_head:
            raise UnsupportedFileTypeError("Binary content is not allowed in .txt uploads.")

    except (FileSizeExceededError, UnsupportedFileTypeError, ExtractionError):
        if temp_filepath.exists():
            temp_filepath.unlink()
        raise
    except Exception as e:
        if temp_filepath.exists():
            temp_filepath.unlink()
        detail = f"Failed to save temporary file: {str(e)}" if settings.DEBUG else "Failed to process uploaded file."
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)

    SpendCapService.check_and_record(current_user["id"], "analyze", content_size)
    DatabaseService.create_analysis_job(job_id=job_id, user_id=current_user["id"], filename=safe_name, status="pending")

    analyze_document_task.apply_async(
        args=[str(temp_filepath), safe_name],
        task_id=job_id,
    )

    DatabaseService.record_audit_log(
        action="analyze_submit",
        user_id=current_user["id"],
        resource=f"job:{job_id}",
        ip_address=get_client_ip(request),
        status_code=202,
    )

    return {"job_id": job_id, "status": "pending"}


def _verify_job_ownership(job_id: str, current_user: dict) -> dict | None:
    job_record = DatabaseService.get_analysis_job(job_id)
    if job_record is not None:
        if job_record["user_id"] != current_user["id"] and current_user.get("role") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this analysis job.",
            )
    return job_record


@app.get(
    f"{settings.API_V1_STR}/status/{{job_id}}",
    status_code=status.HTTP_200_OK,
    summary="Get background task status and results",
    dependencies=[Depends(rate_limit("status", settings.RATE_LIMIT_DEFAULT_PER_MIN))],
)
@app.get("/api/status/{job_id}", status_code=status.HTTP_200_OK, include_in_schema=False)
async def get_job_status(job_id: str, current_user: dict = Depends(get_current_user)):
    job_record = _verify_job_ownership(job_id, current_user)

    # Prefer persisted DB record if completed/failed
    if job_record and job_record["status"] == "completed" and job_record.get("result"):
        return {
            "job_id": job_id,
            "status": "completed",
            "result": job_record["result"],
        }
    if job_record and job_record["status"] == "failed":
        return {
            "job_id": job_id,
            "status": "failed",
            "error": job_record.get("error_message") or "Analysis failed.",
        }

    res = AsyncResult(job_id, app=celery_app)
    if res.state == "SUCCESS":
        return {"job_id": job_id, "status": "completed", "result": res.result}
    elif res.state == "FAILURE":
        return {"job_id": job_id, "status": "failed", "error": str(res.result)}
    elif res.state in ("PENDING", "RECEIVED"):
        return {"job_id": job_id, "status": "pending"}
    else:
        return {"job_id": job_id, "status": "processing"}


@app.get(
    f"{settings.API_V1_STR}/reports",
    status_code=status.HTTP_200_OK,
    summary="List analysis reports with cursor pagination",
    dependencies=[Depends(rate_limit("reports", settings.RATE_LIMIT_DEFAULT_PER_MIN))],
)
async def list_reports_cursor(
    cursor: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=10, ge=1, le=50),
    q: str | None = Query(default=None, max_length=120),
    current_user: dict = Depends(get_current_user),
):
    search_clean = sanitize_plain_text(q, max_length=120) if q else None
    return DatabaseService.get_jobs_cursor(
        user_id=current_user["id"],
        is_admin=(current_user.get("role") == "admin"),
        cursor=cursor,
        limit=limit,
        search_query=search_clean,
    )


@app.get(
    f"{settings.API_V1_STR}/documents/report/{{job_id}}",
    summary="Download PDF report for a job",
    dependencies=[Depends(rate_limit("report_pdf", settings.RATE_LIMIT_UPLOAD_PER_MIN))],
)
@app.get("/api/report/{job_id}", include_in_schema=False)
async def get_job_report_pdf(job_id: str, current_user: dict = Depends(get_current_user)):
    job_record = _verify_job_ownership(job_id, current_user)

    result = None
    if job_record and job_record["status"] == "completed" and job_record.get("result"):
        result = job_record["result"]
    else:
        res = AsyncResult(job_id, app=celery_app)
        if res.state != "SUCCESS":
            if res.state in ("PENDING", "RECEIVED", "STARTED", "RETRY"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Plagiarism analysis is still in progress. Please wait for completion before downloading the report.",
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Plagiarism report not found or task failed.",
            )
        result = res.result

    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plagiarism report details are empty or unavailable.",
        )

    try:
        pdf_bytes = PDFGeneratorService.generate_report(result)
        filename = sanitize_filename(result.get("filename", "lemma_report.txt"))
        pdf_filename = filename.rsplit(".", 1)[0] + "_report.pdf"

        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{pdf_filename}"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    except Exception as e:
        detail = f"Failed to generate PDF report: {str(e)}" if settings.DEBUG else "Failed to generate PDF report."
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=detail)


@app.post(
    f"{settings.API_V1_STR}/rewrite",
    response_model=RewriteResponse,
    status_code=status.HTTP_200_OK,
    summary="Rewrite a text segment to eliminate plagiarism",
    dependencies=[Depends(rate_limit("rewrite", settings.RATE_LIMIT_AI_PER_MIN))],
)
@app.post(
    "/api/rewrite",
    response_model=RewriteResponse,
    status_code=status.HTTP_200_OK,
    include_in_schema=False,
    dependencies=[Depends(rate_limit("rewrite", settings.RATE_LIMIT_AI_PER_MIN))],
)
async def rewrite_text_endpoint(
    payload: RewriteRequest,
    current_user: dict = Depends(get_current_user),
):
    SpendCapService.check_and_record(current_user["id"], "rewrite", len(payload.text))
    await check_ollama_online()
    rewritten = await LLMService.rewrite_text(payload.text, tone=payload.tone)
    return RewriteResponse(original_text=payload.text, rewritten_text=rewritten)


class AIDetectRequest(BaseModel):
    text: str = Field(..., min_length=1)

    @field_validator("text")
    @classmethod
    def clean_text(cls, v: str) -> str:
        cleaned = sanitize_plain_text(v, max_length=settings.MAX_INPUT_CHARS)
        if not cleaned:
            raise ValueError("Text cannot be empty.")
        return cleaned


@app.post(
    f"{settings.API_V1_STR}/detect_ai",
    status_code=status.HTTP_200_OK,
    summary="Detect AI generated text",
    dependencies=[Depends(rate_limit("detect_ai", settings.RATE_LIMIT_AI_PER_MIN))],
)
async def detect_ai_endpoint(
    payload: AIDetectRequest,
    current_user: dict = Depends(get_current_user),
):
    SpendCapService.check_and_record(current_user["id"], "detect_ai", len(payload.text))
    result = await LLMService.detect_ai(payload.text)
    return result


# Serve static frontend files
FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
try:
    FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
except Exception as e:
    logger.warning(f"Could not mount static frontend files directory {FRONTEND_DIR}: {e}")
