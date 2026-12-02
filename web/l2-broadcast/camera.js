'use strict';

const DEFAULT_YAW = .415;
const DEFAULT_ELEVATION = .57;

function cameraProjection(camera, width, height) {
  const yaw = camera.yaw ?? DEFAULT_YAW;
  const elevation = camera.elevation ?? DEFAULT_ELEVATION;
  return {
    axes: [Math.cos(yaw), -Math.sin(yaw), Math.sin(yaw), Math.cos(yaw)],
    sin: Math.sin(elevation), cos: Math.cos(elevation),
    scale: Math.min((width - 24) / 114, (height - (width < 500 ? 36 : 60)) / 61) * camera.zoom,
    stretch: width > 620 ? 1.10 : 1,
  };
}

function perspectiveProjection(yaw, elevation, width, height) {
  const sin = Math.sin(yaw), cos = Math.cos(yaw);
  const focal = 1 / Math.tan(34 * Math.PI / 180);
  return {axes: [-cos, sin, sin, cos], scale: [focal * height / width, focal],
    tilt: [Math.sin(elevation), Math.cos(elevation)]};
}

function cameraOffset(camera, frame, dx, dy) {
  const {axes, sin, scale, stretch} = cameraProjection(camera, frame.width, frame.height);
  if (scale <= 0) return {x: 0, z: 0};
  const right = dx / (scale * stretch), depth = dy / (scale * sin);
  return {x: axes[0] * right + axes[2] * depth, z: axes[1] * right + axes[3] * depth};
}

function panCamera(camera, frame, dx, dy) {
  const offset = cameraOffset(camera, frame, dx, dy);
  return {...camera, x: camera.x - offset.x, z: camera.z - offset.z};
}

function orbitCamera(camera, dx, dy) {
  const yaw = (camera.yaw ?? DEFAULT_YAW) - dx * .009;
  const elevation = (camera.elevation ?? DEFAULT_ELEVATION) - dy * .007;
  return {...camera, yaw: Math.atan2(Math.sin(yaw), Math.cos(yaw)),
    elevation: Math.max(.20, Math.min(1.535, elevation))};
}

function zoomCamera(camera, frame, factor, point = null) {
  const zoom = Math.max(.40, Math.min(11, camera.zoom * factor));
  const next = {...camera, zoom};
  if (!point || zoom === camera.zoom) return next;
  const dx = point.x - frame.left - frame.width / 2;
  const dy = point.y - frame.top - frame.height / 2;
  const before = cameraOffset(camera, frame, dx, dy);
  const after = cameraOffset(next, frame, dx, dy);
  return {...next, x: camera.x + before.x - after.x, z: camera.z + before.z - after.z};
}

function bindCameraGestures(stage, readView, updateCamera) {
  const pointers = new Map();
  const keyboard = {ArrowLeft: [28, 0], ArrowRight: [-28, 0], ArrowUp: [0, 28], ArrowDown: [0, -28]};
  const pointer = event => ({x: event.clientX, y: event.clientY});
  const midpoint = ([a, b]) => ({x: (a.x + b.x) / 2, y: (a.y + b.y) / 2});
  const distance = ([a, b]) => Math.max(1, Math.hypot(a.x - b.x, a.y - b.y));
  const perform = change => {
    const view = readView();
    if (view) updateCamera(change(view, stage.getBoundingClientRect()));
  };
  stage.addEventListener('pointerdown', event => {
    if (!readView() || event.button > 2 || pointers.size >= 2) return;
    pointers.set(event.pointerId, {...pointer(event), orbit: event.button !== 0});
    stage.setPointerCapture(event.pointerId);
    stage.focus({preventScroll: true});
    stage.classList.add('dragging');
    event.preventDefault();
  });
  stage.addEventListener('pointermove', event => {
    const previous = pointers.get(event.pointerId);
    if (!previous) return;
    const oldPair = [...pointers.values()];
    const current = {...pointer(event), orbit: previous.orbit};
    pointers.set(event.pointerId, current);
    const dx = current.x - previous.x, dy = current.y - previous.y;
    perform(({camera, locked, rotation}, frame) => {
      if (pointers.size === 2) {
        const pair = [...pointers.values()];
        const oldCenter = midpoint(oldPair), center = midpoint(pair);
        const panned = locked ? camera : panCamera(camera, frame, center.x - oldCenter.x, center.y - oldCenter.y);
        return zoomCamera(panned, frame, distance(pair) / distance(oldPair), locked ? null : center);
      }
      return locked || rotation || previous.orbit || event.shiftKey
        ? orbitCamera(camera, dx, dy) : panCamera(camera, frame, dx, dy);
    });
  });
  for (const eventName of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    stage.addEventListener(eventName, event => {
      pointers.delete(event.pointerId);
      if (!pointers.size) stage.classList.remove('dragging');
    });
  }
  stage.addEventListener('wheel', event => {
    if (!readView() || !event.deltaY) return;
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? stage.clientHeight : 1;
    perform(({camera, locked}, frame) => zoomCamera(camera, frame, Math.exp(-event.deltaY * unit * .002),
      locked ? null : pointer(event)));
  }, {passive: false});
  stage.addEventListener('contextmenu', event => {
    if (readView()) event.preventDefault();
  });
  stage.addEventListener('keydown', event => {
    if (!readView()) return;
    const step = keyboard[event.key];
    const factor = event.key === '+' || event.key === '=' ? 1.2 : event.key === '-' ? 1 / 1.2 : null;
    if (!step && factor === null) return;
    event.preventDefault();
    perform(({camera, locked, rotation}, frame) => {
      if (factor !== null) return zoomCamera(camera, frame, factor);
      const [dx, dy] = step;
      return locked || rotation || event.shiftKey ? orbitCamera(camera, dx, dy) : panCamera(camera, frame, dx, dy);
    });
  });
}
