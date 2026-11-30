// Fusion des pièces statiques d'un objet par matériau : un véhicule de 25 pièces devient 5 ou 6
// appels de dessin. Les pièces animées (roues, nacelle, tuyau, feux) restent séparées.
import { Group, Mesh, type Material, type Object3D } from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

/** Remonte les maillages des sous-groupes (non conservés) au niveau de root, transformations comprises. */
export function flatten(root: Group, keep: (o: Object3D) => boolean = () => false) {
  root.updateMatrixWorld(true);
  const inv = root.matrixWorld.clone().invert();
  for (const c of [...root.children]) {
    if (!(c instanceof Group) || keep(c)) continue;
    const meshes: Mesh[] = [];
    c.traverse((o) => { if (o instanceof Mesh) meshes.push(o); });
    for (const m of meshes) {
      const g = m.geometry.clone().applyMatrix4(inv.clone().multiply(m.matrixWorld));
      const nm = new Mesh(g, m.material);
      nm.castShadow = m.castShadow;
      root.add(nm);
    }
    root.remove(c);
  }
}

export function mergeChildren(root: Group, keep: (o: Object3D) => boolean = () => false): Map<Material, Mesh> {
  const byMat = new Map<Material, Mesh[]>();
  for (const c of [...root.children]) {
    if (!(c instanceof Mesh) || keep(c) || Array.isArray(c.material)) continue;
    if (!byMat.has(c.material)) byMat.set(c.material, []);
    byMat.get(c.material)!.push(c);
  }
  const out = new Map<Material, Mesh>();
  for (const [m, meshes] of byMat) {
    if (meshes.length < 2) { out.set(m, meshes[0]); continue; }
    const geos = meshes.map((x) => {
      x.updateMatrix();
      const g = x.geometry.index ? x.geometry.clone() : x.geometry.clone();
      return g.applyMatrix4(x.matrix);
    });
    // toutes les géométries doivent avoir les mêmes attributs (indexées ou non)
    const indexed = geos.every((g) => g.index), plain = geos.every((g) => !g.index);
    const merged = mergeGeometries(indexed || plain ? geos : geos.map((g) => (g.index ? g.toNonIndexed() : g)));
    if (!merged) { out.set(m, meshes[0]); continue; }
    const mesh = new Mesh(merged, m);
    mesh.castShadow = meshes.some((x) => x.castShadow);
    mesh.receiveShadow = true;
    for (const x of meshes) root.remove(x);
    root.add(mesh);
    out.set(m, mesh);
  }
  return out;
}
