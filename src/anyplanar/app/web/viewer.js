// 3D view: the build plate, the model coloured by what anyplanar will do to it, and the bent
// print paths of the finished file. Z is up (printer coordinates, millimetres).
import * as THREE from './vendor/three.module.min.js';
import { OrbitControls } from './vendor/OrbitControls.js';

const COLORS = {
  normal: new THREE.Color('#c3cad4'),
  smooth: new THREE.Color('#14a383'),
  polish: new THREE.Color('#f0a22e'),
};
const CLASS_COLORS = [COLORS.normal, COLORS.smooth, COLORS.polish];

function b64(s, Type) {
  const bin = atob(s);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Type(bytes.buffer);
}

export class Viewer {
  constructor(el) {
    this.el = el;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    el.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(32, 1, 1, 5000);
    this.camera.up.set(0, 0, 1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.12;
    this.controls.screenSpacePanning = true;
    this.controls.addEventListener('change', () => this.dirty = true);

    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8a929c, 1.6));
    const key = new THREE.DirectionalLight(0xffffff, 1.5);
    key.position.set(-1, -2, 3);
    this.scene.add(key);
    const rim = new THREE.DirectionalLight(0xffffff, 0.6);
    rim.position.set(2, 3, 1);
    this.scene.add(rim);

    this.plate = new THREE.Group();
    this.scene.add(this.plate);
    this.model = null;
    this.paths = null;
    this.mode = 'model';
    this.center = new THREE.Vector3(128, 128, 0);
    this.radius = 80;
    this.setPlate(256, 256);
    this.frame();

    new ResizeObserver(() => this.resize()).observe(el);
    this.resize();
    const loop = () => {
      requestAnimationFrame(loop);
      if (this.controls.update() || this.dirty) {
        this.dirty = false;
        this.renderer.render(this.scene, this.camera);
      }
    };
    loop();
  }

  resize() {
    const w = this.el.clientWidth || 1, h = this.el.clientHeight || 1;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.dirty = true;
  }

  setPlate(w, h) {
    this.plate.clear();
    const base = new THREE.Mesh(new THREE.PlaneGeometry(w, h),
      new THREE.MeshStandardMaterial({ color: 0x5b636e, roughness: 0.95, metalness: 0 }));
    base.position.set(w / 2, h / 2, -0.05);
    this.plate.add(base);
    const pts = [];
    for (let x = 0; x <= w + 0.01; x += 10) pts.push(x, 0, 0, x, h, 0);
    for (let y = 0; y <= h + 0.01; y += 10) pts.push(0, y, 0, w, y, 0);
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
    this.plate.add(new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0x6d7580 })));
    const edge = new THREE.BufferGeometry();
    edge.setAttribute('position', new THREE.Float32BufferAttribute([0, 0, 0, w, 0, 0, w, 0, 0, w, h, 0, w, h, 0, 0, h, 0, 0, h, 0, 0, 0, 0], 3));
    this.plate.add(new THREE.LineSegments(edge, new THREE.LineBasicMaterial({ color: 0x9aa3ae })));
    // a small marker at the front edge so "front" is obvious
    const tri = new THREE.Mesh(new THREE.CircleGeometry(4, 3),
      new THREE.MeshBasicMaterial({ color: 0x9aa3ae }));
    tri.rotation.z = -Math.PI / 2;
    tri.position.set(w / 2, -8, 0);
    this.plate.add(tri);
    this.dirty = true;
  }

  // positions/indices/classes are base64 (float32 xyz, uint32 triangles, uint8 class per face)
  showModel(data) {
    if (this.model) { this.scene.remove(this.model); this.model.geometry.dispose(); }
    const P = b64(data.positions, Float32Array);
    const I = b64(data.indices, Uint32Array);
    const C = b64(data.classes, Uint8Array);
    const nf = I.length / 3;
    // smooth normals per vertex, but keep sharp CAD edges (crease angle 35 deg)
    const vn = new Float32Array(P.length);
    const fn = new Float32Array(nf * 3);
    const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3();
    for (let f = 0; f < nf; f++) {
      a.fromArray(P, I[3 * f] * 3); b.fromArray(P, I[3 * f + 1] * 3); c.fromArray(P, I[3 * f + 2] * 3);
      b.sub(a); c.sub(a); b.cross(c);
      for (let k = 0; k < 3; k++) { const v = I[3 * f + k] * 3; vn[v] += b.x; vn[v + 1] += b.y; vn[v + 2] += b.z; }
      b.normalize(); fn[3 * f] = b.x; fn[3 * f + 1] = b.y; fn[3 * f + 2] = b.z;
    }
    const pos = new Float32Array(nf * 9), nor = new Float32Array(nf * 9), col = new Float32Array(nf * 9);
    const crease = Math.cos(35 * Math.PI / 180);
    const n = new THREE.Vector3();
    for (let f = 0; f < nf; f++) {
      const color = CLASS_COLORS[C[f]] || COLORS.normal;
      for (let k = 0; k < 3; k++) {
        const v = I[3 * f + k] * 3, o = 9 * f + 3 * k;
        pos[o] = P[v]; pos[o + 1] = P[v + 1]; pos[o + 2] = P[v + 2];
        n.set(vn[v], vn[v + 1], vn[v + 2]).normalize();
        if (n.x * fn[3 * f] + n.y * fn[3 * f + 1] + n.z * fn[3 * f + 2] < crease) n.set(fn[3 * f], fn[3 * f + 1], fn[3 * f + 2]);
        nor[o] = n.x; nor[o + 1] = n.y; nor[o + 2] = n.z;
        col[o] = color.r; col[o + 1] = color.g; col[o + 2] = color.b;
      }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('normal', new THREE.BufferAttribute(nor, 3));
    g.setAttribute('color', new THREE.BufferAttribute(col, 3));
    g.computeBoundingBox();
    this.model = new THREE.Mesh(g, new THREE.MeshStandardMaterial({
      vertexColors: true, roughness: 0.55, metalness: 0.0, transparent: false, opacity: 1,
    }));
    this.scene.add(this.model);
    const bb = g.boundingBox;
    bb.getCenter(this.center);
    this.radius = Math.max(10, bb.getSize(new THREE.Vector3()).length() / 2);
    this.frame();
    this.setMode(this.paths ? this.mode : 'model');
  }

  clearPaths() {
    if (this.paths) { this.scene.remove(this.paths); this.paths.geometry.dispose(); this.paths = null; }
    this.dirty = true;
  }

  // segments: base64 float32 (x0 y0 z0 x1 y1 z1) per segment; layers: base64 uint16 per segment
  showPaths(data) {
    this.clearPaths();
    if (!data.count) return 0;
    const S = b64(data.segments, Float32Array);
    const L = b64(data.layers, Uint16Array);
    const nl = Math.max(1, data.layer_count - 1);
    const col = new Float32Array(S.length);
    const lo = new THREE.Color('#2f6fd6'), mid = new THREE.Color('#14a383'), hi = new THREE.Color('#f0a22e');
    const tmp = new THREE.Color();
    for (let i = 0; i < L.length; i++) {
      const t = L[i] / nl;
      if (t < 0.5) tmp.lerpColors(lo, mid, t * 2); else tmp.lerpColors(mid, hi, (t - 0.5) * 2);
      for (let k = 0; k < 2; k++) { col[6 * i + 3 * k] = tmp.r; col[6 * i + 3 * k + 1] = tmp.g; col[6 * i + 3 * k + 2] = tmp.b; }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(S, 3));
    g.setAttribute('color', new THREE.BufferAttribute(col, 3));
    this.paths = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true }));
    this.pathLayers = L;
    this.layerCount = data.layer_count;
    this.scene.add(this.paths);
    this.setMode('paths');
    return data.layer_count;
  }

  // show print paths up to and including layer index n (0-based, within the bent layers)
  setLayerLimit(n) {
    if (!this.paths) return;
    const L = this.pathLayers;
    let lo = 0, hi = L.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (L[m] <= n) lo = m + 1; else hi = m; }
    this.paths.geometry.setDrawRange(0, lo * 2);
    this.dirty = true;
  }

  setMode(mode) {
    this.mode = mode;
    if (this.model) {
      const m = this.model.material;
      const ghost = mode === 'paths' && this.paths;
      m.transparent = !!ghost;
      m.opacity = ghost ? 0.12 : 1;
      m.depthWrite = !ghost;
      m.needsUpdate = true;
    }
    if (this.paths) this.paths.visible = mode === 'paths';
    this.dirty = true;
  }

  frame() {
    const d = this.radius / Math.sin((this.camera.fov * Math.PI / 180) / 2) * 1.35;
    const dir = new THREE.Vector3(0.5, -1.0, 0.95).normalize();
    this.camera.position.copy(this.center).addScaledVector(dir, d);
    this.camera.near = Math.max(0.5, d / 100);
    this.camera.far = d * 20;
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(this.center);
    this.controls.update();
    this.dirty = true;
  }
}
