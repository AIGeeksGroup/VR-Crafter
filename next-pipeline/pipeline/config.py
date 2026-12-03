"""Portable settings shared by the service and its isolated model processes."""
from dataclasses import dataclass
import math
import os
from pathlib import Path

SDXL_MODEL = "diffusers/stable-diffusion-xl-1.0-inpainting-0.1"


def _path(name):
    value = os.environ.get(name)
    return Path(value).expanduser().resolve() if value else None


def _model(name, default):
    value = os.environ.get(name) or default
    local = Path(value).expanduser()
    return str(local.resolve()) if local.is_dir() else value


@dataclass(frozen=True)
class PipelineConfig:
    amodal3r_root: Path | None
    amodal3r_python: Path | None
    amodal3r_model: str
    voxhammer_root: Path | None
    voxhammer_python: Path | None
    voxhammer_image_model: str
    voxhammer_text_model: str
    voxhammer_render_cache: Path | None
    voxhammer_blender: Path | None
    artdeco_checkpoint: Path | None
    artdeco_threshold: float
    artdeco_device: str
    dinov2_root: Path | None
    hf_home: Path | None
    torch_home: Path | None
    u2net_home: Path | None
    work_dir: Path
    sdxl_inpaint_model: str = SDXL_MODEL
    resident_worker: bool = False

    @classmethod
    def from_env(cls):
        threshold = float(os.getenv("ARTDECO_DENSITY_THRESHOLD", "1.0"))
        if not math.isfinite(threshold) or threshold <= 0:
            raise ValueError("ARTDECO_DENSITY_THRESHOLD must be finite and positive.")
        return cls(
            resident_worker=os.getenv("VRCRAFTER_RESIDENT_WORKER", "0") == "1",
            sdxl_inpaint_model=_model("SDXL_INPAINT_MODEL", SDXL_MODEL),
            amodal3r_root=_path("AMODAL3R_ROOT"),
            amodal3r_python=_path("AMODAL3R_PYTHON"),
            amodal3r_model=_model("AMODAL3R_MODEL", "Sm0kyWu/Amodal3R"),
            voxhammer_root=_path("VOXHAMMER_ROOT"),
            voxhammer_python=_path("VOXHAMMER_PYTHON"),
            voxhammer_image_model=_model("VOXHAMMER_IMAGE_MODEL", "microsoft/TRELLIS-image-large"),
            voxhammer_text_model=_model("VOXHAMMER_MODEL", "microsoft/TRELLIS-text-large"),
            voxhammer_render_cache=_path("VOXHAMMER_RENDER_CACHE"),
            voxhammer_blender=_path("VOXHAMMER_BLENDER"),
            artdeco_checkpoint=_path("ARTDECO_CHECKPOINT"),
            artdeco_threshold=threshold,
            artdeco_device=os.getenv("ARTDECO_DEVICE", "cpu"),
            dinov2_root=_path("DINOV2_ROOT"),
            hf_home=_path("HF_HOME"),
            torch_home=_path("TORCH_HOME"),
            u2net_home=_path("U2NET_HOME"),
            work_dir=_path("VRCRAFTER_PIPELINE_WORK_DIR") or Path("work").resolve(),
        )

    def status_dict(self):
        return {
            "resident_worker": self.resident_worker,
            "blender_configured": bool(self.voxhammer_blender),
            "preview2d_configured": bool(self.voxhammer_python and self.voxhammer_blender and self.sdxl_inpaint_model),
            "amodal3r": bool(self.amodal3r_root and self.amodal3r_python),
            "voxhammer": bool(self.voxhammer_root and self.voxhammer_python),
            "artdeco": bool(self.artdeco_checkpoint),
            "local_dinov2": bool(self.dinov2_root),
            "render_cache": bool(self.voxhammer_render_cache),
        }
