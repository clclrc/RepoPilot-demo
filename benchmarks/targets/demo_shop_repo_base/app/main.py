from fastapi import FastAPI

from app.api.routers.checkout import router as checkout_router
from app.api.routers.orders import router as orders_router


app = FastAPI(title="RepoPilot Demo Shop Repo Base")
app.include_router(checkout_router)
app.include_router(orders_router)
