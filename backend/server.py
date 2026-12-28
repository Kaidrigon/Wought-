import logging

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routers import accounts, catalog, details, people, recommendations, roasts

logger = logging.getLogger(__name__)

app = FastAPI(title="Wought+ Live API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://wought.vercel.app",
        "https://localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def read_root():
    return {"message": "Welcome to the Wought+ API"}


app.include_router(accounts.router)
app.include_router(catalog.router)
app.include_router(details.router)
app.include_router(people.router)
app.include_router(recommendations.router)
app.include_router(roasts.router)
# Legacy duplicate MeowTV/Castle router (routers/integrations.py) retired in Phase 14;
# canonical Castle lives under /integrations/anyfilm/providers/castle/*.
# Legacy files remain preserved on disk for reference.

try:
    from routers import anyfilm_integrations

    app.include_router(anyfilm_integrations.router)
except Exception:
    logger.exception("Optional AnyFilm integrations router failed to initialize; continuing without it.")

try:
    from integrations.anivexa import router as anivexa_router

    app.include_router(anivexa_router.router)
except Exception:
    logger.exception("Optional Anivexa integrations router failed to initialize; continuing without it.")


if __name__ == "__main__":
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
