import os
import logging
import asyncio
import threading
from app.config import settings
from app.tasks.celery_app import celery_app
from app.services.extractor import DocumentExtractorService
from app.services.segmenter import SentenceSegmenterService
from app.services.matcher import DualTierMatcher
from app.services.database import DatabaseService

logger = logging.getLogger(__name__)


def run_async_in_thread(coro):
    """Runs a coroutine inside a separate thread to prevent event loop blockages in Celery Eager mode."""
    res = None
    err = None

    def target():
        nonlocal res, err
        try:
            res = asyncio.run(coro)
        except Exception as e:
            err = e

    t = threading.Thread(target=target)
    t.start()
    t.join()

    if err:
        raise err
    return res


@celery_app.task(bind=True, name="app.tasks.analysis.analyze_document_task")
def analyze_document_task(self, file_path: str, original_filename: str) -> dict:
    """
    Background Celery task to parse a document, fetch web references, and perform plagiarism analysis.
    Persists job outcome to SQLite analysis_jobs for cursor-paginated history.
    """
    logger.info(f"Starting analysis task for file: {original_filename} (temp path: {file_path})")
    job_id = self.request.id or "dummy_job"

    try:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"Temporary file not found at: {file_path}")

        with open(file_path, "rb") as f:
            content = f.read()

        text = DocumentExtractorService.extract_text(original_filename, content)
        sentences_data = SentenceSegmenterService.segment(text)

        sentences = [
            {
                "text": s["text"],
                "start_char": s["start_char"],
                "end_char": s["end_char"],
            }
            for s in sentences_data
        ]

        if settings.ENABLE_ONLINE_RETRIEVAL:
            try:
                from app.services.online_retriever import OnlineRetrieverService

                logger.info(f"Triggering online retrieval query generation for job: {job_id}")
                queries = OnlineRetrieverService.extract_search_queries(text)
                candidates = run_async_in_thread(OnlineRetrieverService.get_online_candidates(queries))
                run_async_in_thread(OnlineRetrieverService.seed_ephemeral_candidates(job_id, candidates))
            except Exception as e:
                logger.error(f"Failed to fetch/cache online candidate papers: {e}")

        matcher = DualTierMatcher()
        analysis_report = matcher.analyze_document(sentences_data, job_id=job_id)

        result = {
            "filename": original_filename,
            "text": text,
            "char_count": len(text),
            "sentence_count": len(sentences),
            "sentences": sentences,
            "analysis": analysis_report,
        }

        try:
            DatabaseService.update_analysis_job(
                job_id=job_id,
                status="completed",
                plagiarism_score=float(analysis_report.get("plagiarism_score", 0.0)),
                char_count=len(text),
                sentence_count=len(sentences),
                result_json=result,
            )
        except Exception as db_err:
            logger.warning(f"Could not persist completed job {job_id} to SQLite: {db_err}")

        return result

    except Exception as e:
        logger.error(f"Error in analyze_document_task: {str(e)}", exc_info=True)
        try:
            DatabaseService.update_analysis_job(
                job_id=job_id,
                status="failed",
                error_message=str(e)[:500],
            )
        except Exception:
            pass
        raise e

    finally:
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
                logger.info(f"Successfully deleted temp file: {file_path}")
            except Exception as e:
                logger.warning(f"Failed to delete temp file {file_path}: {e}")

        if settings.ENABLE_ONLINE_RETRIEVAL:
            try:
                from app.services.online_retriever import OnlineRetrieverService

                OnlineRetrieverService.prune_cache(job_id)
            except Exception as e:
                logger.error(f"Failed to prune cache for job {job_id}: {e}")
