'use strict';

const TEAM_PALETTE = {
  red: {name: '红队', color: '#e95157', light: '#ff9b8e'},
  blue: {name: '蓝队', color: '#3777e3', light: '#9cc8ff'},
  green: {name: '绿队', color: '#2b9e68', light: '#a4f3bf'},
  yellow: {name: '黄队', color: '#e3a335', light: '#ffe59c'},
};

const ITEMS = {
  wooden_sword: {name: '木剑', shape: 'sword', color: '#c79b62'},
  iron_sword: {name: '铁剑', shape: 'sword', color: '#d8e4e6'},
  diamond_sword: {name: '钻石剑', shape: 'sword', color: '#58efd1'},
  shears: {name: '剪刀', shape: 'shears', color: '#c8d6d8'},
  axe_1: {name: '一级斧', shape: 'axe', color: '#a2acac'},
  axe_2: {name: '二级斧', shape: 'axe', color: '#a2f0d9'},
  pickaxe_1: {name: '一级镐', shape: 'pickaxe', color: '#a2acac'},
  pickaxe_2: {name: '二级镐', shape: 'pickaxe', color: '#a2f0d9'},
  bow: {name: '弓', shape: 'bow', color: '#ae743f'},
  arrow: {name: '箭', shape: 'arrow', color: '#dbd2b8'},
  golden_apple: {name: '金苹果', shape: 'apple', color: '#edbd43'},
  speed_potion: {name: '速度药水', shape: 'potion', color: '#68bfdc'},
  invisibility_potion: {name: '隐身药水', shape: 'potion', color: '#ab92c9'},
  tnt: {name: 'TNT', shape: 'tnt', color: '#d64b44'},
  iron: {name: '铁锭', shape: 'ingot', color: '#cbd6d8'},
  gold: {name: '金锭', shape: 'ingot', color: '#f3c350'},
  diamond: {name: '钻石', shape: 'crystal', color: '#6ad0e0'},
  emerald: {name: '绿宝石', shape: 'crystal', color: '#53ca83'},
  wool: {name: '羊毛', color: '#d7bfe9'},
  wood: {name: '木板', color: '#b8865a'},
  end_stone: {name: '末地石', color: '#e2d79d'},
};
const ARMOR_COLORS = [null, '#bcc6c8', '#6eacb9'];

const rgb = hex => [1, 3, 5].map(offset => parseInt(hex.slice(offset, offset + 2), 16) / 255);
const tone = (color, value) => color.map(component => Math.min(1, component * value));
const noise = (x, z) => {
  const n = Math.sin(x * 153.71 + z * 225.29 + 19.3) * 43758.5453;
  return n - Math.floor(n);
};

class VoxelMesh {
  vertices = [];

  face(a, b, c, d, color, uv = null) {
    const corners = [a, b, c, d];
    for (const index of [0, 1, 2, 0, 2, 3]) {
      this.vertices.push(...corners[index], ...color, uv?.[index][0] ?? -1, uv?.[index][1] ?? -1);
    }
  }

  box(x, y, z, w, h, d, hex, facing = 0, sides = null) {
    const color = Array.isArray(hex) ? hex : rgb(hex);
    const sin = Math.sin(facing), cos = Math.cos(facing);
    const p = (u, v, a) => [x + u * cos - a * sin, y + v, z + u * sin + a * cos];
    const [a, b, c, e] = [p(-w/2, 0, -d/2), p(w/2, 0, -d/2), p(w/2, 0, d/2), p(-w/2, 0, d/2)];
    const [f, g, j, k] = [a, b, c, e].map(([px, py, pz]) => [px, py + h, pz]);
    this.face(f, k, j, g, tone(color, 1.07));
    if (!sides || sides[0]) this.face(a, b, g, f, tone(color, .76));
    if (!sides || sides[1]) this.face(b, c, j, g, tone(color, .70));
    if (!sides || sides[2]) this.face(c, e, k, j, tone(color, .86));
    if (!sides || sides[3]) this.face(e, a, f, k, tone(color, .93));
  }

  disc(x, y, z, r, color) {
    const center = [x, y, z];
    const fill = rgb(color);
    for (let i = 0; i < 24; i++) {
      const point = a => [x + r * Math.cos(a), y, z + r * Math.sin(a)];
      for (const p of [center, point(i * Math.PI / 12), point((i + 1) * Math.PI / 12)]) {
        this.vertices.push(...p, ...fill, -1, -1);
      }
    }
  }
}

function buildIslandScenery(map) {
  const mesh = new VoxelMesh();
  for (const island of map.terrain.islands) {
    const {min_x: loX, max_x: hiX, min_z: loZ, max_z: hiZ} = island.bounds;
    const w = hiX - loX, d = hiZ - loZ;
    const cx = (loX + hiX) / 2, cz = (loZ + hiZ) / 2;
    const center = island.kind === 'center';
    const team = TEAM_PALETTE[island.team_id];
    // The rock beneath the playable surface gives the islands depth.
    mesh.box(cx, -3.0, cz, w, 2, d, center ? '#7d97a2' : '#7a8873');
    for (let x = loX; x < hiX; x += 2) {
      for (let z = loZ; z < hiZ; z += 2) {
        const corner = (x === loX || x === hiX - 2) && (z === loZ || z === hiZ - 2);
        if (corner) continue;
        const random = noise(x, z);
        mesh.box(x + 1, -4.6 - random * 3.9, z + 1, 1.98, 2.35 + random * 3.9, 1.98,
          tone(rgb(center ? '#8199a1' : '#8f9986'), .83 + random * .36));
      }
    }
    const corners = [[loX + 1.65, loZ + 1.65], [hiX - 1.65, hiZ - 1.65]];
    for (const [x, z] of corners) {
      mesh.box(x, 0, z, .55, 1.62, .55, '#a8825c');
      mesh.box(x, 1.10, z, 2.12, 1.52, 1.92, center ? '#6cb69d' : '#548c56');
      mesh.box(x - .49, 2.08, z + .17, 1.44, 1.04, 1.43, center ? '#8acfad' : '#78aa58');
      mesh.box(x + .59, 1.63, z - .36, 1.13, 1.12, 1.14, '#a1bf67');
    }
    if (team) {
      const side = [[loX + 1.3, hiZ - 1.4], [hiX - 1.35, loZ + 1.45]];
      for (const [x, z] of side) {
        mesh.box(x, 0, z, 1.38, .29, 1.38, '#ddd6b9');
        mesh.box(x, .29, z, .21, 4.23, .21, '#e7e3c9');
        mesh.box(x + .79, 3.12, z, 1.54, 1.15, .17, team.color);
        mesh.box(x + 1.47, 3.12, z, .22, 1.15, .21, team.light);
        mesh.box(x, 4.44, z, .39, .28, .39, '#f9e6ad');
      }
    }
    // The inlaid square identifies the resource island from wide shots.
    if (!team) {
      const material = center ? '#acd3c1' : '#a5bfc1';
      mesh.box(cx, 0, cz, center ? 5.4 : 3.55, .14, center ? 5.4 : 3.55, material);
      mesh.box(cx, .14, cz, center ? 4.2 : 2.6, .19, center ? 4.2 : 2.6, '#e4dfc3');
      mesh.box(cx, .3, cz, 1.22, center ? 1.2 : .79, 1.22, center ? '#37bd91' : '#48b3cf', Math.PI / 4);
      mesh.box(cx, center ? 1.48 : 1.07, cz, .7, .35, .7, center ? '#83ecc1' : '#8de8f8', Math.PI / 4);
    }
  }
  for (const team of map.teams) {
    const {x, z} = team.shop;
    mesh.box(x, 0, z, 1.65, .87, 1.36, '#b58052');
    mesh.box(x, .87, z, 1.79, .21, 1.58, '#e0b888');
    mesh.box(x, 1.09, z - .29, 1.61, .53, .19, TEAM_PALETTE[team.team_id].color);
    mesh.box(team.chest.x, 0, team.chest.z, 1.22, .72, .69, '#b07a4e');
    mesh.box(team.chest.x, .54, team.chest.z, 1.26, .22, .75, '#e1a85d');
    mesh.box(team.chest.x, .3, team.chest.z + .38, .21, .30, .08, '#ffee9a');
  }
  return mesh;
}

const TERRAIN_COLORS = {wool: '#c2a8df', wood: '#bd8b57', end_stone: '#e1d591'};
function buildTerrain(terrain, islands) {
  const mesh = new VoxelMesh();
  for (const [key, kind] of Object.entries(terrain)) {
    const [x, y, z] = key.split(',').map(Number);
    const island = y === -1 && islands.find(({bounds: b}) =>
      x >= b.min_x && x < b.max_x && z >= b.min_z && z < b.max_z);
    const random = noise(x, z);
    let color = rgb(TERRAIN_COLORS[kind] || '#80a85d');
    if (island) {
      const {min_x: loX, max_x: hiX, min_z: loZ, max_z: hiZ} = island.bounds;
      const edge = x === loX || z === loZ || x === hiX - 1 || z === hiZ - 1;
      const dx = Math.abs(x + .5 - (loX + hiX) / 2);
      const dz = Math.abs(z + .5 - (loZ + hiZ) / 2);
      const path = dx < 1.65 || dz < 1.65 || (island.kind === 'center' && dx < 6 && dz < 6);
      color = rgb(edge ? '#9ea88b' : path ? '#cdc6a4' : '#89b260');
    }
    const shade = tone(color, .89 + random * .20);
    const visibleSides = [[x, z-1], [x+1, z], [x, z+1], [x-1, z]]
      .map(([nx, nz]) => !Object.hasOwn(terrain, `${nx},${y},${nz}`));
    mesh.box(x + .5, y, z + .5, 1, 1, 1, shade, 0, visibleSides);
    if (island && !Object.hasOwn(terrain, `${x},0,${z}`) && random > .86) {
      const r = noise(z, x) - .5;
      mesh.box(x + .5 + r * .46, .012, z + .5 - r * .29, .25, .046, .09, tone(shade, 1.13));
    }
  }
  return mesh;
}

function addHeldItem(point, item, [handX, handY, handZ]) {
  if (!item) return;
  const {shape, color = '#afa895'} = ITEMS[item] || {};
  const held = (x, y, z, w, h, d, shade = color) =>
    point(handX - x, handY + y, handZ + z, w, h, d, shade);
  const handle = '#75513a';
  switch (shape) {
    case 'sword':
      held(.03, -.08, .19, .14, .34, .14, handle);
      held(.10, .21, .23, .41, .104, .15, '#5a4b3d');
      for (let segment = 0; segment < 5; segment++) {
        held(.13 + segment * .101, .31 + segment * .145, .25, .218, .160, .13);
      }
      held(.61, 1.02, .25, .13, .14, .102);
      break;
    case 'shears':
      for (const side of [-1, 1]) {
        held(side * .12, -.05, .17, .15, .17, .15, '#75574f');
        held(side * .105, .12, .18, .092, .44, .09);
        held(side * .155, .48, .19, .084, .15, .075);
      }
      held(0, .12, .18, .22, .12, .12, '#839093');
      break;
    case 'axe':
    case 'pickaxe':
      held(0, -.12, .17, .125, .69, .13, handle);
      if (shape === 'axe') {
        held(.075, .38, .17, .29, .24, .13);
        held(.23, .34, .17, .10, .33, .12);
      } else {
        held(0, .51, .17, .54, .13, .13);
        for (const side of [-1, 1]) held(side * .26, .40, .17, .10, .15, .12);
      }
      break;
    case 'bow':
      held(0, -.28, .25, .11, .78, .12);
      for (const side of [-1, 1]) {
        held(0, .09 + side * .40, .18, .10, .12, .23);
        held(0, .09 + side * .46, .04, .10, .12, .14);
      }
      held(0, -.37, -.014, .027, .98, .025, '#ede5d1');
      break;
    case 'arrow':
      held(0, -.27, .18, .065, .68, .07);
      held(0, .41, .18, .14, .12, .10, '#b5cbd1');
      break;
    case 'potion':
      held(0, -.11, .20, .35, .38, .25);
      held(0, .27, .20, .16, .12, .15, '#d6e2e3');
      held(0, .39, .20, .19, .08, .15, '#987358');
      break;
    case 'apple':
      held(0, -.07, .18, .35, .32, .33);
      held(.04, .25, .19, .09, .13, .09, '#907049');
      break;
    case 'ingot':
      held(0, -.04, .21, .37, .19, .24);
      break;
    case 'crystal':
      held(0, -.08, .20, .29, .27, .23);
      held(0, .19, .20, .16, .12, .15);
      break;
    default:
      held(0, -.12, .22, .33, .33, .32);
      if (shape === 'tnt') held(0, -.012, .22, .336, .10, .326, '#e7d3a4');
  }
}

function addAvatar(mesh, skins, id, player, time) {
  const {x, z, facing, breaking, moving} = player;
  const slot = skins.slots.get(id);
  const team = TEAM_PALETTE[player.team_id];
  const armor = ARMOR_COLORS[player.armor_tier];
  const sin = Math.sin(facing), cos = Math.cos(facing);
  const toWorld = (u, y, v) => [x + u * cos - v * sin, y, z + u * sin + v * cos];
  const box = (u, y, v, w, h, d, shade) => mesh.box(...toWorld(u, y, v), w, h, d, shade, facing);
  const swing = moving ? .44 * Math.sin(time * 15) : 0;
  const handPitch = breaking ? -.69 + .24 * Math.sin(time * 18) : swing * .64;
  const shoulder = (4 + slot.width / 2) * SKIN_UNIT;
  const legsTop = .055 + 12 * SKIN_UNIT;
  const shouldersTop = .055 + 24 * SKIN_UNIT;
  const parts = {
    head: {pivot: [0, AVATAR_HEIGHT, 0], pitch: 0},
    body: {pivot: [0, shouldersTop, 0], pitch: 0},
    'right-arm': {pivot: [-shoulder, shouldersTop, 0], pitch: handPitch},
    'left-arm': {pivot: [shoulder, shouldersTop, 0], pitch: -swing * .64},
    'right-leg': {pivot: [-2 * SKIN_UNIT, legsTop, 0], pitch: -swing},
    'left-leg': {pivot: [2 * SKIN_UNIT, legsTop, 0], pitch: swing},
  };
  mesh.disc(x, .028, z, .91, '#536660');
  mesh.disc(x, .038, z, .79, team.color);
  for (const part of SKIN_PARTS) {
    const {pivot, pitch} = parts[part.kind];
    const size = skinPartSize(part, slot.width);
    addSkinPart(mesh, skins, slot, part, size, pivot, pitch, toWorld);
  }
  if (armor) {
    box(0, legsTop + .25, 0, .742, .58, .412, armor);
    box(0, legsTop + .48, .218, .22, .13, .046, '#d0d5cf');
    box(0, legsTop + .27, -.214, .24, .38, .048, armor);
  }
  const wrist = 10.1 * SKIN_UNIT;
  addHeldItem(box, player.held_item, [-shoulder, shouldersTop - wrist * Math.cos(handPitch),
    .04 - wrist * Math.sin(handPitch)]);
}

function makeActorMesh(state, map, moment, skins, hiddenPlayer) {
  const mesh = new VoxelMesh();
  for (const team of map.teams) {
    const id = team.team_id;
    if (state.teams[id].bed_state.status !== 'present') continue;
    const {x, z} = team.bed;
    mesh.box(x + .5, 0, z + .5, 1.35, .23, 1.76, '#775541');
    mesh.box(x + .5, .23, z + .5, 1.27, .36, 1.70, TEAM_PALETTE[id].color);
    mesh.box(x + .5, .59, z + .98, 1.22, .18, .62, '#fff2dc');
    mesh.box(x + .5, .58, z + .06, 1.29, .09, .68, TEAM_PALETTE[id].light);
  }
  for (const [id, player] of Object.entries(state.players)) {
    if (player.kind === 'alive' && id !== hiddenPlayer) addAvatar(mesh, skins, id, player, moment / 20);
  }
  for (const e of Object.values(state.entities)) {
    if (e.kind === 'tnt') {
      mesh.box(e.x, 0, e.z, .94, .9, .94, '#db5752');
      mesh.box(e.x, .26, e.z, .957, .22, .96, '#e9cc9d');
    } else if (e.kind === 'arrow') {
      mesh.box(e.x, .64, e.z, .16, .10, .88, '#ede1c3', e.facing);
    } else {
      mesh.box(e.x, .13, e.z, .34, .14, .34, '#f4dd9e', Math.PI / 4);
    }
  }
  return mesh;
}

function makeFirstPersonHand(player, id, skins, moment, horizontalScale) {
  const mesh = new VoxelMesh();
  const slot = skins.slots.get(id);
  const part = SKIN_PARTS.find(part => part.kind === 'right-arm');
  const swing = player.breaking ? .21 * Math.sin(moment * .9)
    : player.moving ? .055 * Math.sin(moment * .75) : 0;
  const pitch = -1.32 + swing;
  const pivot = [.86 / horizontalScale, -.56, .76];
  const toView = (x, y, z) => [x - (z - pivot[2]) * .27, y, z];
  addSkinPart(mesh, skins, slot, part, skinPartSize(part, slot.width), pivot, pitch, toView);
  const box = (x, y, z, w, h, d, shade) => mesh.box(...toView(x, y, z), w, h, d, shade, .24);
  const wrist = 10.1 * SKIN_UNIT;
  addHeldItem(box, player.held_item, [pivot[0], pivot[1] - wrist * Math.cos(pitch),
    pivot[2] - wrist * Math.sin(pitch)]);
  return mesh;
}

function initVoxelScene(arena, sky, overlays, map, players) {
  const gl = arena.getContext('webgl', {alpha: true, antialias: true});
  if (!gl) return null;
  const ctx = overlays.getContext('2d');
  const backdrop = sky.getContext('2d');
  const program = gl.createProgram();
  const sources = {
    [gl.VERTEX_SHADER]: `attribute vec3 aPosition;
      attribute vec3 aColor;
      attribute vec2 aUv;
      uniform vec4 uAxes;
      uniform vec2 uCenter;
      uniform vec2 uScale;
      uniform vec2 uElevation;
      uniform float uLift;
      uniform bool uPerspective;
      varying vec3 vColor;
      varying mediump vec2 vUv;
      void main() {
        vec2 rel = aPosition.xz - uCenter;
        float x = dot(rel, uAxes.xy);
        float depth = dot(rel, uAxes.zw);
        float y = aPosition.y - uLift;
        if (uPerspective) {
          float forward = depth * uElevation.y - y * uElevation.x;
          float up = y * uElevation.y + depth * uElevation.x;
          const float near = 0.045;
          const float far = 160.0;
          gl_Position = vec4(x * uScale.x, up * uScale.y,
            ((far + near) * forward - 2.0 * far * near) / (far - near), forward);
        } else {
          float elevation = y * uElevation.y - depth * uElevation.x;
          gl_Position = vec4(x * uScale.x, elevation * uScale.y,
            -(depth * uElevation.y + aPosition.y * uElevation.x) / 175.0, 1.0);
        }
        vColor = aColor;
        vUv = aUv;
      }`,
    [gl.FRAGMENT_SHADER]: `precision mediump float;
      varying vec3 vColor;
      varying mediump vec2 vUv;
      uniform sampler2D uSkins;
      void main() {
        vec4 texel = vUv.x < 0.0 ? vec4(1.0) : texture2D(uSkins, vUv);
        if (texel.a < 0.5) discard;
        gl_FragColor = vec4(vColor * texel.rgb, 1.0);
      }`,
  };
  for (const [type, source] of Object.entries(sources)) {
    const shader = gl.createShader(Number(type));
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
  gl.useProgram(program);
  gl.enable(gl.DEPTH_TEST);
  gl.clearColor(0, 0, 0, 0);
  const position = gl.getAttribLocation(program, 'aPosition');
  const color = gl.getAttribLocation(program, 'aColor');
  const uv = gl.getAttribLocation(program, 'aUv');
  gl.uniform1i(gl.getUniformLocation(program, 'uSkins'), 0);
  const skins = new PlayerSkins(gl, players);
  const uniform = Object.fromEntries(['Axes', 'Center', 'Scale', 'Elevation', 'Lift', 'Perspective']
    .map(name => [name, gl.getUniformLocation(program, `u${name}`)]));
  const buffers = [gl.createBuffer(), gl.createBuffer(), gl.createBuffer()];
  let w = 0, h = 0, ratio = 1, terrain = null;
  const counts = [0, 0, 0];

  function upload(slot, mesh, usage) {
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[slot]);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(mesh.vertices), usage);
    counts[slot] = mesh.vertices.length / 8;
  }
  upload(0, buildIslandScenery(map), gl.STATIC_DRAW);

  function paintSky() {
    backdrop.clearRect(0, 0, w, h);
    const haze = backdrop.createLinearGradient(0, 0, w, h);
    haze.addColorStop(0, '#82b3cf');
    haze.addColorStop(.45, '#9ccdd1');
    haze.addColorStop(1, '#416e8e');
    backdrop.fillStyle = haze;
    backdrop.fillRect(0, 0, w, h);
    const glow = backdrop.createRadialGradient(w * .4, h * .07, 0, w * .4, h * .07, w * .66);
    glow.addColorStop(0, '#fff9d9c7');
    glow.addColorStop(.7, '#c4e5d92a');
    glow.addColorStop(1, '#82adbe00');
    backdrop.fillStyle = glow;
    backdrop.fillRect(0, 0, w, h);
    const bands = [[.08,.16,.13],[-.01,.62,.17],[.18,.86,.20],[.77,.07,.17],
      [.96,.38,.14],[.87,.78,.19],[.58,.96,.20],[.38,-.05,.15]];
    for (const [index, [x, y, size]] of bands.entries()) {
      const sizePx = w * size;
      for (let i = 0; i < 15; i++) {
        const a = noise(index, i), b = noise(i * 2, index);
        const px = x * w + (a - .5) * sizePx * 1.35;
        const py = y * h + (b - .5) * sizePx * .36;
        const rx = sizePx * (.18 + b * .28), ry = rx * .43;
        backdrop.save();
        backdrop.translate(px, py);
        backdrop.scale(1, ry / rx);
        const puff = backdrop.createRadialGradient(-rx * .15, -rx * .24, 0, 0, 0, rx);
        puff.addColorStop(0, '#f7ffff78');
        puff.addColorStop(.55, '#ecfafa50');
        puff.addColorStop(1, '#d2edf200');
        backdrop.fillStyle = puff;
        backdrop.fillRect(-rx, -rx, rx * 2, rx * 2);
        backdrop.restore();
      }
    }
  }

  function resize() {
    const nextW = arena.clientWidth, nextH = arena.clientHeight;
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (nextW === w && nextH === h && arena.width === Math.round(w * ratio)) return;
    w = nextW;
    h = nextH;
    for (const canvas of [arena, sky, overlays]) {
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
    }
    backdrop.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    gl.viewport(0, 0, arena.width, arena.height);
    paintSky();
  }

  function label(text, x, y, accent, large = false) {
    ctx.font = `700 ${large ? 13 : w < 500 ? 9 : 11}px system-ui, sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const width = ctx.measureText(text).width + (large ? 19 : 12);
    const height = large ? 25 : 18;
    ctx.fillStyle = '#1a231df5';
    ctx.fillRect(x - width/2, y - height/2, width, height);
    ctx.fillStyle = accent;
    ctx.fillText(text, x, y);
  }

  function setProjection(axes, scale, tilt, x, z, lift, perspective) {
    gl.uniform4fv(uniform.Axes, axes);
    gl.uniform2fv(uniform.Scale, scale);
    gl.uniform2fv(uniform.Elevation, tilt);
    gl.uniform2f(uniform.Center, x, z);
    gl.uniform1f(uniform.Lift, lift);
    gl.uniform1i(uniform.Perspective, perspective);
  }

  function drawMesh(slot) {
    gl.bindBuffer(gl.ARRAY_BUFFER, buffers[slot]);
    gl.vertexAttribPointer(position, 3, gl.FLOAT, false, 32, 0);
    gl.vertexAttribPointer(color, 3, gl.FLOAT, false, 32, 12);
    gl.vertexAttribPointer(uv, 2, gl.FLOAT, false, 32, 24);
    gl.enableVertexAttribArray(position);
    gl.enableVertexAttribArray(color);
    gl.enableVertexAttribArray(uv);
    gl.drawArrays(gl.TRIANGLES, 0, counts[slot]);
  }

  function draw(state, camera, moment, focus, viewedPlayer) {
    resize();
    if (!w || !h) return;
    const {x: centerX, z: centerZ, lift, firstPerson} = camera;
    const perspective = firstPerson && perspectiveProjection(camera.yaw, camera.elevation, w, h);
    const orthographic = perspective ? null : cameraProjection(camera, w, h);
    if (perspective) {
      setProjection(perspective.axes, perspective.scale, perspective.tilt, centerX, centerZ, lift, true);
    } else {
      const {axes, sin, cos, scale, stretch} = orthographic;
      setProjection(axes, [scale * stretch * 2 / w, scale * 2 / h], [sin, cos], centerX, centerZ, lift, false);
    }
    if (state.terrain !== terrain) {
      terrain = state.terrain;
      upload(1, buildTerrain(terrain, map.terrain.islands), gl.DYNAMIC_DRAW);
    }
    upload(2, makeActorMesh(state, map, moment, skins, firstPerson), gl.DYNAMIC_DRAW);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    buffers.forEach((_, slot) => drawMesh(slot));
    ctx.clearRect(0, 0, w, h);
    if (perspective) {
      const player = state.players[firstPerson];
      if (player.kind === 'alive') {
        // Draw the hand in view space so nearby terrain cannot cut through it.
        gl.clear(gl.DEPTH_BUFFER_BIT);
        setProjection([1, 0, 0, 1], perspective.scale, [0, 1], 0, 0, 0, true);
        upload(2, makeFirstPersonHand(player, firstPerson, skins, moment, perspective.scale[0]), gl.DYNAMIC_DRAW);
        drawMesh(2);
      }
      return;
    }
    const {axes, sin, cos, scale, stretch} = orthographic;
    const project = (x, y, z) => {
      const dx = x - camera.x, dz = z - camera.z;
      return [w/2 + (axes[0] * dx + axes[1] * dz) * scale * stretch,
        h/2 + ((axes[2] * dx + axes[3] * dz) * sin - (y - camera.lift) * cos) * scale];
    };
    const detail = camera.zoom > 1.8;
    for (const team of map.teams) {
      if (detail) continue;
      const [x, y] = project(team.spawn.x, .3, team.spawn.z);
      const palette = TEAM_PALETTE[team.team_id];
      label(palette.name, x, y + (w < 500 ? 12 : 18), palette.light);
    }
    const groups = new Map();
    for (const [id, player] of Object.entries(state.players)) {
      if (player.kind !== 'alive' || (!detail && id !== viewedPlayer)) continue;
      const [x, y] = project(player.x, AVATAR_HEIGHT + .1, player.z);
      if (x < 36 || y < 29 || x > w - 36 || y > h) continue;
      const key = `${player.team_id}:${player.x.toFixed(3)},${player.z.toFixed(3)}`;
      const group = groups.get(key) || {x, y, team: TEAM_PALETTE[player.team_id], players: []};
      group.players.push(id);
      groups.set(key, group);
    }
    for (const {x, y, team, players} of groups.values()) {
      const selected = players.includes(viewedPlayer);
      const text = `${selected ? `${team.name} / ` : ''}${players.join(' / ')}`;
      label(text, x, y - (selected && detail ? 15 : 10), team.light, selected && detail);
    }
    if (!focus || camera.zoom < 1.2) return;
    const {bed, eventTick} = focus;
    const [x, y] = project(bed.x + .5, .25, bed.z + .5);
    const dt = moment - eventTick;
    if (dt < 0) {
      ctx.strokeStyle = '#ffeed2';
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.ellipse(x, y, scale * 1.28, scale * .64, 0, 0, Math.PI * 2);
      ctx.stroke();
    } else {
      const drift = Math.min(1, dt / 6);
      ctx.save();
      ctx.globalAlpha = 1 - .64 * drift;
      ctx.strokeStyle = '#fff1aa';
      ctx.lineWidth = 2;
      ctx.shadowColor = '#fff5b0';
      ctx.shadowBlur = 12;
      ctx.beginPath();
      ctx.ellipse(x, y, scale * (1.4 + drift * 2.0), scale * (.75 + drift), 0, 0, Math.PI * 2);
      ctx.stroke();
      for (let i = 0; i < 14; i++) {
        const direction = i * Math.PI * 2 / 14;
        const radius = scale * (.35 + drift * 2) * (.66 + noise(i, 5));
        const px = x + Math.cos(direction) * radius;
        const py = y + Math.sin(direction) * radius * .55 - scale * (.2 + drift) * noise(i, 7);
        ctx.fillStyle = i % 3 === 0 ? '#fff8d6' : TEAM_PALETTE[focus.team].light;
        const side = Math.max(2, scale * (.1 + noise(i, 1) * .10));
        ctx.fillRect(px, py, side, side);
      }
      ctx.restore();
    }
  }
  return {draw, skins};
}
