import os
import json
import time
import logging
from groq import Groq
import google.generativeai as genai
from config import settings

logger = logging.getLogger(__name__)

# Initialise both clients at startup
groq_client = Groq(api_key=settings.GROQ_API_KEY) if settings.GROQ_API_KEY else None
if settings.GEMINI_API_KEY:
    genai.configure(api_key=settings.GEMINI_API_KEY)
    gemini_model = genai.GenerativeModel(settings.FALLBACK_LLM)
else:
    gemini_model = None

def _strip_fences(content: str) -> str:
    content = (content or "").strip()
    if content.startswith("```"):
        lines = content.split("\n")
        content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    return content.strip()


def _discover_groq_chat_models(exclude: set[str]) -> list[str]:
    if not groq_client:
        return []
    skip_tokens = ("whisper", "tts", "playai", "guard", "orpheus", "embed", "allam", "safeguard")
    preferred_prefixes = (
        "llama-3.3-70b",
        "meta-llama/llama-4-maverick",
        "meta-llama/llama-4-scout",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "qwen/",
        "llama-3.1-8b",
        "llama",
    )
    try:
        models = [
            m.id for m in groq_client.models.list().data
            if m.id not in exclude and not any(tok in m.id.lower() for tok in skip_tokens)
        ]
    except Exception:
        return []

    def rank(mid: str) -> int:
        low = mid.lower()
        for idx, pref in enumerate(preferred_prefixes):
            if pref in low:
                return idx
        return len(preferred_prefixes)

    models.sort(key=rank)
    return models[:3]


def call_llm(system_prompt: str, user_prompt: str,
             max_tokens: int = 3000, temperature: float = 0.0,
             require_json: bool = True) -> str:
    """
    Call Groq first (auto-discovering active Groq models if PRIMARY_LLM was retired),
    then Cohere if configured, then Gemini.
    """
    groq_last_err = None

    # ── ATTEMPT 1: Groq (primary — fastest free inference) ────────────────────
    if groq_client:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        candidates = [settings.PRIMARY_LLM]
        tried = set()

        while candidates:
            model_id = candidates.pop(0)
            if not model_id or model_id in tried:
                continue
            tried.add(model_id)
            try:
                logger.info(f"Calling Groq [{model_id}]")
                response = groq_client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    response_format={"type": "json_object"} if require_json else None,
                )
                content = _strip_fences(response.choices[0].message.content)
                logger.info(f"Groq [{model_id}] success — {response.usage.total_tokens} tokens used")
                return content
            except Exception as e:
                groq_last_err = e
                err_str = str(e).lower()
                logger.warning(f"Groq [{model_id}] error: {e}")
                if require_json and ("json_validate" in err_str or "response_format" in err_str):
                    try:
                        plain_msgs = [
                            {"role": "system", "content": system_prompt + "\nRespond ONLY with valid JSON."},
                            {"role": "user", "content": user_prompt},
                        ]
                        response = groq_client.chat.completions.create(
                            model=model_id,
                            messages=plain_msgs,
                            max_tokens=max_tokens,
                            temperature=temperature,
                        )
                        return _strip_fences(response.choices[0].message.content)
                    except Exception as e2:
                        groq_last_err = e2
                if len(tried) == 1:
                    candidates.extend(_discover_groq_chat_models(exclude=tried))

    # ── ATTEMPT 2: Cohere (if COHERE_API_KEY is configured) ───────────────────
    cohere_key = (os.getenv("COHERE_API_KEY") or "").strip()
    cohere_last_err = None
    if cohere_key:
        try:
            import cohere
            co = cohere.ClientV2(api_key=cohere_key) if hasattr(cohere, "ClientV2") else None
            prompt_suffix = "\n\nRespond ONLY with valid JSON. No markdown fences." if require_json else ""
            if co is not None:
                res = co.chat(
                    model="command-a-03-2025",
                    messages=[
                        {"role": "system", "content": system_prompt + prompt_suffix},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=temperature,
                )
                text = res.message.content[0].text
                logger.info("Cohere ClientV2 chat success")
                return _strip_fences(text)
        except Exception as e:
            cohere_last_err = e
            logger.warning(f"Cohere fallback failed: {e}")

    # ── ATTEMPT 3: Gemini (fallback) ──────────────────────────────────────────
    gemini_last_err = None
    if settings.GEMINI_API_KEY:
        candidate_models = []
        for m in [settings.FALLBACK_LLM, "gemini-2.5-flash", "gemini-2.0-flash"]:
            if m and m not in candidate_models:
                candidate_models.append(m)
        for model_name in candidate_models:
            try:
                logger.info(f"Calling Gemini [{model_name}]")
                combined = f"{system_prompt}\n\n---\n\n{user_prompt}"
                if require_json:
                    combined += "\n\nRespond ONLY with valid JSON. No markdown, no preamble, no ```json fences."
                model = genai.GenerativeModel(model_name)
                result = model.generate_content(combined)
                logger.info(f"Gemini [{model_name}] success")
                return _strip_fences(result.text)
            except Exception as e:
                gemini_last_err = e
                logger.warning(f"Gemini [{model_name}] failed: {e}")

    raise RuntimeError(
        f"LLM providers failed. Groq: {groq_last_err} | Cohere: {cohere_last_err} | Gemini: {gemini_last_err}"
    )
