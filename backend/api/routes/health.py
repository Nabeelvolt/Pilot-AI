from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from fastapi import APIRouter
from config import settings
from services.ingestion import get_total_chunk_count
from services.supabase_client import get_supabase
from groq import Groq

router = APIRouter()


def _check_groq() -> bool:
    if not settings.GROQ_API_KEY:
        return False
    try:
        Groq(api_key=settings.GROQ_API_KEY, timeout=3.0).models.list()
        return True
    except Exception:
        return False


def _check_supabase() -> tuple[bool, int]:
    try:
        get_supabase().table("documents").select("doc_id").limit(1).execute()
        return True, get_total_chunk_count()
    except Exception:
        return False, 0


@router.get("/health")
def health_check():
    groq_ok = False
    supabase_ok = False
    total_chunks = 0

    # Cap external probe latency so Railway's /api/health check never times out
    executor = ThreadPoolExecutor(max_workers=2)
    try:
        fut_groq = executor.submit(_check_groq)
        fut_supa = executor.submit(_check_supabase)
        try:
            groq_ok = fut_groq.result(timeout=3.5)
        except (FuturesTimeoutError, Exception):
            groq_ok = False
        try:
            supabase_ok, total_chunks = fut_supa.result(timeout=3.5)
        except (FuturesTimeoutError, Exception):
            supabase_ok, total_chunks = False, 0
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    return {
        "status": "ok",
        "environment": settings.ENVIRONMENT,
        "groq_connected": groq_ok,
        "supabase_connected": supabase_ok,
        "primary_model": settings.PRIMARY_LLM,
        "fallback_model": settings.FALLBACK_LLM,
        "embedding_service": "Jina AI API (jina-embeddings-v3, 1024-dim)",
        "vector_db": "Supabase pgvector (PostgreSQL)",
        "total_chunks_indexed": total_chunks,
        "monthly_cost": "~£4/month (Railway backend only)",
    }
