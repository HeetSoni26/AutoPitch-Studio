"""
AutoPitch Studio – FastAPI router.

New endpoints added on top of the scaffold:
  POST /api/transcribe           – upload audio → Whisper STT → text
  POST /api/quick-generate       – one-shot endpoint (no pre-created user/brand needed)
  GET  /api/projects/{id}/status – lightweight status + asset URLs
  GET  /api/files/{project_id}/{filename} – serve local artifacts
"""
from __future__ import annotations

import logging
import tempfile
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, selectinload

from .config import get_settings
from .database import get_db
from .models import BrandKit, Project, ProjectStatus, User
from .schemas import BrandKitCreate, BrandKitOut, ProjectCreate, ProjectOut, ProjectQueued, UserCreate, UserOut
from .services.adapters import ARTIFACT_ROOT, WhisperTranscriber
from .tasks import generate_project_task

log = logging.getLogger("autopitch.api")
settings = get_settings()
router = APIRouter()
_whisper = WhisperTranscriber()


# ── Users ──────────────────────────────────────────────────────────────────────

@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate, db: Session = Depends(get_db)) -> User:
    user = User(**payload.model_dump())
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ── Brand kits ────────────────────────────────────────────────────────────────

@router.post("/brand-kits", response_model=BrandKitOut, status_code=status.HTTP_201_CREATED)
def create_brand_kit(payload: BrandKitCreate, db: Session = Depends(get_db)) -> BrandKit:
    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    brand = BrandKit(**payload.model_dump())
    db.add(brand)
    db.commit()
    db.refresh(brand)
    return brand


@router.get("/brand-kits/{brand_kit_id}", response_model=BrandKitOut)
def get_brand_kit(brand_kit_id: str, db: Session = Depends(get_db)) -> BrandKit:
    brand = db.get(BrandKit, brand_kit_id)
    if not brand:
        raise HTTPException(status_code=404, detail="Brand kit not found")
    return brand


# ── Projects ──────────────────────────────────────────────────────────────────

@router.post("/projects", response_model=ProjectQueued, status_code=status.HTTP_202_ACCEPTED)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> ProjectQueued:
    user = db.get(User, payload.user_id)
    brand = db.get(BrandKit, payload.brand_kit_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not brand:
        raise HTTPException(status_code=404, detail="Brand kit not found")
    if brand.user_id != user.id:
        raise HTTPException(status_code=400, detail="Brand kit does not belong to user")

    project = Project(**payload.model_dump())
    db.add(project)
    db.commit()
    db.refresh(project)
    generate_project_task.delay(project.id)
    return ProjectQueued(project_id=project.id, status=project.status, message="Project queued for generation")


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    project = (
        db.query(Project)
        .options(selectinload(Project.assets))
        .filter(Project.id == project_id)
        .first()
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("/projects/{project_id}/status")
def project_status(project_id: str, db: Session = Depends(get_db)) -> dict:
    """Lightweight status poll for the UI."""
    project = (
        db.query(Project)
        .options(selectinload(Project.assets))
        .filter(Project.id == project_id)
        .first()
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    assets = {a.asset_type.value: a.s3_url for a in project.assets}
    return {
        "project_id":    project.id,
        "status":        project.status.value,
        "error_message": project.error_message,
        "assets":        assets,
    }


# ── Quick-generate (dev / demo shortcut) ──────────────────────────────────────

@router.post("/quick-generate", status_code=status.HTTP_202_ACCEPTED)
def quick_generate(
    prompt: str,
    primary_color: str = "#0F766E",
    secondary_color: str = "#F59E0B",
    company_name: str = "Demo Co.",
    db: Session = Depends(get_db),
) -> dict:
    """
    Create a throw-away user + brand kit + project in one call.
    Great for the demo UI – no pre-setup required.
    """
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        company_name=company_name,
        email=f"demo-{uid[:8]}@autopitch.local",
        subscription_tier="demo",
    )
    db.add(user)

    brand = BrandKit(
        user_id=uid,
        name="Demo brand",
        primary_color=primary_color,
        secondary_color=secondary_color,
    )
    db.add(brand)
    db.flush()

    project = Project(user_id=uid, brand_kit_id=brand.id, input_prompt=prompt)
    db.add(project)
    db.commit()
    db.refresh(project)

    generate_project_task.delay(project.id)
    return {
        "project_id": project.id,
        "status":     project.status.value,
        "message":    "Queued – poll /api/projects/{project_id}/status for updates",
        "poll_url":   f"/api/projects/{project.id}/status",
    }


# ── Whisper transcription endpoint ────────────────────────────────────────────

@router.post("/transcribe")
async def transcribe_audio(audio: UploadFile = File(...)) -> dict:
    """
    Upload a WAV/MP3/WebM audio blob → returns the Whisper transcription.
    The browser MediaRecorder sends WebM; Whisper handles it natively.
    """
    suffix = Path(audio.filename or "recording.webm").suffix or ".webm"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(await audio.read())
        tmp_path = tmp.name

    text = _whisper.transcribe(tmp_path)
    Path(tmp_path).unlink(missing_ok=True)

    if not text:
        return {"text": "", "warning": "Whisper could not transcribe the audio (model may not be installed yet)"}
    return {"text": text}


# ── Local file serving ────────────────────────────────────────────────────────

@router.get("/files/{project_id}/{filename}")
def serve_file(project_id: str, filename: str) -> FileResponse:
    """Serve any generated artifact (PPTX, MP4, JSON, SVG) by project ID."""
    file_path = ARTIFACT_ROOT / project_id / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    # Security: ensure the resolved path is still inside ARTIFACT_ROOT
    if not str(file_path.resolve()).startswith(str(ARTIFACT_ROOT.resolve())):
        raise HTTPException(status_code=403, detail="Access denied")
    return FileResponse(str(file_path))
