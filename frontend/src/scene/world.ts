// Renderer, caméra, contrôles, ciel, soleil et lumières d'ambiance.
import {
  ACESFilmicToneMapping, BackSide, BufferAttribute, BufferGeometry, Color, DirectionalLight, Fog,
  HemisphereLight, Mesh, PCFShadowMap, PerspectiveCamera, Points, PointsMaterial, Scene,
  ShaderMaterial, SphereGeometry, SRGBColorSpace, Vector3, WebGLRenderer, AdditiveBlending,
} from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import type { Ambience } from "../daylight";

const SKY_VERT = /* glsl */ `
varying vec3 vDir;
void main() {
  vDir = normalize(position);
  vec4 p = modelViewMatrix * vec4(position, 1.0);
  gl_Position = projectionMatrix * p;
  gl_Position.z = gl_Position.w;
}`;
const SKY_FRAG = /* glsl */ `
uniform vec3 zenith; uniform vec3 horizon; uniform vec3 sunColor; uniform vec3 sunDir;
uniform float sunSize; uniform float haze;
varying vec3 vDir;
void main() {
  vec3 d = normalize(vDir);
  float up = max(d.y, 0.0);
  vec3 col = mix(horizon, zenith, pow(up, 0.55));
  if (d.y < 0.0) col = mix(horizon, horizon * 0.55, min(1.0, -d.y * 6.0));
  float s = max(dot(d, normalize(sunDir)), 0.0);
  col += sunColor * haze * pow(s, 18.0) * 0.35;            // diffusion autour du soleil bas
  col = mix(col, sunColor * 1.6, smoothstep(sunSize, sunSize + 0.0009, s));
  gl_FragColor = vec4(col, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}`;

export class World {
  readonly renderer: WebGLRenderer;
  readonly labels: CSS2DRenderer;
  readonly scene = new Scene();
  readonly camera: PerspectiveCamera;
  readonly controls: OrbitControls;
  readonly sun = new DirectionalLight(0xffffff, 3);
  readonly hemi = new HemisphereLight(0xffffff, 0x444444, 1);
  private sky: Mesh<SphereGeometry, ShaderMaterial>;
  private stars: Points<BufferGeometry, PointsMaterial>;
  private focusTarget: Vector3 | null = null;
  private arrows = new Set<string>();
  private lastFrame = performance.now();

  constructor(private host: HTMLElement) {
    this.renderer = new WebGLRenderer({ antialias: true, powerPreference: "high-performance", logarithmicDepthBuffer: true })   // pas de z-fighting entre couches du sol;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.toneMapping = ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.0;
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = PCFShadowMap;
    host.appendChild(this.renderer.domElement);

    this.labels = new CSS2DRenderer();
    this.labels.domElement.className = "labels-layer";
    host.appendChild(this.labels.domElement);

    this.camera = new PerspectiveCamera(42, 1, 1, 12000);
    this.camera.position.set(220, 210, -560);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.target.set(0, 0, -10);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI * 0.47;
    this.controls.minDistance = 12;
    this.controls.maxDistance = 2600;
    this.controls.addEventListener("start", () => { this.focusTarget = null; });

    this.scene.fog = new Fog(0xc3d3df, 900, 5200);

    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(4096, 4096);
    const c = this.sun.shadow.camera;
    c.left = -560; c.right = 560; c.top = 420; c.bottom = -420; c.near = 10; c.far = 2200;
    this.sun.shadow.bias = -0.0004;
    this.sun.shadow.normalBias = 0.6;
    this.scene.add(this.sun, this.sun.target, this.hemi);

    this.sky = new Mesh(
      new SphereGeometry(6000, 32, 16),
      new ShaderMaterial({
        vertexShader: SKY_VERT, fragmentShader: SKY_FRAG, side: BackSide, depthWrite: false, fog: false,
        uniforms: {
          zenith: { value: new Color() }, horizon: { value: new Color() }, sunColor: { value: new Color() },
          sunDir: { value: new Vector3(0, 1, 0) }, sunSize: { value: 0.9993 }, haze: { value: 0 },
        },
      }),
    );
    this.sky.renderOrder = -1;
    this.scene.add(this.sky);

    // étoiles : position fixe sur la voûte, visibles la nuit seulement
    const n = 1400, pos = new Float32Array(n * 3);
    let seed = 11;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (let i = 0; i < n; i++) {
      const u = rnd() * Math.PI * 2, v = 0.06 + rnd() * 0.94;
      const r = 5600, el = Math.asin(v);
      pos.set([r * Math.cos(el) * Math.cos(u), r * Math.sin(el), r * Math.cos(el) * Math.sin(u)], i * 3);
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(pos, 3));
    this.stars = new Points(g, new PointsMaterial({ color: 0xdfe6f2, size: 2.2, sizeAttenuation: false, transparent: true, opacity: 0, fog: false, depthWrite: false, blending: AdditiveBlending }));
    this.scene.add(this.stars);

    // flèches du clavier : déplacement de la caméra au sol (Maj = plus vite)
    const ARROWS = ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"];
    window.addEventListener("keydown", (e) => {
      if (!ARROWS.includes(e.key) || (e.target instanceof Element && e.target.closest("input, select, textarea")) || document.querySelector(".help:not([hidden]), .sched:not([hidden])")) return;
      e.preventDefault();
      this.arrows.add(e.key);
      if (e.shiftKey) this.arrows.add("Shift"); else this.arrows.delete("Shift");
    });
    window.addEventListener("keyup", (e) => { this.arrows.delete(e.key); if (e.key === "Shift") this.arrows.delete("Shift"); });
    window.addEventListener("blur", () => this.arrows.clear());

    new ResizeObserver(() => this.resize()).observe(host);
    this.resize();
  }

  resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight;
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
    this.camera.aspect = w / Math.max(1, h);
    this.camera.updateProjectionMatrix();
  }

  applyAmbience(a: Ambience) {
    const el = (a.sunElevation * Math.PI) / 180, az = (a.sunAzimuth * Math.PI) / 180;
    // direction en coordonnées simulation (x est, y nord) puis three (x, haut, -y)
    const dir = new Vector3(Math.cos(el) * Math.sin(az), Math.sin(el), -Math.cos(el) * Math.cos(az));
    this.sun.position.copy(dir).multiplyScalar(1100).add(new Vector3(0, 0, -100));
    this.sun.target.position.set(0, 0, -100);
    this.sun.color.copy(a.sun);
    this.sun.intensity = a.sunIntensity;
    this.hemi.color.copy(a.hemiSky);
    this.hemi.groundColor.copy(a.hemiGround);
    this.hemi.intensity = a.hemiIntensity;
    const u = this.sky.material.uniforms;
    u.zenith.value.copy(a.zenith);
    u.horizon.value.copy(a.horizon);
    u.sunColor.value.copy(a.sun);
    u.sunDir.value.copy(dir);
    u.sunSize.value = a.lights > 0.9 ? 0.99985 : 0.9993;   // la lune est plus petite que le soleil
    u.haze.value = Math.max(0, 1 - a.sunElevation / 25) * (1 - a.lights * 0.8);
    (this.scene.fog as Fog).color.copy(a.fog);
    this.stars.material.opacity = a.stars;
    this.stars.visible = a.stars > 0.01;
    this.renderer.toneMappingExposure = 1.0 + a.lights * 0.25;
  }

  focus(p: Vector3) { this.focusTarget = p.clone(); }

  /** Caméra attachée à un objet : la cible suit l'objet, la caméra garde son décalage. */
  follow: (() => Vector3 | null) | null = null;

  /** Déplacement au clavier : avant/arrière dans l'axe de la caméra projeté au sol, gauche/droite latéral. */
  private moveWithArrows(dt: number) {
    const a = this.arrows;
    const fwd = (a.has("ArrowUp") ? 1 : 0) - (a.has("ArrowDown") ? 1 : 0);
    const side = (a.has("ArrowRight") ? 1 : 0) - (a.has("ArrowLeft") ? 1 : 0);
    if (!fwd && !side) return;
    const dir = new Vector3().subVectors(this.controls.target, this.camera.position).setY(0);
    if (dir.lengthSq() < 1e-6) return;
    dir.normalize();
    const right = new Vector3(-dir.z, 0, dir.x);
    const dist = this.camera.position.distanceTo(this.controls.target);
    const speed = Math.max(40, dist * 0.9) * (a.has("Shift") ? 3 : 1);
    const d = dir.multiplyScalar(fwd).add(right.multiplyScalar(side)).normalize().multiplyScalar(speed * dt);
    this.focusTarget = null;
    this.follow = null;
    this.controls.target.add(d);
    this.camera.position.add(d);
  }

  render() {
    const now = performance.now();
    this.moveWithArrows(Math.min(0.1, (now - this.lastFrame) / 1000));
    this.lastFrame = now;
    if (this.follow) {
      const p = this.follow();
      if (p) { const d = p.clone().sub(this.controls.target).multiplyScalar(0.15); this.controls.target.add(d); this.camera.position.add(d); }
    } else if (this.focusTarget) {
      const t = this.controls.target;
      const d = this.focusTarget.clone().sub(t).multiplyScalar(0.08);
      t.add(d);
      this.camera.position.add(d);
      if (d.lengthSq() < 0.0004) this.focusTarget = null;
    }
    this.controls.update();
    this.sky.position.copy(this.camera.position);
    this.stars.position.copy(this.camera.position);
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
  }

  setView(name: "overview" | "stands" | "runway") {
    const views = {
      overview: { pos: [220, 210, -560], target: [0, 0, -10] },
      stands: { pos: [-60, 55, -150], target: [-40, 4, 0] },
      runway: { pos: [-900, 50, -420], target: [-300, 0, -320] },
    } as const;
    const v = views[name];
    this.focusTarget = null;
    this.follow = null;
    this.camera.position.set(v.pos[0], v.pos[1], v.pos[2]);
    this.controls.target.set(v.target[0], v.target[1], v.target[2]);
  }
}
