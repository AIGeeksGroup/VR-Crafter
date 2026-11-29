"""Standalone HTTP interface to process-isolated reconstruction workers."""
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .config import PipelineConfig
from .voxel_mapping import GRID_SIZE

app = FastAPI(title="VR-Crafter Next Pipeline")
logger = logging.getLogger(__name__)
Coordinate = Annotated[int, Field(strict=True, ge=0, lt=GRID_SIZE)]


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["image", "text"] = "image"
    parent_glb: Path
    bounds: Annotated[list[Coordinate], Field(min_length=6, max_length=6)]
    src_image: Path | None = None
    edit_image: Path | None = None
    mask_image: Path | None = None
    source_prompt: str | None = None
    target_prompt: str | None = None
    cfg: Annotated[list[FiniteFloat], Field(min_length=4, max_length=4)] = [5.0, 6.0, 0.0, 3.0]
    seed: int = 42
    use_artdeco_override: bool = False

    @model_validator(mode="after")
    def validate_edit(self):
        if any(low > high for low, high in zip(self.bounds[:3], self.bounds[3:])):
            raise ValueError("Minimum bounds must not exceed maximum bounds.")
        if self.mode == "image" and not all((self.src_image, self.edit_image, self.mask_image)):
            raise ValueError("Image mode requires src_image, edit_image and mask_image.")
        if self.mode == "text" and not (self.source_prompt and self.target_prompt):
            raise ValueError("Text mode requires source_prompt and target_prompt.")
        return self


class AmodalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    image: Path
    mask: Path
    seed: int = 42
    steps: Annotated[int, Field(gt=0)] = 25
    ss_steps: Annotated[int, Field(gt=0)] | None = None
    slat_steps: Annotated[int, Field(gt=0)] | None = None
    ss_cfg: FiniteFloat = 7.5
    slat_cfg: FiniteFloat = 3.0
    simplify: Annotated[float, Field(ge=0, lt=1)] = 0.92


@app.get("/health")
@app.get("/status")
def status():
    return PipelineConfig.from_env().status_dict()


def _new_job(config):
    folder = config.work_dir / str(uuid4())
    folder.mkdir(parents=True)
    return folder


def _dispatch(kind, body, config, folder):
    python = getattr(config, kind + "_python")
    root = getattr(config, kind + "_root")
    if not python or not python.is_file() or not root or not root.is_dir():
        raise HTTPException(503, f"Configure {kind.upper()}_PYTHON and {kind.upper()}_ROOT.")
    data = body.model_dump(exclude_none=True)
    for key, value in data.items():
        if isinstance(value, Path):
            if not value.is_file():
                raise HTTPException(422, f"{key} must identify an existing file.")
            data[key] = str(value.resolve())
    request_file = folder / "request.json"
    request_file.write_text(json.dumps(data), encoding="utf-8")
    env = os.environ.copy()
    env.update(AMODAL3R_MODEL=config.amodal3r_model, VOXHAMMER_MODEL=config.voxhammer_text_model,
               VOXHAMMER_IMAGE_MODEL=config.voxhammer_image_model)
    # Preserve the service's interpretation of relative paths across subprocess cwd changes.
    for key, value in vars(config).items():
        if isinstance(value, Path):
            env["VRCRAFTER_PIPELINE_WORK_DIR" if key == "work_dir" else key.upper()] = str(value)
    try:
        with (folder / "worker.log").open("wb") as log:
            subprocess.run([str(python), "-m", "pipeline.worker", kind, str(request_file)],
                           cwd=Path(__file__).resolve().parents[1], env=env, stdout=log,
                           stderr=subprocess.STDOUT, check=True)
        coords = json.loads((folder / "coords.json").read_bytes())
        if not (folder / "model.glb").stat().st_size or not isinstance(coords, list) or not coords:
            raise ValueError("Incomplete worker output")
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        logger.exception("Worker failed for job %s", folder.name)
        raise HTTPException(500, f"Worker failed for job {folder.name}. See worker.log.") from exc
    return {"job_id": folder.name, "model_url": f"/jobs/{folder.name}/model.glb",
            "voxel_count": len(coords), "coords": coords}


@app.post("/voxhammer/edit")
def edit(body: EditRequest):
    config = PipelineConfig.from_env()
    return _dispatch("voxhammer", body, config, _new_job(config))


def _save_upload(upload, path):
    with path.open("wb") as dest:
        shutil.copyfileobj(upload.file, dest)


@app.post("/amodal3r")
async def reconstruct(request: Request):
    config = PipelineConfig.from_env()
    folder = _new_job(config)
    try:
        if request.headers.get("content-type", "").split(";")[0] == "multipart/form-data":
            async with request.form() as form:
                data = dict(form)
                for key in ("image", "mask"):
                    if isinstance(data.get(key), UploadFile):
                        path = folder / (key + ".upload")
                        await run_in_threadpool(_save_upload, data[key], path)
                        data[key] = path
        else:
            data = await request.json()
        body = AmodalRequest.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_context=False, include_input=False)) from exc
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(422, "Invalid request body.") from exc
    return await run_in_threadpool(_dispatch, "amodal3r", body, config, folder)


@app.get("/jobs/{job_id}/model.glb")
def model(job_id: UUID):
    folder = PipelineConfig.from_env().work_dir / str(job_id)
    path = folder / "model.glb"
    if not path.is_file() or not (folder / "coords.json").is_file():
        raise HTTPException(404, "No completed model for this job.")
    return FileResponse(path, media_type="model/gltf-binary")
