from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status

from api.deps import get_current_user
from core.security import create_access_token, create_refresh_token, decode_token, hash_password, verify_password
from core.timezone import now_ist
from db.database import get_database
from db.models import USERS_COLLECTION, serialize_document
from schemas.auth import AuthResponse, LoginRequest, RefreshTokenRequest, RegisterRequest, TokenPair, UserPublic


router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest) -> AuthResponse:
    db = get_database()
    normalized_email = payload.email.lower()

    existing = await db[USERS_COLLECTION].find_one({"email": normalized_email})
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    now = now_ist()
    user_doc = {
        "name": payload.name.strip(),
        "email": normalized_email,
        "password_hash": hash_password(payload.password),
        "created_at": now,
        "updated_at": now,
    }

    result = await db[USERS_COLLECTION].insert_one(user_doc)
    user_doc["_id"] = result.inserted_id
    serialized = serialize_document(user_doc)

    if serialized is None:
        raise HTTPException(status_code=500, detail="Unable to create user")

    user_id = serialized["_id"]
    tokens = TokenPair(
        access_token=create_access_token(subject=user_id),
        refresh_token=create_refresh_token(subject=user_id),
    )

    return AuthResponse(
        user=UserPublic(
            id=user_id,
            name=serialized["name"],
            email=serialized["email"],
            created_at=serialized["created_at"],
        ),
        token=tokens.access_token,
        tokens=tokens,
    )


@router.post("/login", response_model=AuthResponse)
async def login(payload: LoginRequest) -> AuthResponse:
    db = get_database()
    normalized_email = payload.email.lower()

    user = await db[USERS_COLLECTION].find_one({"email": normalized_email})
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    if not verify_password(payload.password, user.get("password_hash", "")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    serialized = serialize_document(user)
    if serialized is None:
        raise HTTPException(status_code=500, detail="Failed to serialize user")

    user_id = serialized["_id"]
    tokens = TokenPair(
        access_token=create_access_token(subject=user_id),
        refresh_token=create_refresh_token(subject=user_id),
    )

    return AuthResponse(
        user=UserPublic(
            id=user_id,
            name=serialized["name"],
            email=serialized["email"],
            created_at=serialized["created_at"],
        ),
        token=tokens.access_token,
        tokens=tokens,
    )


@router.post("/refresh", response_model=TokenPair)
async def refresh_token(payload: RefreshTokenRequest) -> TokenPair:
    try:
        token_data = decode_token(payload.refresh_token)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    if token_data.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")

    user_id = token_data.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload")

    db = get_database()
    user = await db[USERS_COLLECTION].find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

    return TokenPair(
        access_token=create_access_token(subject=user_id),
        refresh_token=create_refresh_token(subject=user_id),
    )


@router.get("/me", response_model=UserPublic)
async def get_profile(current_user: dict = Depends(get_current_user)) -> UserPublic:
    return UserPublic(
        id=current_user["_id"],
        name=current_user["name"],
        email=current_user["email"],
        created_at=current_user["created_at"],
    )
