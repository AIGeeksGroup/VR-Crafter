"""CPU contracts for voxel geometry, runtime adapters and HTTP dispatch."""
from dataclasses import fields
import io
import json
import os
from pathlib import Path
import sys
import threading
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest
import torch
import trimesh

from pipeline import server, voxel_edit, worker
from pipeline.artdeco import ArtDecoRefiner
from pipeline.config import PipelineConfig
from pipeline.voxel_mapping import bounds_to_region, build_voxel_payload, trellis_to_unity, unity_to_trellis


@pytest.fixture
def config(tmp_path, monkeypatch):
    for field in fields(PipelineConfig):
        monkeypatch.delenv(field.name.upper(), raising=False)
    for key in ("ARTDECO_DENSITY_THRESHOLD", "VOXHAMMER_MODEL", "VRCRAFTER_PIPELINE_WORK_DIR",
                "VRCRAFTER_RESIDENT_WORKER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    return PipelineConfig.from_env()


def test_config(config, monkeypatch, tmp_path):
    assert config.work_dir == tmp_path / "work"
    assert not any(config.status_dict().values())
    assert (config.artdeco_threshold, config.artdeco_device) == (1.0, "cpu")
    assert config.amodal3r_model == "Sm0kyWu/Amodal3R"
    assert config.voxhammer_text_model == "microsoft/TRELLIS-text-large"
    assert config.voxhammer_image_model == "microsoft/TRELLIS-image-large"
    for field in fields(config):
        if getattr(config, field.name) is None:
            monkeypatch.setenv(field.name.upper(), "private-runtime")
    monkeypatch.setenv("VOXHAMMER_MODEL", "custom")
    monkeypatch.setenv("VRCRAFTER_RESIDENT_WORKER", "1")
    monkeypatch.setenv("ARTDECO_DENSITY_THRESHOLD", "2.5")
    changed = PipelineConfig.from_env()
    assert changed.voxhammer_root == tmp_path / "private-runtime"
    assert changed.voxhammer_text_model == "custom"
    assert changed.artdeco_threshold == 2.5
    assert all(changed.status_dict().values())
    assert "private-runtime" not in json.dumps(changed.status_dict())
    monkeypatch.setenv("ARTDECO_DENSITY_THRESHOLD", "nan")
    with pytest.raises(ValueError):
        PipelineConfig.from_env()


def test_mapping():
    cells = bounds_to_region([61, 0, 2, 63, 1, 3])
    assert len(set(cells)) == 12
    assert cells[0] == (61, 0, 2) and cells[-1] == (63, 1, 3)
    assert unity_to_trellis(cells)[0] == (2, 61, 0)
    assert trellis_to_unity(unity_to_trellis(cells)) == cells
    assert build_voxel_payload(cells)[0] == dict(x=61, y=0, z=2, type="occupied", color="#C8C8C8")


@pytest.mark.parametrize("bounds", [[0]*5, [0, 2, 3, 2, 1, 4], [0, 0, 0, 64, 1, 1], [-1]*6])
def test_invalid_bounds(bounds):
    with pytest.raises(ValueError):
        bounds_to_region(bounds)


def test_triplet_matching():
    source = torch.tensor([[1, 3, 5], [1, 2, 5], [2, 3, 5], [0, 0, 0]])
    target = torch.tensor([[1, 2, 5], [2, 3, 5]])
    proxy = worker.TripletTorch()
    assert proxy.isin(source, target).all(1).tolist() == [False, True, True, False]
    assert not proxy.isin(source, target[:0]).any()


def test_region_ss_mask():
    region = {(59, 9, 23), (60, 9, 23)}
    cross = torch.tensor([0, 1])
    voxel, latent, self_kv, returned_cross = worker._region_ss_mask(region, "cpu", cross)
    assert returned_cross is cross
    assert voxel.shape == (1, 1, 64, 64, 64)
    expected_voxel = torch.zeros_like(voxel)
    expected_voxel[0, 0, 59:61, 9, 23] = 1
    assert torch.equal(voxel, expected_voxel)
    assert latent.shape == (1, 8, 16, 16, 16)
    expected_blocks = torch.zeros(16, 16, 16)
    expected_blocks[14:16, 2, 5] = 1
    assert torch.equal(latent, expected_blocks.expand_as(latent))
    assert self_kv.shape == (1, 16, 4096, 64)
    assert torch.equal(self_kv, expected_blocks.reshape(1, 1, 4096, 1).expand_as(self_kv))


def test_island_boundaries():
    result = torch.zeros((1, 1, 20, 20, 20))
    grid = result[0, 0]
    grid[:10, :10, :3] = 1  # 300 cells. Exactly three cells must survive the cutoff.
    grid[15, 1, 1] = grid[15, 2, 4] = 1
    grid[15, 6:8, 6] = grid[15, 10:13, 10] = 1
    region = {(15, 1, 1), (15, 6, 6), (15, 10, 10), (15, 11, 10), (15, 12, 10)}
    before = grid.clone()
    worker._remove_floating_islands(result, region)
    assert torch.nonzero(before != grid).tolist() == [[15, 1, 1]]


@pytest.fixture
def images(tmp_path):
    result = {}
    for key in worker._IMAGE_FILES:
        path = tmp_path / (key + ".png")
        Image.new("RGB", (4, 3), "orange").save(path)
        result[key] = str(path)
    return result


def test_stage_images(images, tmp_path):
    staged = tmp_path / "images"
    worker._stage_images(images, staged)
    assert {file.name for file in staged.iterdir()} == set(worker._IMAGE_FILES.values())
    Image.new("L", (2, 2)).save(images["mask_image"])
    with pytest.raises(ValueError, match="dimensions"):
        worker._stage_images(images, staged)
    del images["mask_image"]
    with pytest.raises(ValueError, match="mask_image"):
        worker._stage_images(images, staged)


def render(parent, directory, **kwargs):
    assert kwargs == dict(scale=1.0, offset=(0., 0., 0.))
    for name in ("transforms.json", "mesh.ply"):
        (Path(directory) / name).write_bytes(Path(parent).read_bytes())


def features(directory):
    for name in ("voxels.ply", "features.npz"):
        (Path(directory) / name).write_bytes((Path(directory) / "mesh.ply").read_bytes())


def test_render_cache(tmp_path):
    parent = tmp_path / "parent.glb"
    parent.write_bytes(b"parent")
    official = SimpleNamespace(run_3d_rendering=Mock(side_effect=render), run_feature_extraction=features)
    cache = tmp_path / "cache"
    def prepare(job):
        worker._prepare_render(official, parent, tmp_path / job, cache)
        return (tmp_path / job / "voxels.ply").read_bytes()
    assert prepare("first") == b"parent"
    (tmp_path / "first" / "voxels.ply").write_bytes(b"job-local")
    assert prepare("second") == b"parent"
    assert official.run_3d_rendering.call_count == 1
    next(cache.glob("*/features.npz")).write_bytes(b"")
    assert prepare("retry") == b"parent"
    parent.write_bytes(b"new parent")
    assert prepare("new") == b"new parent"
    assert official.run_3d_rendering.call_count == 3


def module(monkeypatch, name, **attrs):
    mod = ModuleType(name)
    vars(mod).update(attrs)
    monkeypatch.setitem(sys.modules, name, mod)
    return mod


@pytest.mark.parametrize("mode", ["image", "text", "override", "arbitrary", "soft_preview"])
def test_worker_dispatch(config, tmp_path, images, monkeypatch, mode):
    monkeypatch.setenv("VOXHAMMER_ROOT", str(tmp_path))
    parent = tmp_path / "parent.glb"
    parent.write_bytes(b"source")
    grid = torch.zeros((1, 1, 64, 64, 64))
    grid[0, 0, 0:6, 0:6, 0:6] = 1
    cross = torch.tensor([1])
    orig_mask = Mock(return_value=(torch.ones_like(grid), None, None, cross))
    ed = SimpleNamespace(torch=torch, InversionFlowEulerGuidanceIntervalSampler=type("Sampler", (), {"sample": Mock()}),
                         ply_to_ss_mask=orig_mask,
                         ply_to_coords=lambda _: torch.tensor([[2, 2, 2], [0, 0, 0]]),
                         sample_sparse_structure_denoise=lambda: grid.clone())
    normal_export = Mock(side_effect=AssertionError("Unexpected texture bake"))
    ed.postprocessing_utils = SimpleNamespace(to_glb=normal_export,
                                              postprocess_mesh=lambda vertices, faces, **kw: (vertices, faces))
    module(monkeypatch, "voxhammer", edit_pipeline=ed)
    module(monkeypatch, "utils3d", io=SimpleNamespace(write_ply=Mock()))
    pipe = Mock()
    encoder = torch.nn.Identity()
    pipe.models = {"sparse_structure_encoder": encoder}
    if mode == "soft_preview":
        def denoise(voxel_src):
            guided = encoder(voxel_src)
            assert guided[0, 0, 2, 2, 2] == 0
            assert guided[0, 0, 7, 6, 5] == 1
            assert guided[0, 0, 0, 0, 0] == 1
            assert voxel_src[0, 0, 2, 2, 2] == 1 and voxel_src[0, 0, 7, 6, 5] == 0
            return voxel_src.clone()
        ed.sample_sparse_structure_denoise = denoise
    factories = [Mock(), Mock()]
    for factory in factories:
        factory.from_pretrained.return_value = pipe
    module(monkeypatch, "trellis.pipelines", TrellisImageTo3DPipeline=factories[0],
           TrellisTextTo3DPipeline=factories[1])

    def edit(pipeline, render_dir, raw, conditioning, **options):
        assert pipeline is pipe and isinstance(ed.torch, worker.TripletTorch)
        preserved = torch.tensor([[0, 0, 0]])
        pre_mask = torch.tensor([1])
        voxel, _, _, returned_cross = ed.ply_to_ss_mask(preserved, pre_mask)
        orig_mask.assert_called_once_with(preserved, pre_mask)
        assert returned_cross is cross
        assert voxel[0, 0, 2, 2, 2] == 1
        assert voxel[0, 0, 0, 0, 0] == voxel[0, 0, 61, 2, 2] == 0
        assert options["is_text"] == (mode == "text")
        assert options["cfg"] == [5., 6., 0., 3.]
        if mode != "text":
            assert (Path(conditioning) / "2d_edit.png").exists()
        else:
            assert options["target_prompt"] == "new"
        if mode == "soft_preview":
            assert options["skip_step"] == 4 and options["re_init"]
            assert Image.open(Path(conditioning) / "2d_edit.png").getpixel((0, 0)) == (0, 0, 255)
            edited = ed.sample_sparse_structure_denoise(grid)
            assert encoder(grid) is grid
        else:
            assert not options["re_init"] and options["skip_step"] == 0
            edited = ed.sample_sparse_structure_denoise()
        assert edited[0, 0, 2, 2, 2].item() == (mode not in ("text", "override"))
        assert edited[0, 0, 1, 1, 1] == 1  # Interior cell outside the edit box.
        mesh = trimesh.creation.box()
        if mode == "arbitrary":
            sampler = ed.InversionFlowEulerGuidanceIntervalSampler()
            sampler.sample_once = Mock(return_value=torch.zeros(1))
            sampler.sample(None, 1, torch.zeros(1), None, 5)
            assert sampler.sample_once.call_count == 12
            mesh = ed.postprocessing_utils.to_glb(None, mesh, texture_size=1024)
            assert mesh.visual.kind == "vertex"
        mesh.export(raw)

    module(monkeypatch, "inference", run_3d_editing=edit, run_3d_rendering=render, run_feature_extraction=features)
    request = dict(bounds=[61, 2, 61]*2, parent_glb=parent, **images)
    if mode == "arbitrary":
        request.update(fast_preview=True, steps=12)
        del request["bounds"]
        request["edit_voxels"] = trellis_to_unity([(2, 2, 2), (3, 2, 2), (2, 2, 3)])
    if mode == "soft_preview":
        for key, filename in worker._IMAGE_FILES.items():
            Image.open(images[key]).save(tmp_path / filename)
        Image.new("RGB", (4, 3), "blue").save(tmp_path / "2d_edit_seed123.png")
        meta = dict(region_trellis=[[2, 2, 2], [7, 6, 5]], add_trellis=[[7, 6, 5]],
                    candidates=[dict(seed=42), dict(seed=123)])
        (tmp_path / "preview_meta.json").write_text(json.dumps(meta))
        request = dict(preview_dir=tmp_path, candidate_index=1, parent_glb=parent,
                       voxel_guidance_mode="2d_plus_soft_init")
    refiner = Mock()
    refiner.return_value.refine.side_effect = lambda coords: coords
    monkeypatch.setattr(worker, "ArtDecoRefiner", refiner)
    if mode != "text":
        monkeypatch.setenv("ARTDECO_CHECKPOINT", "weights")
        request["use_artdeco_override"] = mode == "override"
    else:
        request.update(mode="text", source_prompt="old", target_prompt="new")
    folder = tmp_path / "job"
    coords = worker.run_job("voxhammer", request, folder)
    assert json.loads((folder / "progress.json").read_bytes()) == dict(stage="done", progress=1, detail=None)
    assert len(coords) == 216 - int(mode in ("text", "override"))
    if mode == "arbitrary":
        points = sys.modules["utils3d"].io.write_ply.call_args.args[1]
        np.testing.assert_allclose(points, (np.array([(2, 2, 2), (2, 2, 3), (3, 2, 2)]) + 0.5) / 64 - 0.5)
    assert len(json.loads((folder / "coords.json").read_text())) == len(coords)
    assert (folder / "model.glb").read_bytes()[:4] == b"glTF"
    factories[mode == "text"].from_pretrained.assert_called_once_with(
        config.voxhammer_text_model if mode == "text" else config.voxhammer_image_model)
    assert refiner.called == (mode == "override")
    assert ed.torch is torch
    assert ed.postprocessing_utils.to_glb is normal_export
    assert ed.ply_to_ss_mask is orig_mask


@pytest.mark.parametrize("grad_enabled", [True, False])
def test_voxhammer_restores_grad_mode_between_jobs(config, tmp_path, images, monkeypatch, grad_enabled):
    grid = torch.zeros((1, 1, 64, 64, 64))
    grid[0, 0, 0, 0, 0] = 1
    ed = SimpleNamespace(torch=torch, InversionFlowEulerGuidanceIntervalSampler=type("Sampler", (), {"sample": Mock()}),
                         ply_to_ss_mask=Mock(),
                         ply_to_coords=lambda _: torch.tensor([[2, 2, 2], [0, 0, 0]]),
                         sample_sparse_structure_denoise=lambda: grid.clone())
    module(monkeypatch, "voxhammer", edit_pipeline=ed)
    module(monkeypatch, "utils3d", io=SimpleNamespace(write_ply=Mock()))
    module(monkeypatch, "trellis.pipelines", TrellisImageTo3DPipeline=Mock())
    monkeypatch.setattr(worker, "_prepare_render", Mock())

    def edit(pipeline, render, raw, conditioning, **options):
        assert torch.is_grad_enabled() is False
        ed.sample_sparse_structure_denoise()
        ed.torch.set_grad_enabled(True)
        assert torch.is_grad_enabled() is True
        trimesh.creation.box().export(raw)

    module(monkeypatch, "inference", run_3d_editing=edit)
    request = dict(bounds=[61, 2, 61]*2, parent_glb=tmp_path / "parent.glb", **images)
    pipeline_cache = {}
    with torch.set_grad_enabled(grad_enabled):
        for _ in range(2):
            assert worker.voxhammer(request, tmp_path, config, pipeline_cache=pipeline_cache) == [(63, 0, 63)]
            assert torch.is_grad_enabled() is grad_enabled


def test_amodal(config, images, tmp_path, monkeypatch):
    monkeypatch.setenv("AMODAL3R_ROOT", str(tmp_path))
    request = dict(image=images["src_image"], mask=images["mask_image"])
    with pytest.raises(ValueError, match="grayscale"):
        worker._amodal_inputs(request)
    mask = Image.new("L", (4, 3))
    mask.putdata([0, 188, 255, 255]*3)
    mask.save(request["mask"])
    pipe = Mock()
    pipe.sample_sparse_structure.return_value = torch.tensor([[0, 1, 2, 3]])
    def reconstruct(images, masks, **kwargs):
        assert kwargs["sparse_structure_sampler_params"] == dict(steps=25, cfg_strength=7.5)
        assert kwargs["slat_sampler_params"] == dict(steps=12, cfg_strength=3.0)
        assert set(masks[0].getdata()) == {0, 188, 255}
        pipe.sample_sparse_structure()
        return {"gaussian": [1], "mesh": [2]}
    pipe.run_multi_image.side_effect = reconstruct
    factory = Mock()
    factory.from_pretrained.return_value = pipe
    module(monkeypatch, "amodal3r.pipelines", Amodal3RImageTo3DPipeline=factory)
    to_glb = Mock(return_value=trimesh.creation.box())
    module(monkeypatch, "amodal3r.utils.postprocessing_utils", to_glb=to_glb)
    assert worker.run_job("amodal3r", dict(request, slat_steps=12), tmp_path / "out") == [(62, 3, 61)]
    to_glb.assert_called_once_with(1, 2, simplify=0.92)


def test_local_dino(config, tmp_path, monkeypatch):
    (tmp_path / "hubconf.py").touch()
    original = Mock()
    monkeypatch.setattr(torch.hub, "load", original)
    with worker._local_dino(tmp_path):
        torch.hub.load("facebookresearch/dinov2:main", "dino")
        original.assert_called_once_with(str(tmp_path), "dino", source="local")
        with pytest.raises(FileNotFoundError):
            torch.hub.download_url_to_file("unused", "missing")
    assert torch.hub.load is original


@pytest.mark.parametrize("width,cleaned", [(1, True), (2, False)])
def test_artdeco_channel_inference(tmp_path, width, cleaned):
    weights = {}
    for i in range(9):
        if i in (5, 7):
            shape = (width, width, 4, 4, 4)
        else:
            shape = (1 if i == 8 else width, 1 if i == 0 else width, 3, 3, 3)
        prefix = ("" if cleaned else "geometry.density_network.") + f"conv_{i}"
        weights[prefix + ".weight"] = torch.zeros(shape)
        weights[prefix + ".bias"] = torch.zeros(1 if i == 8 else width)
    path = tmp_path / "test.pt"
    torch.save({"density_network_state_dict" if cleaned else "state_dict": weights}, path)
    refiner = ArtDecoRefiner(path, 1., "cpu")
    assert refiner.layers["conv_1"].in_channels == width
@pytest.fixture
def api(config, monkeypatch, tmp_path):
    calls = []
    for kind in ("AMODAL3R", "VOXHAMMER"):
        monkeypatch.setenv(kind + "_PYTHON", sys.executable)
        monkeypatch.setenv(kind + "_ROOT", str(tmp_path))

    def run(command, **options):
        python, flag, package, kind, request_file = command
        assert Path(python) == Path(sys.executable) and flag == "-m" and package == "pipeline.worker"
        assert options["check"] and (options["cwd"] / "pipeline" / "worker.py").is_file()
        path = Path(request_file)
        calls.append((kind, json.loads(path.read_text())))
        (path.parent / "coords.json").write_text("[[1,2,3]]")
        (path.parent / "model.glb").write_bytes(b"glTF")
    monkeypatch.setattr(server.subprocess, "run", run)
    with TestClient(server.app) as client:
        yield client, calls


def test_status(api):
    client, calls = api
    for route in ("/health", "/status"):
        response = client.get(route)
        assert response.status_code == 200 and response.json() == PipelineConfig.from_env().status_dict()
    assert not calls


@pytest.mark.parametrize("mode", ["image", "text"])
def test_edit_api(api, images, tmp_path, mode):
    client, calls = api
    glb = tmp_path / "parent.glb"
    glb.touch()
    body = dict(parent_glb=str(glb), bounds=[0, 0, 0, 1, 2, 3])
    body.update(images if mode == "image" else dict(mode=mode, source_prompt="old", target_prompt="new"))
    response = client.post("/voxhammer/edit", json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["voxel_count"] == 1 and data["coords"] == [[1, 2, 3]]
    assert data["model_url"] == f"/jobs/{data['job_id']}/model.glb"
    assert client.get(data["model_url"]).content == b"glTF"
    assert calls[0][0] == "voxhammer" and calls[0][1]["mode"] == mode


@pytest.mark.parametrize("change", [
    {}, {"mode": "text", "source_prompt": "old"}, {"mode": "other"},
    {"bounds": [1, 0, 0, 0, 0, 0]}, {"bounds": [64]*6}, {"bounds": [1.5]*6},
    {"bounds": [0]*5}, {"cfg": [1.]},
])
def test_edit_api_validation(api, change, tmp_path):
    client, calls = api
    parent = tmp_path / "parent.glb"
    parent.touch()
    body = dict(mode="text", source_prompt="old", target_prompt="new", parent_glb=str(parent), bounds=[0]*6)
    if not change:
        body.update(mode="image")
    elif change == {"mode": "text", "source_prompt": "old"}:
        del body["target_prompt"]
    body.update(change)
    assert client.post("/voxhammer/edit", json=body).status_code == 422
    assert not calls


@pytest.mark.parametrize("encoding", ["json", "upload", "form_paths"])
def test_amodal_api(api, images, encoding):
    client, calls = api
    data = dict(image=images["src_image"], mask=images["mask_image"], steps=9, seed=7)
    if encoding == "json":
        response = client.post("/amodal3r", json=data)
    elif encoding == "form_paths":
        response = client.post("/amodal3r", files={k: (None, str(v)) for k, v in data.items()})
    else:
        files = {key: ("image.png", Path(data.pop(key)).read_bytes(), "image/png") for key in ("image", "mask")}
        response = client.post("/amodal3r", data=data, files=files)
    assert response.status_code == 200, response.text
    kind, request = calls[0]
    assert kind == "amodal3r" and request["steps"] == 9 and request["seed"] == 7
    assert Path(request["image"]).read_bytes() == Path(images["src_image"]).read_bytes()
    assert response.json()["coords"] == [[1, 2, 3]]
    assert client.get(response.json()["model_url"]).content == b"glTF"
def test_transformed_glb_export(tmp_path):
    scene = trimesh.Scene()
    scene.add_geometry(trimesh.creation.box(), transform=trimesh.transformations.translation_matrix([2, 3, 4]))
    path = tmp_path / "model.glb"
    worker.export_mesh(scene, path)
    restored = trimesh.load(path, force="scene")
    np.testing.assert_allclose(restored.bounds, scene.bounds)
    data = path.read_bytes()
    header_size = int.from_bytes(data[12:16], "little")
    tree = json.loads(data[20:20 + header_size])
    assert len(tree["nodes"]) == 1 and tree["nodes"][0]["mesh"] == 0


def test_cli_request_and_outputs(config, tmp_path, monkeypatch):
    monkeypatch.setenv("AMODAL3R_ROOT", str(tmp_path))
    folder = tmp_path / "jobs" / "first"
    folder.mkdir(parents=True)
    path = folder / "request.json"
    path.write_text(json.dumps({"seed": 17}))
    def generate(request, output, settings):
        assert request["seed"] == 17 and settings.amodal3r_root == tmp_path
        worker.export_mesh(trimesh.creation.box(), output / "model.glb")
        return [(1, 2, 3)]
    monkeypatch.setattr(worker, "amodal", generate)
    monkeypatch.setattr(sys, "argv", ["pipeline.worker", "amodal3r", str(path)])
    worker.main()
    assert json.loads((folder / "coords.json").read_bytes()) == [[1, 2, 3]]
    assert (folder / "model.glb").read_bytes()[:4] == b"glTF"


def test_concurrent_render_build(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    parent = tmp_path / "parent.glb"
    parent.write_bytes(b"mesh")
    official = SimpleNamespace(run_3d_rendering=Mock(side_effect=render), run_feature_extraction=features)
    def prepare(index):
        folder = tmp_path / str(index)
        worker._prepare_render(official, parent, folder, tmp_path / "cache")
        return (folder / "features.npz").read_bytes()
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(prepare, [1, 2])) == [b"mesh", b"mesh"]
    official.run_3d_rendering.assert_called_once()


def test_unconfigured_service(config, images):
    with TestClient(server.app) as client:
        response = client.post("/amodal3r", json={"image": images["src_image"], "mask": images["mask_image"]})
    assert response.status_code == 503 and "AMODAL3R_PYTHON" in response.json()["detail"]


def test_artdeco_solid_and_surface():
    refiner = ArtDecoRefiner.__new__(ArtDecoRefiner)
    refiner.layers = {"upsample": torch.nn.Upsample(scale_factor=4)}
    refiner.device = "cpu"
    refiner.threshold = 0.5
    coords = trellis_to_unity([(10, 12, 14)])
    solid = set(unity_to_trellis(refiner.refine(coords, surface_only=False)))
    shell = set(unity_to_trellis(refiner.refine(coords)))
    assert len(solid) == 6**3 and len(shell) == 6**3 - 4**3
    assert (10, 12, 14) in solid - shell
    assert shell < solid


def test_parent_voxelization(tmp_path, monkeypatch):
    path = tmp_path / "parent.glb"
    trimesh.creation.box().export(path)
    sampler = Mock(return_value=(np.array([[0.5, -0.5, -0.25], [0.5, -0.5, -0.25]]), []))
    monkeypatch.setattr(trimesh.sample, "sample_surface", sampler)
    assert voxel_edit._voxelize_parent_trellis(path) == {(63, 48, 0)}
    mesh, count = sampler.call_args.args
    assert isinstance(mesh, trimesh.Trimesh) and count == 60000


def test_detailize_context_and_crop(monkeypatch):
    wall, removed, added, detail = [(i, 4, 5) for i in range(4)]
    monkeypatch.setattr(voxel_edit, "_voxelize_parent_trellis", lambda _: {removed, wall})
    refiner = Mock()
    for output, expected in (([wall, detail], {detail}), ([wall], {added})):
        refiner.refine.return_value = trellis_to_unity(output)
        result = voxel_edit.detailize_voxels_with_artdeco("parent.glb", {removed, added, detail},
                                                         {added}, None, refiner=refiner)
        assert result == expected
        refiner.refine.assert_called_with(sorted(trellis_to_unity([wall, added])), surface_only=False)


def test_detailized_projection(config, tmp_path, monkeypatch):
    checkpoint = tmp_path / "test.pt"
    checkpoint.touch()
    raw, detail = (2, 3, 4), (2, 4, 4)
    request = dict(prompt="roof", parent_glb="parent.glb", add_voxels=trellis_to_unity([raw]),
                   edit_voxels=trellis_to_unity([detail]), artdeco_detailize=True, artdeco_checkpoint=checkpoint)
    monkeypatch.setattr(voxel_edit, "detailize_voxels_with_artdeco", Mock(return_value={detail}))
    render = Mock(return_value=dict(render="render.png", mask="mask.png", guide="guide.png"))
    monkeypatch.setattr(voxel_edit, "render_edit_projection", render)
    monkeypatch.setattr(voxel_edit, "generate_2d_candidates", Mock(return_value=[]))
    voxel_edit.run_preview_2d(request, tmp_path, config)
    assert render.call_args.args[2] == {detail}
    meta = json.loads((tmp_path / "preview_meta.json").read_bytes())
    assert meta["add_trellis"] == [list(detail)] and meta["raw_add_trellis"] == [list(raw)]
    assert meta["artdeco_detailized"] and meta["artdeco_checkpoint"] == checkpoint.name


def test_delete_preview(config, tmp_path, monkeypatch):
    trimesh.creation.box().export(tmp_path / "parent.glb")
    monkeypatch.setattr(voxel_edit, "_voxelize_parent_trellis", Mock(return_value={(32, 32, 32)}))
    request = dict(parent_glb="parent.glb", edit_operation="delete", edit_voxels=[[1, 2, 3]])
    assert server.PreviewRequest(**request).prompt == voxel_edit.DELETE_PROMPT
    invalid = dict(request, add_voxels=[[4, 5, 6]])
    with pytest.raises(ValueError, match="Delete operation does not accept add_voxels"):
        server.PreviewRequest(**invalid)
    with pytest.raises(ValueError, match="Delete operation does not accept add_voxels"):
        voxel_edit.run_preview_2d(invalid, tmp_path, config)
    src = Image.new("RGB", (8, 8), "red")
    src.save(tmp_path / "src.png")
    mask = Image.new("L", src.size)
    mask.putpixel((2, 3), 255)
    mask.save(tmp_path / "mask.png")
    monkeypatch.setattr(voxel_edit, "render_edit_projection",
                        Mock(return_value=dict(render="src.png", mask="mask.png", guide=None)))
    factory = Mock()
    pipe = factory.from_pretrained.return_value
    pipe.to.return_value = pipe
    pipe.return_value = SimpleNamespace(images=[src])
    module(monkeypatch, "diffusers", StableDiffusionXLInpaintPipeline=factory)
    events = []
    def progress(folder, stage, value, detail=None):
        write(folder, stage, value, detail)
        events.append(json.loads((folder / "progress.json").read_bytes()))

    write = worker._write_progress
    monkeypatch.setattr(worker, "_write_progress", progress)
    worker.run_job("preview2d", dict(request, seeds=[42], camera_elevation=0), tmp_path, config)
    view = voxel_edit.render_edit_projection.call_args.args[5]
    assert view["elevation_deg"] == 0 and view["azimuth_deg"] in range(0, 360, 30)
    assert [(e["stage"], e["progress"]) for e in events] == [
        ("projecting", 0.2), ("inpainting", 0.5), ("done", 1.0)]
    args = pipe.call_args.kwargs
    assert args["image"].getpixel((2, 3)) == (255, 255, 255)
    assert args["image"].getpixel((0, 0)) == (255, 0, 0)
    assert args["strength"] == 0.98 and args["prompt"] == voxel_edit.DELETE_PROMPT
    monkeypatch.setattr(voxel_edit, "_voxelize_parent_trellis", Mock(side_effect=AssertionError))
    voxel_edit.run_preview_2d(dict(request, seeds=[42], camera_azimuth=37), tmp_path, config)
    assert voxel_edit.render_edit_projection.call_args.args[5]["azimuth_deg"] == 37


def test_fast_to_glb(tmp_path):
    points = torch.tensor([[0., 1., 0.], [0., 0., 1.], [0., 1., 0.1]])
    faces = torch.tensor([[0, 1, 2]])
    mesh = SimpleNamespace(vertices=points, faces=faces)
    app = SimpleNamespace(get_xyz=points[:2], get_features=torch.tensor([[[2., -2., 0.]], [[-2., 0., 2.]]]))
    post = Mock(return_value=(points.numpy(), faces.numpy()))
    result = worker._fast_to_glb(app, mesh, postprocess_mesh=post)
    assert post.call_args.kwargs == dict(simplify=True, simplify_ratio=0.95, fill_holes=False, verbose=False)
    np.testing.assert_allclose(result.vertices, [[0, 0, -1], [0, 1, 0], [0, 0.1, -1]])
    np.testing.assert_array_equal(result.visual.vertex_colors, [[255, 0, 55, 255], [0, 55, 255, 255],
                                                               [255, 0, 55, 255]])
    model = tmp_path / "fast.glb"
    result.export(model)
    restored = trimesh.load(model, force="mesh", process=False)
    np.testing.assert_array_equal(restored.visual.vertex_colors, result.visual.vertex_colors)
    app.get_features = (torch.tensor([[[0.03, 0.25, 0.75]]] * 2) - 0.5) / 0.28209479177387814
    assert (worker._fast_to_glb(app, mesh).visual.vertex_colors == [1, 13, 133, 255]).all()
    assert (worker._fast_to_glb(None, mesh).visual.vertex_colors == [180, 180, 180, 255]).all()


def test_delete_camera_silhouette():
    edit = {(20, y, z) for y in range(25, 36) for z in range(25, 36)}
    wall = {(40, y, z) for y in range(15, 46) for z in range(20, 41)}
    bounds = ([-0.5] * 3, [0.5] * 3)
    camera = voxel_edit.choose_delete_camera(*bounds, wall | edit, edit, 0)
    angle = np.deg2rad(camera["azimuth_deg"])
    def pixels(cells, angle):
        return {(round(-x * np.sin(angle) + y * np.cos(angle)), z) for x, y, z in cells}
    assert pixels(edit, 0) <= pixels(wall, 0)
    assert pixels(edit, angle).isdisjoint(pixels(wall, angle))
    assert camera["elevation_deg"] == 0
    assert voxel_edit.choose_delete_camera(*bounds, edit, edit) == voxel_edit.choose_edit_camera(*bounds, edit)


@pytest.mark.parametrize("options", [dict(steps=0), dict(steps=True), dict(steps=51),
                                     dict(steps=12, skip_step=12),
                                     dict(steps=4, voxel_guidance_mode="2d_plus_soft_init")])
def test_edit_steps_validation(config, tmp_path, options):
    with pytest.raises(ValueError, match="steps"):
        worker.voxhammer(options, tmp_path, config)
    with pytest.raises(ValueError, match="steps"):
        server.EditRequest(bounds=[0]*6, parent_glb="parent", mode="text",
                           source_prompt="a", target_prompt="b", **options)


def test_soft_initialization_explicit_skip():
    body = dict(bounds=[0]*6, parent_glb="parent", mode="text", source_prompt="a", target_prompt="b",
                voxel_guidance_mode="2d_plus_soft_init")
    assert server.EditRequest(**body, steps=1, skip_step=0).skip_step == 0
    assert server.EditRequest(**body, steps=50, skip_step=49).skip_step == 49


@pytest.mark.parametrize("stage", [1, 2])
def test_configurable_sample_progress(tmp_path, stage):
    class Sparse:
        def __init__(self, coords, feats):
            self.coords, self.feats = coords, feats

        def replace(self, feats):
            return Sparse(self.coords, feats)

        def cpu(self):
            return self

    events = []
    def progress(*args):
        worker._write_progress(tmp_path, *args)
        events.append(json.loads((tmp_path / "progress.json").read_bytes()))

    sample = worker._configurable_sample(12, progress)
    sampler = SimpleNamespace(sample_once=Mock(side_effect=lambda model, current, *args: current))
    noise = torch.tensor([1., 2.])
    mask = torch.tensor([0., 1.])
    target = torch.zeros_like(noise)
    kwargs = {}
    if stage == 1:
        kwargs.update(skip_step=3, noise_init=noise)
    else:
        coords = torch.tensor([[0, 1, 2, 3], [0, 4, 5, 6]])
        noise = Sparse(coords, noise)
        target = Sparse(coords.flip(0), target)
        mask = coords[:1]
    source, history, kv = sample(sampler, None, stage, noise, None, 5, **kwargs)
    result, _, _ = sample(sampler, None, stage, target, None, 5, history, mask, kv,
                          skip_step=kwargs.get("skip_step"), is_text=True)
    if stage == 1:
        assert result.tolist() == [source[0].item(), 0]
    else:
        assert result.feats.tolist() == [0, 1]
    times = np.linspace(1, 0, 13)
    expected = (3 * times / (1 + 2 * times))[kwargs.get("skip_step", 0):]
    assert list(history) == [str(t) for t in expected[-2::-1]]
    total = len(expected) - 1
    calls = sampler.sample_once.call_args_list
    assert len(calls) == 2 * total
    np.testing.assert_allclose([call.args[2] for call in calls[total:]], expected[:-1])
    for phase, start in (("inverse", 0.1), ("sample", 0.3)):
        values = [e["progress"] for e in events if e["stage"] == f"stage{stage}_{phase}"]
        np.testing.assert_allclose(values, np.linspace(start, start + 0.2, total + 1) + (stage - 1)*0.4,
                                   atol=0.00005)


def test_async_jobs(api, tmp_path, monkeypatch):
    client, _ = api
    manager = server._AsyncJobManager()
    monkeypatch.setattr(server, "_async_jobs", manager)
    parent = tmp_path / "parent.glb"
    parent.touch()
    preview = dict(parent_glb=str(parent), bounds=[0]*6, prompt="tower")
    submit = "/jobs/voxhammer/preview"
    assert client.post(submit, json=preview).status_code == 503
    monkeypatch.setenv("VOXHAMMER_BLENDER", str(parent))
    assert client.post(submit, json=dict(preview, bounds=[64]*6)).status_code == 422
    assert client.get("/jobs/missing/status").status_code == 404
    assert client.get(f"/jobs/{server.uuid4()}/status").status_code == 404
    gate, started, finish = threading.Event(), threading.Event(), threading.Event()
    for _ in range(2):
        manager.executor.submit(gate.wait, 10)

    def dispatch(kind, body, config, folder):
        if kind == "voxhammer":
            assert body.steps == 12
            if body.fast_preview:
                return dict(model_url=f"/jobs/{folder.name}/model.glb", coords=[[1, 2, 3]])
            raise ValueError("simulated worker failure")
        worker._write_progress(folder, "inpainting", 0.5)
        started.set()
        assert finish.wait(10)
        (folder / "preview_meta.json").write_text(json.dumps(dict(parent_glb=str(parent), candidates=[{}])))
        return dict(preview_id=folder.name)

    def terminal(url):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = client.get(url).json()
            if state["status"] in ("succeeded", "failed"):
                return state
            time.sleep(0.01)
        pytest.fail("Job did not finish")

    monkeypatch.setattr(server, "_dispatch", dispatch)
    try:
        response = client.post(submit, json=preview)
        assert response.status_code == 202
        ticket = response.json()
        url = ticket["status_url"]
        assert ticket["kind"] == "preview2d" and ticket["status"] == "queued"
        assert client.get(url).json()["status"] == "queued"
        gate.set()
        assert started.wait(10)
        live = client.get(url).json()
        assert (live["status"], live["stage"], live["progress"]) == ("running", "inpainting", 0.5)
        finish.set()
        done = terminal(url)
        assert done["result"]["preview_id"] == ticket["job_id"] and done["progress"] == 1
        assert client.get(url).json() == done  # Finished state is read from disk.
        edit = dict(parent_glb=str(parent), preview_id=ticket["job_id"], steps=12)
        endpoint = "/jobs/voxhammer/edit"
        other = tmp_path / "other.glb"
        other.touch()
        for change in (dict(skip_step=12), dict(candidate_index=1), dict(parent_glb=str(other)),
                       dict(preview_id=str(server.uuid4()))):
            assert client.post(endpoint, json=dict(edit, **change)).status_code == 422
        response = client.post(endpoint, json=edit)
        assert response.status_code == 202 and response.json()["kind"] == "voxhammer"
        failed = terminal(response.json()["status_url"])
        assert failed["status"] == "failed" and failed["result"] is None
        assert failed["error"] == "simulated worker failure"
        response = client.post(endpoint, json=dict(edit, fast_preview=True))
        edited = terminal(response.json()["status_url"])
        assert edited["status"] == "succeeded" and edited["result"]["coords"] == [[1, 2, 3]]
    finally:
        gate.set()
        finish.set()
        manager.executor.shutdown()


def test_resident_protocol(config, tmp_path, monkeypatch):
    from subprocess import run
    monkeypatch.setenv("AMODAL3R_ROOT", str(tmp_path))
    factory = Mock()
    seeds = []
    events = []
    monkeypatch.setattr(worker.gc, "collect", lambda: events.append("collect"))
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: events.append("empty_cache"))

    def reconstruct(request, folder, config, *, pipeline_cache):
        events.append("job")
        worker._load_pipeline(factory, "model", ("amodal3r", "model"), pipeline_cache)
        seeds.append(torch.rand(1).item())
        print("python progress")
        os.write(1, b"native progress\n")
        run([sys.executable, "-c", "print('child progress')"], check=True)
        if request.get("fail"):
            raise ValueError("failed job")
        return [(1, 2, 3)]

    monkeypatch.setattr(worker, "amodal", reconstruct)
    jobs = []
    for index in range(3):
        folder = tmp_path / str(index)
        folder.mkdir()
        path = folder / "request.json"
        path.write_text(json.dumps({"fail": index == 1}))
        jobs.append(json.dumps(dict(kind="amodal3r", request_file=str(path))))
    protocol = io.StringIO()
    worker._serve_loop("amodal3r", jobs, protocol)
    assert list(map(json.loads, protocol.getvalue().splitlines())) == [
        {"ok": True}, {"ok": False, "error": "failed job"}, {"ok": True}]
    factory.from_pretrained.assert_called_once_with("model")
    assert len(set(seeds)) == 1
    assert events == ["empty_cache", "job", "collect", "empty_cache"] * 3
    for index in range(3):
        log = (tmp_path / str(index) / "worker.log").read_text()
        assert all(msg in log for msg in ("python progress", "native progress", "child progress"))


def test_resident_device_handoff(config, monkeypatch):
    events = []
    trellis = Mock()
    trellis.to.side_effect = lambda device: events.append(("trellis", device))
    trellis.cuda.side_effect = lambda: events.append(("trellis", "cuda"))
    sdxl = Mock()
    sdxl.to.side_effect = lambda device: events.append(("sdxl", device))
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: events.append("empty"))
    key = ("image", config.voxhammer_image_model)
    cache = dict(pipelines={key: trellis}, sdxl={config.sdxl_inpaint_model: sdxl})
    options = worker._resident_options("preview2d", {}, config, cache)
    assert options["sdxl_cache"][config.sdxl_inpaint_model] is sdxl
    assert events == [("trellis", "cpu"), "empty"]
    events.clear()
    options = worker._resident_options("voxhammer", {}, config, cache)
    factory = Mock()
    assert worker._load_pipeline(factory, key[1], key, options["pipeline_cache"]) is trellis
    factory.from_pretrained.assert_not_called()
    assert events == [("sdxl", "cpu"), "empty", ("trellis", "cuda")]


def test_resident_pool_retries_only_transport_errors(tmp_path, monkeypatch):
    procs = [Mock(), Mock()]
    for proc in procs:
        proc.poll.return_value = None
        proc.stdin = io.StringIO()
    procs[0].stdout = io.StringIO()
    procs[1].stdout = io.StringIO('{"ok":true}\n{"ok":false,"error":"invalid job"}\n{"ok":true}\n')
    spawn = Mock(side_effect=procs)
    monkeypatch.setattr(server.subprocess, "Popen", spawn)
    pool = server._ResidentWorkerPool()
    path = tmp_path / "request.json"
    args = ("voxhammer", sys.executable, tmp_path, "preview2d", path, {})
    try:
        pool.run(*args)
        with pytest.raises(ValueError, match="invalid job"):
            pool.run(*args)
        pool.run(*args)
        assert spawn.call_count == 2
        assert spawn.call_args.args[0][-2:] == ["serve", "voxhammer"]
        jobs = list(map(json.loads, procs[1].stdin.getvalue().splitlines()))
        assert jobs == [{"kind": "preview2d", "request_file": str(path)}] * 3
    finally:
        pool.close()
