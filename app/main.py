from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api.auth import router as auth_router
from app.api.cart import router as cart_router
from app.api.categories import router as categories_router
from app.api.orders import router as orders_router
from app.api.products import router as products_router
from app.core.config import settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        await redis_client.ping()
        app.state.redis = redis_client
        yield
    finally:
        await redis_client.aclose()


app = FastAPI(title="Ecommerce API", version="0.1.0", lifespan=lifespan)

# allow_credentials=True is required for the browser to send/receive cookies
# cross-origin. Replace allow_origins with your real frontend URL(s).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(cart_router)
app.include_router(categories_router)
app.include_router(products_router)
app.include_router(orders_router)


@app.get("/health", tags=["health"])
async def health_check() -> dict:
    return {"status": "ok"}
