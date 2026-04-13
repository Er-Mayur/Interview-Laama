from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from core.config import settings
from db.models import (
    EVALUATIONS_COLLECTION,
    REPORTS_COLLECTION,
    RESUMES_COLLECTION,
    SESSIONS_COLLECTION,
    USERS_COLLECTION,
)


class MongoDatabase:
    client: AsyncIOMotorClient | None = None
    db: AsyncIOMotorDatabase | None = None


mongo = MongoDatabase()


async def connect_to_mongo() -> None:
    mongo.client = AsyncIOMotorClient(settings.mongo_uri, uuidRepresentation="standard")
    mongo.db = mongo.client[settings.mongo_db]
    await ensure_indexes()


async def close_mongo_connection() -> None:
    if mongo.client:
        mongo.client.close()
    mongo.client = None
    mongo.db = None


def get_database() -> AsyncIOMotorDatabase:
    if mongo.db is None:
        raise RuntimeError("MongoDB connection is not initialized")
    return mongo.db


async def ensure_indexes() -> None:
    db = get_database()
    await db[USERS_COLLECTION].create_index("email", unique=True)
    await db[RESUMES_COLLECTION].create_index([("user_id", 1), ("created_at", -1)])
    await db[SESSIONS_COLLECTION].create_index([("user_id", 1), ("created_at", -1)])
    await db[EVALUATIONS_COLLECTION].create_index([("session_id", 1), ("created_at", -1)])
    await db[REPORTS_COLLECTION].create_index([("session_id", 1)], unique=True)
