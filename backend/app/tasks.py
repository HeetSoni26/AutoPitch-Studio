"""
AutoPitch Studio – Celery tasks.

generate_project_task: full async generation with status milestones.
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session, selectinload

from .database import SessionLocal
from .models import Asset, AssetType, Project, ProjectStatus
from .services.pipeline import GenerationPipeline
from .worker import celery_app

log = logging.getLogger("autopitch.tasks")


@celery_app.task(name="autopitch.generate_project", bind=True, max_retries=0)
def generate_project_task(self, project_id: str) -> dict[str, str]:
    db: Session = SessionLocal()
    try:
        project = (
            db.query(Project)
            .options(selectinload(Project.brand_kit))
            .filter(Project.id == project_id)
            .first()
        )
        if not project:
            return {"status": "missing", "project_id": project_id}

        project.status = ProjectStatus.processing
        db.commit()

        def update_status(status_str: str) -> None:
            """Update DB status during pipeline run."""
            nonlocal db
            mapping = {
                "deck_ready":    ProjectStatus.deck_ready,
                "video_rendering": ProjectStatus.video_rendering,
            }
            new_status = mapping.get(status_str)
            if new_status:
                project.status = new_status
                db.commit()
            log.info("project %s → %s", project_id, status_str)

        pipeline = GenerationPipeline(on_status=update_status)
        result = pipeline.run(project)

        # Persist assets
        for asset_type_str, url in result.assets.items():
            try:
                asset_type = AssetType(asset_type_str)
            except ValueError:
                continue
            db.add(Asset(project_id=project.id, asset_type=asset_type, s3_url=url))

        project.status = ProjectStatus.completed
        project.error_message = None
        db.commit()
        return {"status": "completed", "project_id": project_id, "assets": result.assets}

    except Exception as exc:
        log.exception("Pipeline failed for project %s", project_id)
        db.rollback()
        proj = db.get(Project, project_id)
        if proj:
            proj.status = ProjectStatus.failed
            proj.error_message = str(exc)[:1000]
            db.commit()
        raise
    finally:
        db.close()
