"""Standalone HTTP interface to process-isolated reconstruction workers."""
import atexit
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .config import PipelineConfig
from .voxel_edit import DELETE_PROMPT, NEGATIVE_PROMPT
from .voxel_mapping import GRID_SIZE

app = FastAPI(title="VR-Crafter Next Pipeline")
logger = logging.getLogger(__name__)
Coordinate = Annotated[int, Field(strict=True, ge=0, lt=GRID_SIZE)]


Cell = tuple[Coordinate, Coordinate, Coordinate]


class SelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    parent_glb: Path
    bounds: Annotated[list[Coordinate], Field(min_length=6, max_length=6)] | None = None
    edit_voxels: list[Cell] | None = None
    add_voxels: list[Cell] | None = None

    @model_validator(mode="after")
    def validate_selection(self):
        if self.bounds and any(low > high for low, high in zip(self.bounds[:3], self.bounds[3:])):
            raise ValueError("Minimum bounds must not exceed maximum bounds.")
        if not (self.bounds or self.edit_voxels or self.add_voxels or getattr(self, "preview_id", None)):
            raise ValueError("Supply an edit region or preview.")
        return self


class PreviewRequest(SelectionRequest):
    prompt: Annotated[str, Field(min_length=1)] | None = None
    edit_operation: Literal["replace", "delete"] = "replace"
    artdeco_detailize: bool = False
    artdeco_checkpoint: str | None = None
    artdeco_threshold: Annotated[FiniteFloat, Field(gt=0)] | None = None

    negative_prompt: str = NEGATIVE_PROMPT
    seeds: Annotated[list[int], Field(min_length=1)] = [42, 123, 777]
    guide_strength: Annotated[FiniteFloat, Field(gt=0, le=1)] | None = None
    guidance_scale: FiniteFloat = 8.5
    steps: Annotated[int, Field(gt=0)] = 35
    camera_azimuth: FiniteFloat | None = None
    camera_elevation: FiniteFloat | None = None
    dilate_mask: Annotated[int, Field(ge=0)] = 1

    @model_validator(mode="after")
    def validate_candidates(self):
        if self.edit_operation == "delete":
            if self.add_voxels:
                raise ValueError("Delete operation does not accept add_voxels.")
            if self.prompt is None:
                self.prompt = DELETE_PROMPT
        elif self.prompt is None:
            raise ValueError("Supply a preview prompt.")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("Candidate seeds must be distinct.")
        strength = self.guide_strength or (0.82 if self.add_voxels else 0.95)
        if int(self.steps * strength) < 1:
            raise ValueError("Increase steps or strength to enable at least one denoising step.")
        return self


class EditRequest(SelectionRequest):
    fast_preview: bool = False
    mode: Literal["image", "text"] = "image"
    preview_id: UUID | None = None
    candidate_index: Annotated[int, Field(ge=0)] = 0
    voxel_guidance_mode: Literal["2d_only", "2d_plus_soft_init"] = "2d_only"
    steps: Annotated[int, Field(strict=True, ge=1, le=50)] = 25
    skip_step: Annotated[int, Field(ge=0)] = 0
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
        skip = self.skip_step if "skip_step" in self.model_fields_set else (
            4 if self.voxel_guidance_mode == "2d_plus_soft_init" else 0)
        if skip >= self.steps:
            raise ValueError("skip_step must be smaller than steps.")
        if self.mode == "image" and not self.preview_id and not all((self.src_image, self.edit_image, self.mask_image)):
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


class _ResidentWorkerPool:
    def __init__(self):
        self.locks = {runtime: threading.Lock() for runtime in ("voxhammer", "amodal3r")}
        self.processes = {}

    def _stop(self, key):
        proc = self.processes.pop(key, None)
        if proc is not None:
            with suppress(OSError):
                proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def close(self):
        with ExitStack() as stack:
            for lock in self.locks.values():
                stack.enter_context(lock)
            for key in list(self.processes):
                self._stop(key)

    def run(self, runtime, python, root, kind, request_file, env):
        key = (runtime, str(python), str(root))
        with self.locks[runtime]:
            for attempt in range(2):
                proc = self.processes.get(key)
                if proc is None or proc.poll() is not None:
                    self._stop(key)
                    proc = subprocess.Popen(
                        [str(python), "-m", "pipeline.worker", "serve", runtime],
                        cwd=Path(__file__).resolve().parents[1], env=env, stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                    )
                    self.processes[key] = proc
                try:
                    job = dict(kind=kind, request_file=str(request_file.resolve()))
                    proc.stdin.write(json.dumps(job) + "\n")
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    if not line:
                        raise BrokenPipeError("Resident worker exited without a response.")
                except OSError:
                    self._stop(key)
                    if attempt:
                        raise
                    continue
                result = json.loads(line)
                if not result["ok"]:
                    raise ValueError(result["error"])
                return


_resident_pool = _ResidentWorkerPool()
atexit.register(_resident_pool.close)


def _prepare_dispatch(kind, body, config):
    runtime = "voxhammer" if kind == "preview2d" else kind
    python = getattr(config, runtime + "_python")
    root = getattr(config, runtime + "_root")
    if not python or not python.is_file():
        raise HTTPException(503, f"Configure {runtime.upper()}_PYTHON.")
    if kind == "preview2d":
        if not config.voxhammer_blender or not config.voxhammer_blender.is_file():
            raise HTTPException(503, "Configure VOXHAMMER_BLENDER.")
    elif not root or not root.is_dir():
        raise HTTPException(503, f"Configure {runtime.upper()}_ROOT.")
    data = body.model_dump(exclude_none=True)
    if data.get("preview_id"):
        preview = config.work_dir / str(data.pop("preview_id"))
        meta = _job_file(config.work_dir, preview, "preview_meta.json")
        summary = json.loads(meta.read_bytes())
        if data["candidate_index"] >= len(summary["candidates"]):
            raise HTTPException(422, "candidate_index outside preview candidates.")
        if summary.get("parent_glb") and Path(summary["parent_glb"]).resolve() != body.parent_glb.resolve():
            raise HTTPException(422, "Preview belongs to a different parent GLB.")
        data["preview_dir"] = str(preview)
    if isinstance(body, EditRequest) and "skip_step" not in body.model_fields_set:
        data.pop("skip_step")
    for key, value in data.items():
        if isinstance(value, Path):
            if not value.is_file():
                raise HTTPException(422, f"{key} must identify an existing file.")
            data[key] = str(value.resolve())
    return data


def _dispatch(kind, body, config, folder):
    data = _prepare_dispatch(kind, body, config)
    runtime = "voxhammer" if kind == "preview2d" else kind
    python = getattr(config, runtime + "_python")
    root = getattr(config, runtime + "_root")
    request_file = folder / "request.json"
    request_file.write_text(json.dumps(data), encoding="utf-8")
    env = os.environ.copy()
    env.update(AMODAL3R_MODEL=config.amodal3r_model, VOXHAMMER_MODEL=config.voxhammer_text_model,
               VOXHAMMER_IMAGE_MODEL=config.voxhammer_image_model, SDXL_INPAINT_MODEL=config.sdxl_inpaint_model)
    # Preserve the service's interpretation of relative paths across subprocess cwd changes.
    for key, value in vars(config).items():
        if isinstance(value, Path):
            env["VRCRAFTER_PIPELINE_WORK_DIR" if key == "work_dir" else key.upper()] = str(value)
    try:
        if config.resident_worker:
            _resident_pool.run(runtime, python, root, kind, request_file, env)
        else:
            with (folder / "worker.log").open("wb") as log:
                subprocess.run([str(python), "-m", "pipeline.worker", kind, str(request_file)],
                               cwd=Path(__file__).resolve().parents[1], env=env, stdout=log,
                               stderr=subprocess.STDOUT, check=True)
        if kind == "preview2d":
            meta = json.loads((folder / "preview_meta.json").read_bytes())
            prefix = f"/jobs/{folder.name}/files/"
            result = {key + "_url": prefix + meta[key] if meta.get(key) else None
                      for key in ("render", "mask", "mask_overlay", "guide", "grid")}
            return dict(preview_id=folder.name, camera=meta["camera"], **result,
                        candidates=[dict(candidate, url=prefix + candidate["filename"])
                                    for candidate in meta["candidates"]])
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


@app.post("/voxhammer/preview")
def preview(body: PreviewRequest):
    config = PipelineConfig.from_env()
    return _dispatch("preview2d", body, config, _new_job(config))


class _AsyncJobManager:
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="voxhammer")
        self.lock = threading.Lock()
        self.active = {}

    def _save(self, folder, state):
        with self.lock:
            pending = folder / "status.tmp"
            pending.write_text(json.dumps(state), encoding="utf-8")
            pending.replace(folder / "status.json")
            if state["finished"] is None:
                self.active[folder] = state
            else:
                self.active.pop(folder, None)

    def submit(self, kind, body):
        try:
            config = PipelineConfig.from_env()
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        try:
            _prepare_dispatch(kind, body, config)
        except HTTPException as exc:
            if exc.status_code == 404 and getattr(body, "preview_id", None):
                raise HTTPException(422, "Unknown or incomplete preview.") from exc
            raise
        if isinstance(body, PreviewRequest) and body.artdeco_detailize:
            if not body.add_voxels:
                raise HTTPException(422, "ART-DECO detailization requires added voxels.")
            checkpoint = body.artdeco_checkpoint or config.artdeco_checkpoint
            if not checkpoint or not Path(checkpoint).is_file():
                raise HTTPException(422 if body.artdeco_checkpoint else 503, "ART-DECO checkpoint unavailable.")
        if isinstance(body, EditRequest) and body.use_artdeco_override:
            if not config.artdeco_checkpoint or not config.artdeco_checkpoint.is_file():
                raise HTTPException(503, "ART-DECO checkpoint unavailable.")
        folder = _new_job(config)
        queued = dict(job_id=folder.name, kind=kind, status="queued", created=time.time(),
                      finished=None, result=None, error=None)
        self._save(folder, queued)

        def run():
            try:
                self._save(folder, dict(queued, status="running"))
                result = _dispatch(kind, body, config, folder)
            except Exception as exc:
                logger.exception("Async job %s failed", folder.name)
                final = dict(queued, status="failed", error=str(exc.detail if isinstance(exc, HTTPException) else exc))
            else:
                final = dict(queued, status="succeeded", result=result)
            self._save(folder, dict(final, finished=time.time()))

        try:
            self.executor.submit(run)
        except RuntimeError as exc:
            self._save(folder, dict(queued, status="failed", finished=time.time(), error="Job queue unavailable."))
            raise HTTPException(503, "Job queue unavailable.") from exc
        return dict(job_id=folder.name, kind=kind, status="queued", status_url=f"/jobs/{folder.name}/status")

    def status(self, folder):
        with self.lock:
            state = self.active.get(folder)
            if state is None:
                state = json.loads(_job_file(folder.parent, folder, "status.json").read_bytes())
        state = state.copy()
        end = state.pop("finished") or time.time()
        state["elapsed_seconds"] = round(max(0, end - state.pop("created")), 3)
        state.update(stage=state["status"], progress=0.0)
        if state["status"] == "succeeded":
            state.update(stage="done", progress=1.0)
        elif state["status"] != "queued":
            try:
                live = json.loads((folder / "progress.json").read_bytes())
            except FileNotFoundError:
                pass
            else:
                state.update(stage=live["stage"], progress=live["progress"])
        return state


_async_jobs = _AsyncJobManager()


@app.post("/jobs/voxhammer/preview", status_code=202)
def submit_preview(body: PreviewRequest):
    return _async_jobs.submit("preview2d", body)


@app.post("/jobs/voxhammer/edit", status_code=202)
def submit_edit(body: EditRequest):
    return _async_jobs.submit("voxhammer", body)


@app.get("/jobs/{job_id}/status")
def job_status(job_id: str):
    try:
        key = UUID(job_id)
    except ValueError as exc:
        raise HTTPException(404, "Unknown job.") from exc
    return _async_jobs.status(PipelineConfig.from_env().work_dir / str(key))


def _job_file(root, folder, filename):
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:png|json)", filename):
        raise HTTPException(404, "Unknown job file.")
    path = folder / filename
    if folder.resolve().parent != root.resolve() or path.resolve().parent != folder.resolve() or not path.is_file():
        raise HTTPException(404, "Unknown job file.")
    return path


@app.get("/jobs/{job_id}/files/{filename}")
def job_file(job_id: UUID, filename: str):
    root = PipelineConfig.from_env().work_dir
    return FileResponse(_job_file(root, root / str(job_id), filename))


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
