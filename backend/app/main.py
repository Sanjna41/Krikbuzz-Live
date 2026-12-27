import os
import asyncio
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from fastapi import Depends, FastAPI, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.dependencies import get_current_user, require_admin

from app.database import get_db
from app.ball_routes import router as ball_router
from app.realtime import manager, router as realtime_router
from app.realtime_bus import RealtimeBus
from app.outbox_relay import relay
from app.worker_supervisor import WorkerSupervisor
from app.score_routes import router as score_router
from app.prediction_routes import router as prediction_router
from app.community_routes import router as community_router
from app.commentary_routes import router as commentary_router
from app.innings_summary_routes import router as innings_summary_router
from app.sportscore_routes import router as sportscore_router
from app.simulation import DEMO_ID, set_simulation
from app.models import Match, User
from app.predictions import finalize_match

from app.schemas import (
    MatchResponse,
    SignupRequest,
    LoginRequest,
    AuthResponse,
    UserResponse,
    SimulateRequest,
)



from app.security import hash_password, verify_password
from app.auth import create_access_token

@asynccontextmanager
async def lifespan(app):
    bus = RealtimeBus(manager.wake)
    await bus.start()
    task = asyncio.create_task(relay(bus)) if bus.client is not None else None
    supervisor = WorkerSupervisor()
    try:
        supervisor.start()
        yield
    finally:
        await asyncio.to_thread(supervisor.stop)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await bus.stop()


app = FastAPI(title="Krikbuzz Live", version="0.1.0", lifespan=lifespan)
def get_allowed_origins() -> list[str]:
    raw_origins = os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    origins = [
        origin.strip().rstrip("/")
        for origin in raw_origins.split(",")
        if origin.strip()
    ]

    if not origins or "*" in origins:
        raise RuntimeError(
            "CORS_ALLOWED_ORIGINS must contain explicit origins. "
            "Wildcard origins are not allowed."
        )

    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-SportScore-Stale", "X-SportScore-Fetched-At"],
)
app.include_router(ball_router)
app.include_router(realtime_router)
app.include_router(score_router)
app.include_router(prediction_router)
app.include_router(community_router)
app.include_router(commentary_router)
app.include_router(innings_summary_router)
app.include_router(sportscore_router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/matches", response_model=list[MatchResponse])
def list_matches(db: Session = Depends(get_db)):
    return db.scalars(
        select(Match).order_by(Match.is_demo.desc(), Match.id)
    ).all()


@app.post(
    "/api/auth/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(data: SignupRequest, db: Session = Depends(get_db)):
    existing_user = db.scalar(
        select(User).where(User.email == data.email)
    )

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    user = User(
        name=data.name,
        email=data.email,
        password_hash=hash_password(data.password),
        role="fan",
    )

    try:
        db.add(user)
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    token = create_access_token(user.id)

    return AuthResponse(
        token=token,
        user=UserResponse.model_validate(user),
    )


@app.post("/api/auth/login", response_model=AuthResponse)
def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(
        select(User).where(User.email == data.email)
    )

    if user is None or not verify_password(
        data.password, user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(user.id)

    return AuthResponse(
        token=token,
        user=UserResponse.model_validate(user),
    )



@app.post("/api/matches/{match_id}/simulate")
def simulate_match(
    match_id: str,
    data: SimulateRequest,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    match = db.get(Match, match_id)

    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Match not found",
        )

    if not match.is_demo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Simulation is only available for demo matches",
        )

    if match_id != DEMO_ID:
        raise HTTPException(status_code=400, detail="Only the demo match is simulated")
    set_simulation(db, match_id, data.action == "start")
    db.commit()

    return {
        "message": f"Simulation {data.action} request accepted",
        "match_id": match_id,
        "action": data.action,
    }


@app.post("/api/matches/{match_id}/finalize")
def finalize_successful_chase(
    match_id: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Close a standard chase only when persisted deliveries prove the result."""
    try:
        finalize_match(db, match_id, "chase")
        db.commit()
    except ValueError as exc:
        db.rollback()
        if str(exc) == "Match not found":
            raise HTTPException(status_code=404, detail="Match not found") from None
        raise HTTPException(status_code=409,
                            detail="Stored deliveries do not establish a finalizable successful chase") from None
    return {"match_id": match_id, "status": "completed"}
