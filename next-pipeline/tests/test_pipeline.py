"""CPU contracts for voxel geometry, runtime adapters and HTTP dispatch."""
from dataclasses import fields
import json
from pathlib import Path
import sys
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
    for key in ("ARTDECO_DENSITY_THRESHOLD", "VOXHAMMER_MODEL", "VRCRAFTER_PIPELINE_WORK_DIR"):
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
    ed = SimpleNamespace(torch=torch, ply_to_ss_mask=orig_mask,
                         ply_to_coords=lambda _: torch.tensor([[2, 2, 2], [0, 0, 0]]),
                         sample_sparse_structure_denoise=lambda: grid.clone())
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
        trimesh.creation.box().export(raw)

    module(monkeypatch, "inference", run_3d_editing=edit, run_3d_rendering=render, run_feature_extraction=features)
    request = dict(bounds=[61, 2, 61]*2, parent_glb=parent, **images)
    if mode == "arbitrary":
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
    assert ed.ply_to_ss_mask is orig_mask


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
