from contextlib import asynccontextmanager

from fastapi import FastAPI


def create_app() -> FastAPI:
    from app import webhooks, auth, db, license_api

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await db.init_models(auth._engine)
        yield

    app = FastAPI(title="snflwr.ai License Server", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    app.include_router(webhooks.router)
    app.include_router(auth.router)
    app.include_router(license_api.router)

    return app


app = create_app()
