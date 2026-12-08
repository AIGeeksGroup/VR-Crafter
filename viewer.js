// Interactive turntable viewer for the VR-Crafter meshes (GLB) and stage-1 voxel sets (JSON).
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const HOUSE = 'assets/VR-Crafter-house-edit-with-voxels/01_local_edit_house_roof/';
const MESHES = [
  { id: 'rev0', name: 'House · original', short: 'Original', note: 'Before edit', mesh: HOUSE + 'house_before_rev0.glb', vox: HOUSE + 'voxels/house_before_rev0_voxels.glb', count: 15855 },
  { id: 's777', name: 'House · double-tier roof', short: 'Double-tier roof', note: 'After edit · style A', mesh: HOUSE + 'house_after_double_tier_roof_seed777.glb', vox: HOUSE + 'voxels/house_after_double_tier_roof_seed777_voxels.glb', count: 17776 },
  { id: 's123', name: 'House · temple roof', short: 'Temple roof', note: 'After edit · style B', mesh: HOUSE + 'house_after_temple_roof_seed123.glb', vox: HOUSE + 'voxels/house_after_temple_roof_seed123_voxels.glb', count: 15541 },
];
const VOXSETS = [
  ['stage1b-voxels', '01_mug', 'Mug'], ['stage1b-voxels', '02_car_bike', 'Car & bike'], ['stage1b-voxels', '03_umbrella', 'Umbrella'],
  ['stage1b-voxels', '04_christmas_tree', 'Christmas tree'], ['stage1b-voxels', '05_chair_bear', 'Chair & bear'],
  ['stage1-voxels', '01_drone_pad', 'Drone pad'], ['stage1-voxels', '02_castle_ruin', 'Castle ruin'], ['stage1-voxels', '03_blacksmith', 'Blacksmith'],
  ['stage1-voxels', '04_truck', 'Truck'], ['stage1-voxels', '05_log_cabin', 'Log cabin'],
].map(([dir, file, name]) => ({ id: file + dir, name, json: `assets/${dir}/voxels/${file}.json`, input: `assets/${dir}/inputs/${file}.jpg` }));

const canvas = document.getElementById('viewer-canvas');
const stage = canvas.parentElement;
const $ = (id) => document.getElementById(id);
const titleEl = $('viewer-title-label'), metaEl = $('viewer-meta'), loadingEl = $('viewer-loading');
const inputBox = $('viewer-input'), inputImg = $('viewer-input-img'), modesEl = $('viewer-modes'), spinBtn = $('viewer-spin');

let floor, renderer, scene, camera, controls, current = null, mode = 'mesh', spinning = true, visible = false, started = false, token = 0;
const cache = new Map();
const loader = new GLTFLoader();
const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
if (reduceMotion) spinning = false;

function init() {
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(32, 1, 0.01, 50);
  camera.position.set(1.55, 0.95, 1.85);
  controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.minDistance = 0.8;
  controls.maxDistance = 5;
  controls.autoRotate = spinning;
  controls.autoRotateSpeed = 1.6;
  controls.target.set(0, 0, 0);
  scene.add(new THREE.HemisphereLight(0xf3ecff, 0x2a2238, 1.6));
  const key = new THREE.DirectionalLight(0xffffff, 2.2); key.position.set(2.5, 4, 3); scene.add(key);
  const rim = new THREE.DirectionalLight(0xc6a2ff, 1.1); rim.position.set(-3, 1.5, -2.5); scene.add(rim);
  floor = new THREE.Mesh(new THREE.CircleGeometry(0.62, 64), new THREE.MeshBasicMaterial({ color: 0x9a6cd0, transparent: true, opacity: 0.1 }));
  floor.rotation.x = -Math.PI / 2; floor.position.y = -0.5; scene.add(floor);
  new ResizeObserver(resize).observe(stage);
  resize();
  renderer.setAnimationLoop(() => {
    if (!visible) return;
    controls.update();
    renderer.render(scene, camera);
  });
}

function resize() {
  const { width, height } = stage.getBoundingClientRect();
  renderer.setSize(width, height, false);
  camera.aspect = width / Math.max(height, 1);
  camera.updateProjectionMatrix();
}

// Scale any object so its bounding box fits a unit cube centred at the origin.
function normalize(obj) {
  const box = new THREE.Box3().setFromObject(obj);
  const size = box.getSize(new THREE.Vector3()), center = box.getCenter(new THREE.Vector3());
  const s = 1 / Math.max(size.x, size.y, size.z);
  const wrap = new THREE.Group();
  obj.position.sub(center);
  wrap.add(obj);
  wrap.scale.setScalar(s);
  wrap.userData.halfHeight = (size.y * s) / 2;
  return wrap;
}

function loadGLB(url, voxel) {
  return new Promise((resolve, reject) => loader.load(url, (gltf) => {
    const root = gltf.scene;
    root.traverse((o) => {
      if (!o.isMesh) return;
      if (voxel) o.material = new THREE.MeshStandardMaterial({ color: 0xd9cdee, roughness: 0.75, metalness: 0, flatShading: true });
      else if (o.material) { o.material.side = THREE.DoubleSide; }
    });
    resolve(normalize(root));
  }, undefined, reject));
}

async function loadVoxelJSON(url) {
  const data = await (await fetch(url)).json();
  const vox = data.voxels, n = vox.length, g = data.grid_size || 64;
  const geo = new THREE.BoxGeometry(0.9, 0.9, 0.9);
  const mat = new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0 });
  const mesh = new THREE.InstancedMesh(geo, mat, n);
  const m = new THREE.Matrix4(), c = new THREE.Color();
  let ymin = g, ymax = 0;
  for (const v of vox) { ymin = Math.min(ymin, v.y); ymax = Math.max(ymax, v.y); }
  const lo = new THREE.Color(0x6f45bf), hi = new THREE.Color(0xf3ecff);
  vox.forEach((v, i) => {
    // Unity grid (left-handed, Y up) -> three.js (right-handed): flip z.
    m.makeTranslation(v.x, v.y, g - 1 - v.z);
    mesh.setMatrixAt(i, m);
    c.copy(lo).lerp(hi, 0.15 + 0.85 * ((v.y - ymin) / Math.max(ymax - ymin, 1)));
    mesh.setColorAt(i, c);
  });
  mesh.instanceMatrix.needsUpdate = true;
  mesh.instanceColor.needsUpdate = true;
  mesh.computeBoundingBox();
  mesh.computeBoundingSphere();
  return { obj: normalize(mesh), count: n };
}

async function getAsset(key, fn) {
  if (!cache.has(key)) cache.set(key, fn().catch((e) => { cache.delete(key); throw e; }));
  return cache.get(key);
}

async function show(item) {
  const my = ++token;
  current = item;
  document.querySelectorAll('.viewer-item').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.id === item.id)));
  const isMesh = !!item.mesh;
  modesEl.hidden = !isMesh;
  inputBox.hidden = isMesh;
  if (!isMesh) { inputImg.src = item.input; inputImg.alt = `Input image for ${item.name}`; }
  titleEl.textContent = isMesh ? item.name : `${item.name} · stage-1 voxels`;
  loadingEl.hidden = false;
  try {
    let obj, count;
    if (isMesh) {
      const voxel = mode === 'voxels';
      obj = await getAsset(item.id + mode, () => loadGLB(voxel ? item.vox : item.mesh, voxel));
      count = voxel ? item.count : null;
      metaEl.textContent = voxel ? `${count.toLocaleString()} surface voxels · 64³` : item.note;
    } else {
      const r = await getAsset(item.id, () => loadVoxelJSON(item.json));
      obj = r.obj; metaEl.textContent = `${r.count.toLocaleString()} voxels · 64³ grid`;
    }
    if (my !== token) return;
    scene.children.filter((o) => o.userData.asset).forEach((o) => scene.remove(o));
    obj.userData.asset = true;
    scene.add(obj);
    floor.position.y = -obj.userData.halfHeight - 0.01;
  } catch (e) {
    if (my === token) metaEl.textContent = 'Could not load this asset';
    console.error(e);
  } finally {
    if (my === token) loadingEl.hidden = true;
  }
}

function buildLists() {
  const meshList = $('viewer-list-mesh'), voxList = $('viewer-list-vox');
  MESHES.forEach((it, i) => {
    const b = document.createElement('button');
    b.className = 'viewer-item'; b.dataset.id = it.id; b.setAttribute('aria-pressed', 'false');
    b.innerHTML = `<span class="vi-index">0${i + 1}</span><span class="vi-text"><strong>${it.short}</strong><small>${it.note}</small></span>`;
    b.addEventListener('click', () => show(it));
    meshList.appendChild(b);
  });
  VOXSETS.forEach((it) => {
    const b = document.createElement('button');
    b.className = 'viewer-item viewer-thumb'; b.dataset.id = it.id; b.setAttribute('aria-pressed', 'false');
    b.title = it.name;
    b.innerHTML = `<img src="${it.input}" alt="" loading="lazy"><span>${it.name}</span>`;
    b.addEventListener('click', () => show(it));
    voxList.appendChild(b);
  });
  modesEl.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => {
    mode = b.dataset.mode;
    modesEl.querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
    if (current && current.mesh) show(current);
  }));
  syncSpin();
  spinBtn.addEventListener('click', () => { spinning = !spinning; syncSpin(); });
}

function syncSpin() {
  spinBtn.setAttribute('aria-pressed', String(spinning));
  spinBtn.textContent = spinning ? 'Pause rotation Ⅱ' : 'Resume rotation ▷';
  if (controls) controls.autoRotate = spinning;
}

buildLists();
new IntersectionObserver(([entry]) => {
  visible = entry.isIntersecting;
  if (visible && !started) {
    started = true; init();
    const q = new URLSearchParams(location.search);
    const pick = [...MESHES, ...VOXSETS].find((it) => it.id === q.get('view')) || MESHES[0];
    if (q.get('mode') === 'voxels') modesEl.querySelector('[data-mode="voxels"]').click();
    show(pick);
  }
}, { rootMargin: '200px' }).observe(stage);
