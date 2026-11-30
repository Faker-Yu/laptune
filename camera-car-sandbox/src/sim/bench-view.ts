import * as THREE from 'three';

export function buildMotorBench(root: THREE.Group): THREE.Group {
  const material = (color: number, metalness = 0.1) => new THREE.MeshStandardMaterial({ color, roughness: 0.45, metalness });
  const box = (size: [number, number, number], at: [number, number, number], color: number) => {
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size), material(color));
    mesh.position.set(...at); root.add(mesh); return mesh;
  };
  box([0.48, 0.022, 0.4], [0, 0.011, 0], 0x253733);
  box([0.32, 0.007, 0.26], [0, 0.028, 0], 0xbdcfc4);
  box([0.10, 0.09, 0.10], [0, 0.073, -0.02], 0x1a8266);
  const motor = new THREE.Mesh(new THREE.CylinderGeometry(0.069, 0.069, 0.13, 40), material(0x85938e, 0.8));
  motor.rotation.x = Math.PI / 2; motor.position.set(0, 0.15, -0.015); root.add(motor);
  const motorBand = new THREE.Mesh(new THREE.CylinderGeometry(0.071, 0.071, 0.045, 40), material(0x243f35));
  motorBand.rotation.x = Math.PI / 2; motorBand.position.copy(motor.position); root.add(motorBand);
  const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.013, 0.013, 0.12, 24), material(0xc2d0ca, 0.85));
  shaft.rotation.x = Math.PI / 2; shaft.position.set(0, 0.15, 0.11); root.add(shaft);
  const rotor = new THREE.Group(); rotor.position.set(0, 0.15, 0.16);
  const disk = new THREE.Mesh(new THREE.CylinderGeometry(0.079, 0.079, 0.012, 48), material(0x188f73, 0.45));
  disk.rotation.x = Math.PI / 2; rotor.add(disk);
  for (let i = 0; i < 8; i++) {
    const spoke = new THREE.Mesh(new THREE.BoxGeometry(0.006, 0.052, 0.014), material(0xc1e3d4));
    const angle = i * Math.PI / 4;
    spoke.rotation.z = angle; spoke.position.set(-Math.sin(angle) * 0.043, Math.cos(angle) * 0.043, 0.007);
    rotor.add(spoke);
  }
  const marker = new THREE.Mesh(new THREE.BoxGeometry(0.012, 0.027, 0.015), material(0xe29c4a));
  marker.position.set(0, 0.063, 0.01); rotor.add(marker); root.add(rotor);
  box([0.022, 0.037, 0.07], [0.11, 0.145, 0.16], 0xe6a256);
  box([0.085, 0.025, 0.065], [-0.14, 0.045, 0.08], 0x182b22);
  for (let i = 0; i < 4; i++) box([0.004, 0.003, 0.018], [-0.16 + i * 0.01, 0.06, 0.08], 0xbfdbce);
  root.traverse(o => o.layers.set(1));
  return rotor;
}
