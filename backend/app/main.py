"""FastAPI bridge used by the Unity VR client."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
import shutil
import threading
from tempfile import TemporaryDirectory
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .generation_store import GenerationStore
from .generators import FixtureGenerator, GenerationError, find_local_model
from .trellis_pipeline import TrellisGenerator
from .voxel_mapping import GRID_SIZE
from .roof_patch import RoofMesh


BACKEND_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BACKEND_DIR / "models"
DEFAULT_SEED = 42
_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")

MODEL_DIR.mkdir(parents=True, exist_ok=True)

# Serializes all GPU-side work; also guards GenerationStore.allocate_ids.
_gpu_lock = threading.Lock()


def _build_generator():
    kind = os.environ.get("VRCRAFTER_GENERATOR", "fixture")
    if kind == "fixture":
        return FixtureGenerator(MODEL_DIR)
    if kind == "trellis2":
        low_vram = os.environ.get("TRELLIS2_LOW_VRAM", "0")
        if low_vram not in {"0", "1"}:
            raise RuntimeError(f"TRELLIS2_LOW_VRAM must be 0 or 1, got {low_vram!r}")
        generator = TrellisGenerator(
            os.environ.get("TRELLIS2_MODEL", "microsoft/TRELLIS.2-4B"),
            device=os.environ.get("TRELLIS2_DEVICE", "cuda"),
            low_vram=low_vram == "1",
        )
        generator.load()
        return generator
    raise RuntimeError(f"Unsupported VRCRAFTER_GENERATOR value: {kind!r}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    data_dir = Path(os.environ.get("VRCRAFTER_DATA_DIR", BACKEND_DIR / "data" / "generations"))
    data_dir.mkdir(parents=True, exist_ok=True)
    app.state.store = GenerationStore(data_dir)
    app.state.generator = _build_generator()
    yield


app = FastAPI(title="VR-Crafter Backend", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError):
    if request.url.path.endswith("/model.glb"):
        return JSONResponse({"detail": "No GLB for this revision."}, status_code=404)
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", ()))
    return JSONResponse(_error(f"Invalid request: {where} {first.get('msg', '')}".strip()))


class EditedVoxel(BaseModel):
    id: int
    x: int
    y: int
    z: int
    type: str
    color: str


class RevisionRequest(BaseModel):
    base_revision: int
    max_voxels: int
    voxels: list[EditedVoxel]


class PatchRequest(RevisionRequest):
    operation: Literal["delete", "regenerate", "keep"]
    center_x: int
    center_z: int
    selected_ids: list[int]
    bounds: list[int] | None = None  # Inclusive xmin,ymin,zmin,xmax,ymax,zmax
    direction: int = 2  # signed axis of the view, 1=x, 2=y, 3=z
    style: Literal["sample","inset","outset","frame","grille","described","image_relief"] = "sample"
    contour: list[int] | None = Field(default=None,max_length=2048)
    depth: int = 4
    offset: int = 0
    description: str = Field(default="",max_length=500)
    preview_png: str = Field(default="",max_length=3200000)


class Brief(BaseModel):
    text: str = Field(min_length=1,max_length=500)


@app.post("/design/preview")
def preview_design(brief: Brief):
    import base64
    from .design import parse_description, preview
    try:
        spec=parse_description(brief.text)
        summary=f'{spec["shape"]} {spec["material"]} {spec["kind"]}'
        if spec["kind"]=="window": summary+=f' / {spec["tint"]} glazed panes'
        return dict(status="done",summary=summary,spec=spec,preview_png=base64.b64encode(preview(spec)).decode())
    except Exception as exc:
        return _failure(exc)


def _error(message: str) -> dict:
    return {"status": "error", "error": message}


def _failure(exc: Exception) -> dict:
    if isinstance(exc, GenerationError):
        return _error(str(exc))
    return _error(f"Generation failed: {exc}")


def _success(request: Request, mode: str, gid: str, rev: int, voxels: list[dict]) -> dict:
    store: GenerationStore = request.app.state.store
    generator = request.app.state.generator
    base = str(request.base_url).rstrip("/")
    result: dict = {
        "status": "done",
        "response_mode": mode,
        "source": generator.source,
        "seed": store.meta(gid)["seed"],
        "generation_id": gid,
        "revision": rev,
        "grid_size": GRID_SIZE,
        "voxel_count": len(voxels),
    }
    if mode in {"voxels", "both"}:
        result["voxels"] = voxels
    if mode in {"model", "both"}:
        if store.model_path(gid, rev) is None:
            result["model_error"] = "No GLB was produced."
        else:
            result["model_url"] = f"{base}/generations/{gid}/revisions/{rev}/model.glb"
    if generator.model_space is not None:
        result["model_space"] = generator.model_space
    result["revisions_url"] = f"{base}/generations/{gid}/revisions"
    result["generation_url"] = f"{base}/generations/{gid}"
    if generator.model_space == "trellis_unit_cube":
        result["patch_url"] = f"{base}/generations/{gid}/patches"
        result["volume_patches"] = True
        result["contour_design"] = True
        result["design_url"] = f"{base}/design/preview"
        patch = store.load_revision(gid, rev).get("patch")
        if patch:
            result.update(patch_pending=True, patch_x=patch["center_x"], patch_z=patch["center_z"],
                          patch_count=len(patch["removed"]))
            if patch.get("bounds"):
                result.update(patch_bounds=patch["bounds"],patch_direction=patch["direction"])
            if patch.get("contour"):
                result.update(patch_contour=patch["contour"],patch_depth=patch["depth"],patch_offset=patch["offset"])
    return result


def _latest_revision(store, generator, gid: str) -> int:
    """Latest committed revision of a generation that this server's generator created."""
    try:
        latest = store.latest_revision(gid)
        source = store.meta(gid)["source"]
    except KeyError:
        raise GenerationError(f"Unknown generation {gid}.") from None
    if latest is None:
        raise GenerationError(f"Unknown generation {gid}.")
    if source != generator.source:
        raise GenerationError(f"Generation {gid} was created by {source}; this server runs {generator.source}.")
    return latest


@app.get("/status")
def status(request: Request) -> dict:
    return {
        "status": "ok",
        "message": "VR-Crafter backend is running.",
        "model_available": find_local_model(MODEL_DIR) is not None,
        "generator": request.app.state.generator.source,
    }


@app.get("/health")
def health(request: Request) -> dict:
    return status(request)


@app.get("/model")
def get_model() -> FileResponse:
    model_path = find_local_model(MODEL_DIR)
    if model_path is None:
        raise HTTPException(status_code=404, detail="No GLB file found in backend/models.")
    return FileResponse(
        path=model_path,
        media_type="model/gltf-binary",
        filename=model_path.name,
    )


def _generate_worker(store, generator, gid: str, seed: int, max_voxels: int) -> list[dict]:
    with _gpu_lock:
        image_path = store.image_path(gid)
        voxels = generator.structure(image_path, seed)
        if not voxels:
            raise GenerationError("Generator produced no occupied voxels.")
        if len(voxels) > max_voxels:
            raise GenerationError(
                f"Generator produced {len(voxels)} voxels, above max_voxels={max_voxels}. "
                "Raise Max Voxels on the Unity Server component."
            )
        ids = store.allocate_ids(gid, len(voxels))
        voxels = [{**v, "id": i} for i, v in zip(ids, voxels)]
        coords = [(v["x"], v["y"], v["z"]) for v in voxels]
        generator.mesh(image_path, seed, coords, store.revision_dir(gid, 0) / "model.glb")
        store.save_revision(gid, 0, voxels, None)
        return voxels


@app.post("/generate")
async def generate(
    request: Request,
    file: UploadFile = File(...),
    response_mode: str = Form("model"),
    max_voxels: int = Form(12_000),
    seed: int | None = Form(None),
) -> dict:
    mode = response_mode.lower().strip()
    if mode not in {"model", "voxels", "both"}:
        return _error("response_mode must be model, voxels, or both")
    seed = DEFAULT_SEED if seed is None else seed

    store: GenerationStore = request.app.state.store
    generator = request.app.state.generator
    gid = None
    try:
        data = await file.read()
        suffix = Path(file.filename or "upload.png").suffix.lower() or ".png"
        gid = store.create(data, suffix, seed, generator.source)
        voxels = await run_in_threadpool(_generate_worker, store, generator, gid, seed, max_voxels)
        return _success(request, mode, gid, 0, voxels)
    except Exception as exc:
        if gid is not None:
            shutil.rmtree(store.root / gid, ignore_errors=True)
        return _failure(exc)


def _merge_edits(store, gid: str, latest: int, body: RevisionRequest) -> list[dict]:
    """Validate the submitted voxels and return the merged list (without new ids)."""
    known = {v["id"] for v in store.load_voxels(gid, latest)}
    seen: set[int] = set()
    for v in body.voxels:
        if v.id < -1 or (v.id >= 0 and v.id not in known):
            raise GenerationError(f"Unknown voxel id {v.id}.")
        if v.id >= 0:
            if v.id in seen:
                raise GenerationError(f"Duplicate voxel id {v.id}.")
            seen.add(v.id)
        if not all(0 <= c < GRID_SIZE for c in (v.x, v.y, v.z)):
            raise GenerationError(f"Voxel {v.id} is outside the {GRID_SIZE}^3 grid.")
        if not _COLOR_RE.fullmatch(v.color):
            raise GenerationError(f"Voxel {v.id} has invalid color {v.color}.")

    existing = sorted((v for v in body.voxels if v.id >= 0), key=lambda v: v.id)
    new = [v for v in body.voxels if v.id < 0]
    cells: set[tuple[int, int, int]] = set()
    merged: list[dict] = []
    for v in existing + new:
        cell = (v.x, v.y, v.z)
        if cell in cells:
            continue
        cells.add(cell)
        merged.append({"id": v.id, "x": v.x, "y": v.y, "z": v.z, "type": v.type, "color": v.color})
    if not merged:
        raise GenerationError("Edited model has no voxels.")
    if len(merged) > body.max_voxels:
        raise GenerationError(
            f"Edited model has {len(merged)} voxels, above max_voxels={body.max_voxels}."
        )
    return merged


def _revision_worker(store, generator, gid: str, body: RevisionRequest) -> tuple[int, list[dict]]:
    with _gpu_lock:
        latest = _latest_revision(store, generator, gid)
        if body.base_revision != latest:
            raise GenerationError(f"Revision {body.base_revision} is stale; latest is {latest}.")
        if store.load_revision(gid,latest).get("patch"):
            raise GenerationError("Choose Keep hole or Regenerate here before submitting other edits.")
        voxels = _merge_edits(store, gid, latest, body)
        new_slots = [v for v in voxels if v["id"] < 0]
        for slot, new_id in zip(new_slots, store.allocate_ids(gid, len(new_slots))):
            slot["id"] = new_id
        rev = latest + 1
        coords = [(v["x"], v["y"], v["z"]) for v in voxels]
        meta = store.meta(gid)
        generator.mesh(
            store.image_path(gid), meta["seed"], coords, store.revision_dir(gid, rev) / "model.glb"
        )
        store.save_revision(gid, rev, voxels, latest)
        return rev, voxels


@app.post("/generations/{generation_id}/revisions")
async def create_revision(generation_id: str, body: RevisionRequest, request: Request) -> dict:
    store: GenerationStore = request.app.state.store
    generator = request.app.state.generator
    try:
        rev, voxels = await run_in_threadpool(_revision_worker, store, generator, generation_id, body)
        return _success(request, "both", generation_id, rev, voxels)
    except Exception as exc:
        return _failure(exc)


def _roof_selection(voxels, x, z):
    tops = {}
    for v in voxels:
        col = v["x"], v["z"]
        if abs(col[0]-x) <= 2 and abs(col[1]-z) <= 2:
            tops[col] = max(tops.get(col, -1), v["y"])
    if (x,z) not in tops:
        raise GenerationError("Pick an occupied roof column.")
    return [v for v in voxels if (v["x"],v["z"]) in tops and
            v["y"] >= tops[(v["x"],v["z"])]-2]


def _patch_worker(store, generator, gid, body):
    with _gpu_lock:
        latest = _latest_revision(store, generator, gid)
        if latest != body.base_revision:
            raise GenerationError(f"Revision {body.base_revision} is stale; latest is {latest}.")
        if generator.model_space != "trellis_unit_cube":
            raise GenerationError("Roof patches require an aligned TRELLIS model.")
        state = store.load_revision(gid, latest)
        voxels = state["voxels"]
        supplied = {v.id: v.model_dump() for v in body.voxels}
        if len(supplied) != len(body.voxels) or supplied != {v["id"]:v for v in voxels}:
            raise GenerationError("Submit your other voxel edits first.")
        rev = latest+1
        out = store.revision_dir(gid, rev) / "model.glb"
        patch = state.get("patch")
        if body.operation == "delete":
            bounds = body.bounds
            columns=None
            if body.contour:
                from .contour import selection
                removed,columns,actual=selection(voxels,body.contour,body.direction,body.depth,body.offset)
                if bounds!=actual: raise GenerationError("Contour depth preview no longer matches this revision.")
            elif bounds:
                if (len(bounds)!=6 or abs(body.direction) not in (1,2,3) or
                    any(not 0<=lo<=hi<GRID_SIZE for lo,hi in zip(bounds[:3],bounds[3:]))):
                    raise GenerationError("Invalid 3-D selection bounds or direction.")
                removed = [v for v in voxels if all(bounds[i]<=v[k]<=bounds[i+3] for i,k in enumerate("xyz"))]
                if not removed: raise GenerationError("The box contains no voxels.")
            else:
                removed = _roof_selection(voxels, body.center_x, body.center_z)
            ids = {v["id"] for v in removed}
            if ids != set(body.selected_ids) or len(ids) != len(body.selected_ids):
                raise GenerationError("Roof preview differs from this revision. Select the patch again.")
            if len(ids) == len(voxels):
                raise GenerationError("Cannot remove the entire model.")
            if patch:
                raise GenerationError("Choose Keep hole or Regenerate here before deleting another patch.")
            patch = dict(center_x=body.center_x,center_z=body.center_z,removed=removed,source_revision=latest)
            if bounds: patch.update(bounds=bounds,direction=body.direction)
            if columns: patch.update(contour=body.contour,columns=columns,depth=body.depth,offset=body.offset)
            RoofMesh(store.model_path(gid,latest)).cut(removed,out,bounds,columns,body.direction)
            voxels = [v for v in voxels if v["id"] not in ids]
        elif body.operation == "keep":
            if not patch:
                raise GenerationError("This revision has no saved hole.")
            shutil.copyfile(store.model_path(gid,latest),out)
            patch = None
        else:
            if not patch:
                raise GenerationError("This revision has no saved hole.")
            removed = patch["removed"]
            from .design import parse_description,read_preview
            design=parse_description(body.description) if body.style=="described" else None
            image=read_preview(body.preview_png) if body.style=="image_relief" else None
            if (design or image is not None) and not patch.get("bounds"):
                raise GenerationError("Use a volume or contour for described edits.")
            if not patch.get("bounds") and len(voxels)+len(removed) > body.max_voxels:
                raise GenerationError("Raise Max Voxels before regenerating this patch.")
            # Restore the local sparse scaffold with fresh IDs. TRELLIS proposes
            # detail using the reference image and the full structure as context.
            coords = [(v["x"],v["y"],v["z"]) for v in voxels+removed]
            candidate_seed = (int(store.meta(gid)["seed"])+rev) % 2147483647
            with TemporaryDirectory(dir=out.parent) as scratch:
                candidate = None
                if not patch.get("bounds") or body.style=="sample":
                    candidate = Path(scratch)/"candidate.glb"
                    generator.mesh(store.image_path(gid),candidate_seed,coords,candidate)
                mesh = RoofMesh(store.model_path(gid,patch["source_revision"]))
                if patch.get("bounds"):
                    from .volume_patch import rebuild_volume
                    cells = rebuild_volume(mesh,patch["bounds"],patch["direction"],body.style,out,
                                           RoofMesh(candidate) if candidate else None,columns=patch.get("columns"),
                                           design=design,image=image)
                    removed = [dict(x=x,y=y,z=z,type="occupied",color="#C8C8C8") for x,y,z in cells]
                    if len(voxels)+len(removed)>body.max_voxels:
                        raise GenerationError("Regenerated surface exceeds Max Voxels.")
                else:
                    mesh.refill(removed,candidate,out)
            fresh = store.allocate_ids(gid,len(removed))
            voxels = voxels + [dict(v,id=i) for v,i in zip(removed,fresh)]
            patch = None
        store.save_revision(gid,rev,voxels,latest,patch)
        return rev,voxels


@app.post("/generations/{generation_id}/patches")
async def edit_patch(generation_id: str, body: PatchRequest, request: Request):
    try:
        rev,voxels = await run_in_threadpool(_patch_worker,request.app.state.store,
                                            request.app.state.generator,generation_id,body)
        return _success(request,"both",generation_id,rev,voxels)
    except Exception as exc:
        return _failure(exc)


@app.get("/generations/{generation_id}")
def get_generation(generation_id: str, request: Request) -> dict:
    # save_revision publishes revision.json last; reads only see committed versions.
    store: GenerationStore = request.app.state.store
    try:
        rev = _latest_revision(store, request.app.state.generator, generation_id)
        return _success(request, "both", generation_id, rev, store.load_voxels(generation_id, rev))
    except Exception as exc:
        return _failure(exc)


@app.get("/generations/{generation_id}/revisions/{revision}/model.glb")
def get_revision_model(generation_id: str, revision: int, request: Request) -> FileResponse:
    try:
        path = request.app.state.store.model_path(generation_id, revision)
    except KeyError:
        path = None
    if path is None:
        raise HTTPException(status_code=404, detail="No GLB for this revision.")
    return FileResponse(path=path, media_type="model/gltf-binary", filename="model.glb")


@app.get("/generations/{generation_id}/revisions/{revision}/views/{direction}.png")
def surface_view(generation_id:str,revision:int,direction:int,request:Request):
    from fastapi.responses import Response
    from .design import image_bytes
    from .orthographic import projection
    from PIL import Image
    if abs(direction) not in (1,2,3): raise HTTPException(400,"Invalid view direction.")
    try: path=request.app.state.store.model_path(generation_id,revision)
    except KeyError: path=None
    if path is None: raise HTTPException(404,"No mesh for this revision.")
    _,_,rgb=projection(RoofMesh(path),direction)
    return Response(image_bytes(Image.fromarray(rgb[::-1])),media_type="image/png",
                    headers={"Cache-Control":"private,max-age=86400,immutable"})
