// Synchronized multi-pane 3D viewers. One canvas covers a grid of .mv-cell elements; each cell gets
// its own scene, and all cells share one camera, so dragging anywhere rotates every view together.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const loader = new GLTFLoader();
const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
const cache = new Map();

function getAsset(key, fn) {
  if (!cache.has(key)) cache.set(key, fn().catch((e) => { cache.delete(key); throw e; }));
  return cache.get(key);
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
    gltf.scene.traverse((o) => {
      if (!o.isMesh) return;
      if (voxel) o.material = new THREE.MeshStandardMaterial({ color: 0xd9cdee, roughness: 0.75, metalness: 0, flatShading: true });
      else if (o.material) o.material.side = THREE.DoubleSide;
    });
    resolve(normalize(gltf.scene));
  }, undefined, reject));
}

async function loadVoxelJSON(url) {
  const data = await (await fetch(url)).json();
  const vox = data.voxels, g = data.grid_size || 64;
  const mesh = new THREE.InstancedMesh(new THREE.BoxGeometry(0.9, 0.9, 0.9), new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0 }), vox.length);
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
  const obj = normalize(mesh);
  obj.userData.count = vox.length;
  return obj;
}

class MultiView {
  constructor(root, { zoom = true, distance = 2.4, onStart } = {}) {
    this.root = root;
    this.canvas = root.querySelector('.mv-canvas');
    this.cells = [...root.querySelectorAll('.mv-cell')];
    this.loading = root.querySelector('.mv-loading');
    this.zoom = zoom;
    this.distance = distance;
    this.spinning = !reduceMotion;
    this.visible = false;
    this.started = false;
    this.spinBtn = document.querySelector(`[data-spin-for="${root.id}"]`);
    this.syncSpin();
    this.spinBtn?.addEventListener('click', () => { this.spinning = !this.spinning; this.syncSpin(); });
    new IntersectionObserver(([entry]) => {
      this.visible = entry.isIntersecting;
      if (this.visible && !this.started) { this.started = true; this.init(); onStart?.(this); }
    }, { rootMargin: '200px' }).observe(root);
  }

  syncSpin() {
    if (this.spinBtn) {
      this.spinBtn.setAttribute('aria-pressed', String(this.spinning));
      this.spinBtn.textContent = this.spinning ? 'Pause rotation Ⅱ' : 'Resume rotation ▷';
    }
    if (this.controls) this.controls.autoRotate = this.spinning;
  }

  makeScene() {
    const scene = new THREE.Scene();
    scene.add(new THREE.HemisphereLight(0xf3ecff, 0x2a2238, 1.6));
    const key = new THREE.DirectionalLight(0xffffff, 2.2); key.position.set(2.5, 4, 3); scene.add(key);
    const rim = new THREE.DirectionalLight(0xc6a2ff, 1.1); rim.position.set(-3, 1.5, -2.5); scene.add(rim);
    const floor = new THREE.Mesh(new THREE.CircleGeometry(0.62, 64), new THREE.MeshBasicMaterial({ color: 0x9a6cd0, transparent: true, opacity: 0.1 }));
    floor.rotation.x = -Math.PI / 2; floor.visible = false; scene.add(floor);
    return { scene, floor, obj: null };
  }

  init() {
    const r = this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: true, alpha: true });
    r.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    r.outputColorSpace = THREE.SRGBColorSpace;
    r.toneMapping = THREE.ACESFilmicToneMapping;
    r.toneMappingExposure = 1.05;
    r.setScissorTest(true);
    this.panes = this.cells.map(() => this.makeScene());
    this.camera = new THREE.PerspectiveCamera(32, 1, 0.01, 50);
    this.camera.position.set(0.8, 0.5, 1).normalize().multiplyScalar(this.distance);
    const c = this.controls = new OrbitControls(this.camera, this.canvas);
    c.enableDamping = true;
    c.dampingFactor = 0.08;
    c.enableZoom = this.zoom;
    c.enablePan = false;
    c.minDistance = 0.8;
    c.maxDistance = 6;
    c.autoRotate = this.spinning;
    c.autoRotateSpeed = 1.6;
    const resize = () => {
      const { width, height } = this.canvas.getBoundingClientRect();
      r.setSize(width, height, false);
    };
    new ResizeObserver(resize).observe(this.canvas);
    resize();
    r.setAnimationLoop(() => this.frame());
  }

  frame() {
    if (!this.visible) return;
    this.controls.update();
    const box = this.canvas.getBoundingClientRect();
    this.renderer.setScissor(0, 0, box.width, box.height);
    this.renderer.clear();
    this.cells.forEach((cell, i) => {
      const b = cell.getBoundingClientRect();
      const x = b.left - box.left, y = box.bottom - b.bottom;
      if (b.width < 2 || b.height < 2) return;
      const aspect = b.width / b.height;
      if (Math.abs(this.camera.aspect - aspect) > 1e-3) {
        // Keep the horizontal field of view fixed for tall, narrow cells so objects are not cropped.
        const base = THREE.MathUtils.degToRad(32);
        this.camera.fov = THREE.MathUtils.radToDeg(aspect >= 1 ? base : 2 * Math.atan(Math.tan(base / 2) / aspect));
        this.camera.aspect = aspect;
        this.camera.updateProjectionMatrix();
      }
      this.renderer.setViewport(x, y, b.width, b.height);
      this.renderer.setScissor(x, y, b.width, b.height);
      this.renderer.render(this.panes[i].scene, this.camera);
    });
  }

  set(i, obj) {
    const pane = this.panes[i];
    if (pane.obj) pane.scene.remove(pane.obj);
    pane.obj = obj;
    pane.floor.visible = !!obj;
    if (!obj) return;
    pane.scene.add(obj);
    pane.floor.position.y = -obj.userData.halfHeight - 0.01;
  }

  setLoading(on) { if (this.loading) this.loading.hidden = !on; }
}

// Section 02: house before/after, mesh and voxels, six views in one row.
const editRoot = document.getElementById('edit-view');
if (editRoot) {
  new MultiView(editRoot, {
    zoom: false,
    distance: 2.5,
    onStart: async (mv) => {
      mv.setLoading(true);
      await Promise.all(mv.cells.map(async (cell, i) => {
        const voxel = cell.dataset.kind === 'voxglb';
        try { mv.set(i, await getAsset(cell.dataset.src, () => loadGLB(cell.dataset.src, voxel))); }
        catch (e) { console.error(e); cell.querySelector('small').textContent = 'Could not load'; }
      }));
      mv.setLoading(false);
    },
  });
}

// Section 03: stage-1 voxel sets, input image next to its voxels.
const VOXSETS = [
  ['stage1b-voxels', '01_mug', 'Mug'], ['stage1b-voxels', '02_car_bike', 'Car & bike'], ['stage1b-voxels', '03_umbrella', 'Umbrella'],
  ['stage1b-voxels', '04_christmas_tree', 'Christmas tree'], ['stage1b-voxels', '05_chair_bear', 'Chair & bear'],
  ['stage1-voxels', '01_drone_pad', 'Drone pad'], ['stage1-voxels', '02_castle_ruin', 'Castle ruin'], ['stage1-voxels', '03_blacksmith', 'Blacksmith'],
  ['stage1-voxels', '04_truck', 'Truck'], ['stage1-voxels', '05_log_cabin', 'Log cabin'],
].map(([dir, file, name]) => ({ id: `${dir}/${file}`, name, json: `assets/${dir}/voxels/${file}.json`, input: `assets/${dir}/inputs/${file}.jpg` }));

const voxRoot = document.getElementById('vox-view');
if (voxRoot) {
  const list = document.getElementById('vox-list');
  const img = document.getElementById('vox-input'), nameEl = document.getElementById('vox-name'), metaEl = document.getElementById('vox-meta');
  let token = 0;
  const mv = new MultiView(voxRoot, {
    distance: 2.9,
    onStart: () => {
      const q = new URLSearchParams(location.search).get('vox');
      show(VOXSETS.find((it) => it.id.endsWith(q)) || VOXSETS[0]);
    },
  });
  async function show(item) {
    const my = ++token;
    list.querySelectorAll('.viewer-item').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.id === item.id)));
    img.src = item.input; img.alt = `Input image: ${item.name}`;
    nameEl.textContent = item.name;
    metaEl.textContent = '';
    mv.setLoading(true);
    try {
      const obj = await getAsset(item.id, () => loadVoxelJSON(item.json));
      if (my !== token) return;
      mv.set(1, obj);
      metaEl.textContent = `${obj.userData.count.toLocaleString()} voxels · 64³ grid`;
    } catch (e) {
      if (my === token) metaEl.textContent = 'Could not load';
      console.error(e);
    } finally {
      if (my === token) mv.setLoading(false);
    }
  }
  VOXSETS.forEach((it) => {
    const b = document.createElement('button');
    b.className = 'viewer-item viewer-thumb'; b.dataset.id = it.id; b.setAttribute('aria-pressed', 'false');
    b.title = it.name;
    b.innerHTML = `<img src="${it.input}" alt="" loading="lazy"><span>${it.name}</span>`;
    b.addEventListener('click', () => { if (mv.started) show(it); });
    list.appendChild(b);
  });
}
