"""Private analysis API for Volta. Run with uvicorn volta_api:app."""
import os
from secrets import compare_digest

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from models.schemas import AnalysisRequest, AnalysisResponse
from services.analysis import analyse_application

app = FastAPI(title="Volta Planning API", docs_url=None, redoc_url=None, openapi_url=None)
bearer = HTTPBearer(auto_error=False)


def require_volta(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
    token = os.getenv("PILOT_AI_API_TOKEN", "")
    if len(token) < 32:
        raise HTTPException(status_code=503, detail="Analysis service is not configured.")
    if not credentials or not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(status_code=401, detail="Authentication required.", headers={"WWW-Authenticate": "Bearer"})


@app.get("/api/health")
def health() -> dict[str, str]:
    if len(os.getenv("PILOT_AI_API_TOKEN", "")) < 32:
        raise HTTPException(status_code=503, detail="Analysis service is not configured.")
    return {"status": "ok"}


@app.post("/api/applications/analyse", response_model=AnalysisResponse, dependencies=[Depends(require_volta)])
def analyse(request: AnalysisRequest) -> AnalysisResponse:
    if not 50 <= len(request.proposed_development.strip()) <= 3000:
        raise HTTPException(status_code=422, detail="The proposal must be 50 to 3,000 characters.")
    try:
        return analyse_application(request, persist=False)
    except Exception:
        raise HTTPException(status_code=502, detail="Planning analysis failed.") from None
