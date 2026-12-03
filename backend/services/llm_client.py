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

def call_llm(system_prompt: str, user_prompt: str,
             max_tokens: int = 3000, temperature: float = 0.0,
             require_json: bool = True) -> str:
    """
    Call Groq first. If rate-limited or unavailable, fall back to Gemini.
    Returns raw string (JSON string if require_json=True).
    Raises RuntimeError if both providers fail.
    """

    # ── ATTEMPT 1: Groq (primary — fastest free inference) ────────────────────
    if groq_client:
        try:
            logger.info(f"Calling Groq [{settings.PRIMARY_LLM}]")
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
            response = groq_client.chat.completions.create(
                model=settings.PRIMARY_LLM,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                # Groq supports response_format for JSON mode
                response_format={"type": "json_object"} if require_json else None,
            )
            content = response.choices[0].message.content
            logger.info(f"Groq success — {response.usage.total_tokens} tokens used")
            return content
        except Exception as e:
            error_str = str(e)
            if "rate_limit" in error_str.lower() or "429" in error_str:
                logger.warning(f"Groq rate limit hit — falling back to Gemini: {e}")
            else:
                logger.warning(f"Groq error — falling back to Gemini: {e}")

    # ── ATTEMPT 2: Gemini (fallback — 1M context, generous free tier) ─────────
    if settings.GEMINI_API_KEY:
        candidate_models = []
        for m in [settings.FALLBACK_LLM, "gemini-2.5-flash", "gemini-2.0-flash"]:
            if m and m not in candidate_models:
                candidate_models.append(m)
        last_err = None
        for model_name in candidate_models:
            try:
                logger.info(f"Calling Gemini [{model_name}]")
                combined = f"{system_prompt}\n\n---\n\n{user_prompt}"
                if require_json:
                    combined += "\n\nRespond ONLY with valid JSON. No markdown, no preamble, no ```json fences."
                model = genai.GenerativeModel(model_name)
                result = model.generate_content(combined)
                content = result.text.strip()
                if content.startswith("```"):
                    lines = content.split("\n")
                    content = "\n".join(lines[1:-1] if lines[-1] == "```" else lines[1:])
                logger.info(f"Gemini [{model_name}] success")
                return content
            except Exception as e:
                last_err = e
                logger.warning(f"Gemini [{model_name}] failed: {e}")
        logger.error(f"All Gemini fallback models failed: {last_err}")
        raise RuntimeError(f"Both LLM providers failed. Last error: {last_err}")

    raise RuntimeError(
        "No LLM providers configured. Add GROQ_API_KEY or GEMINI_API_KEY to your .env file."
    )
