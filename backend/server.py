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
# Legacy duplicate MeowTV/Castle router (routers/integrations.py) retired in Phase 14.
# Cloud streaming and proxy routers (routers/anyfilm_integrations.py and
# integrations/anivexa/router.py) were unmounted in Step P2: Render and Vercel
# must not resolve stream URLs, proxy provider requests, or relay media.
# Source modules remain preserved on disk for reference and future device-local porting.


if __name__ == "__main__":
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
