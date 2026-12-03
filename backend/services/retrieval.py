"""
Retrieval service — cloud version.
Embeds query via Jina AI → queries Supabase pgvector via
match_policy_chunks SQL function → returns ranked chunks.
"""

import logging
import re
from typing import List, Optional

from services.supabase_client import get_supabase
from services.embedding_client import embed_query

logger = logging.getLogger(__name__)

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "will", "would", "should", "could", "have", "has", "had", "into", "onto",
    "under", "over", "near", "site", "application", "proposed", "development",
}


def _keyword_fallback_retrieve(
    query: str,
    n_results: int = 12,
    lpa_code: Optional[str] = None,
    doc_types: Optional[List[str]] = None,
) -> List[dict]:
    """
    Fallback retrieval when Jina embedding API is unavailable or quota-exhausted.
    Fetches lightweight metadata + text (excluding heavy vector column) from Supabase
    and ranks chunks by lexical term overlap so Cohere Rerank / LLM still receive
    accurate policy sections.
    """
    try:
        supabase = get_supabase()
        q = supabase.table("policy_chunks").select(
            "chunk_id, chunk_text, doc_type, document_title, policy_reference, "
            "section_title, page_number, lpa_code, date_effective"
        )
        if lpa_code:
            q = q.in_("lpa_code", [lpa_code, "national", "central_lincolnshire"])
        if doc_types:
            q = q.in_("doc_type", doc_types)
        res = q.limit(1500).execute()
        rows = res.data or []
    except Exception as e:
        logger.error(f"Keyword fallback retrieval error: {e}")
        return []

    tokens = [
        t for t in re.findall(r"[a-z0-9]{3,}", query.lower())
        if t not in _STOPWORDS
    ]
    if not tokens:
        tokens = query.lower().split()

    scored = []
    for row in rows:
        haystack = " ".join([
            str(row.get("policy_reference") or ""),
            str(row.get("section_title") or ""),
            str(row.get("chunk_text") or ""),
        ]).lower()
        hits = sum(1 for tok in set(tokens) if tok in haystack)
        if hits > 0 or not tokens:
            score = round(min(0.95, hits / max(len(set(tokens)), 1)), 3)
            scored.append((score, row))

    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored and rows:
        scored = [(0.1, r) for r in rows[:n_results]]

    chunks = []
    for i, (score, row) in enumerate(scored[:n_results]):
        chunks.append({
            "chunk_id":         f"C{i+1}",
            "text":             row.get("chunk_text", ""),
            "relevance":        score,
            "doc_type":         row.get("doc_type", ""),
            "document_title":   row.get("document_title", ""),
            "policy_reference": row.get("policy_reference", ""),
            "section_title":    row.get("section_title", ""),
            "page_number":      str(row.get("page_number", "")),
            "lpa_code":         row.get("lpa_code", ""),
            "date_effective":   row.get("date_effective", ""),
        })
    return chunks


def retrieve_chunks(
    query: str,
    n_results: int = 12,
    lpa_code: Optional[str] = None,
    doc_types: Optional[List[str]] = None,
) -> List[dict]:
    """
    Embed query with Jina AI → call Supabase pgvector similarity search.
    Falls back cleanly to lexical + Cohere rerank if Jina API fails.
    """
    if not query.strip():
        return []

    supabase = get_supabase()

    # Embed query using Jina AI (task='retrieval.query')
    try:
        query_vec = embed_query(query)
    except Exception as e:
        logger.warning(f"Jina embed_query failed ({e}); using lexical fallback retrieval.")
        return _keyword_fallback_retrieve(
            query=query, n_results=n_results, lpa_code=lpa_code, doc_types=doc_types
        )

    # Call Supabase RPC function for similarity search
    params = {
        "query_embedding": query_vec,
        "match_count": n_results,
        "filter_lpa": lpa_code,
        "filter_doc_types": doc_types,
    }

    try:
        result = supabase.rpc("match_policy_chunks", params).execute()
        rows = result.data or []
    except Exception as e:
        logger.error(f"Supabase retrieval error: {e}")
        return []

    chunks = []
    for i, row in enumerate(rows):
        chunks.append({
            "chunk_id":         f"C{i+1}",
            "text":             row.get("chunk_text", ""),
            "relevance":        round(float(row.get("relevance", 0)), 3),
            "doc_type":         row.get("doc_type", ""),
            "document_title":   row.get("document_title", ""),
            "policy_reference": row.get("policy_reference", ""),
            "section_title":    row.get("section_title", ""),
            "page_number":      str(row.get("page_number", "")),
            "lpa_code":         row.get("lpa_code", ""),
            "date_effective":   row.get("date_effective", ""),
        })

    chunks.sort(key=lambda x: x["relevance"], reverse=True)
    return chunks


import cohere
import os

_cohere_client = None


def _get_cohere_client():
    global _cohere_client
    api_key = (os.getenv("COHERE_API_KEY") or "").strip()
    if not api_key:
        return None
    if _cohere_client is None:
        _cohere_client = cohere.Client(api_key=api_key)
    return _cohere_client


def rerank_chunks(query: str, chunks: List[dict], top_n: int = 5) -> List[dict]:
    """
    Use Cohere Re-Ranker to score relevance of retrieved chunks against the original query.
    Returns the top_n chunks.
    """
    if not chunks:
        return chunks
    co = _get_cohere_client()
    if co is None:
        return chunks[:top_n]
    docs = [c["text"] for c in chunks]
    try:
        results = co.rerank(
            model="rerank-english-v3.0",
            query=query,
            documents=docs,
            top_n=top_n,
        )
        reranked = []
        for r in results.results:
            chunk = chunks[r.index].copy()
            chunk["relevance"] = round(r.relevance_score, 3)
            chunk["chunk_id"] = f"C{len(reranked)+1}"
            reranked.append(chunk)
        return reranked
    except Exception as e:
        logger.error(f"Cohere reranking error: {e}")
        # Fallback to original chunks if reranking fails
        return chunks[:top_n]

def multi_query_retrieve(
    queries: List[str],
    top_k: int = 15,
    lpa_code: Optional[str] = None,
) -> List[dict]:
    """
    Run multiple queries, merge and deduplicate results.
    Returns top_k unique chunks by best relevance score.
    """
    seen = {}
    for q in queries:
        for chunk in retrieve_chunks(q, n_results=12, lpa_code=lpa_code):
            key = chunk["text"][:100]
            if key not in seen or chunk["relevance"] > seen[key]["relevance"]:
                seen[key] = chunk

    merged = sorted(seen.values(), key=lambda x: x["relevance"], reverse=True)
    
    # We retrieve more initially, then re-rank down to top_k
    # Use the first query as the main semantic intent for re-ranking
    main_query = queries[0] if queries else ""
    if main_query and len(merged) > 0:
        return rerank_chunks(main_query, merged[:30], top_n=top_k)
    
    for i, chunk in enumerate(merged[:top_k]):
        chunk["chunk_id"] = f"C{i+1}"
    return merged[:top_k]
