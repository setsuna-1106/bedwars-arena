'use strict';

const SKIN_UNIT = .085;
const AVATAR_HEIGHT = 32 * SKIN_UNIT + .055;
const SKIN_PARTS = [
  {kind: 'head', size: [8, 8, 8], base: [0, 0], outer: [32, 0]},
  {kind: 'body', size: [8, 12, 4], base: [16, 16], outer: [16, 32]},
  {kind: 'right-arm', size: [4, 12, 4], base: [40, 16], outer: [40, 32]},
  {kind: 'left-arm', size: [4, 12, 4], base: [32, 48], outer: [48, 48]},
  {kind: 'right-leg', size: [4, 12, 4], base: [0, 16], outer: [0, 32]},
  {kind: 'left-leg', size: [4, 12, 4], base: [16, 48], outer: [0, 48]},
];
const SKIN_PALETTES = [
  {skin: '#cb977e', hair: '#5c392d', trousers: '#333e55', eye: '#273b38'},
  {skin: '#9f6952', hair: '#28252e', trousers: '#3c465c', eye: '#3b282b'},
  {skin: '#e6b984', hair: '#795738', trousers: '#344b48', eye: '#2e514b'},
  {skin: '#825343', hair: '#2f2327', trousers: '#465049', eye: '#30252b'},
  {skin: '#edc4a4', hair: '#5d3c45', trousers: '#45465b', eye: '#344f4f'},
  {skin: '#b88264', hair: '#4e3531', trousers: '#354753', eye: '#28353b'},
];

function skinFaces([x, y], [width, height, depth]) {
  return {
    top: [x + depth, y, width, depth],
    bottom: [x + depth + width, y, width, depth],
    right: [x, y + depth, depth, height],
    front: [x + depth, y + depth, width, height],
    left: [x + depth + width, y + depth, depth, height],
    back: [x + depth * 2 + width, y + depth, width, height],
  };
}

function skinPartSize(part, armWidth) {
  return part.kind.endsWith('arm') ? [armWidth, ...part.size.slice(1)] : part.size;
}

function paintBuiltinSkin(context, slot, id) {
  const seed = [...id].reduce((hash, char) => (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0, 0);
  const colors = SKIN_PALETTES[seed % SKIN_PALETTES.length];
  const shirt = slot.width === 4 ? '#7c828a' : '#a18f79';
  const trim = slot.width === 4 ? '#aab4bb' : '#c9bea6';
  const brush = (face, x, y, w, h, color) => {
    context.fillStyle = color;
    context.fillRect(slot.x + face[0] + x, slot.y + face[1] + y, w, h);
  };
  for (const part of SKIN_PARTS) {
    const head = part.kind === 'head';
    const leg = part.kind.endsWith('leg');
    const arm = part.kind.endsWith('arm');
    const base = head ? colors.skin : leg ? colors.trousers : shirt;
    for (const [name, face] of Object.entries(skinFaces(part.base, skinPartSize(part, slot.width)))) {
      const [, , width, height] = face;
      brush(face, 0, 0, width, height, base);
      for (let y = 0; y < height; y++) {
        for (let x = 0; x < width; x++) {
          const variation = noise(face[0] * 64 + x + seed % 257, face[1] * 64 + y);
          if (variation < .18) brush(face, x, y, 1, 1, '#141e3215');
          if (variation > .88) brush(face, x, y, 1, 1, '#fff4db23');
        }
      }
      if (head && name !== 'bottom') {
        brush(face, 0, 0, 8, name === 'top' ? 8 : name === 'back' ? 6 : 2, colors.hair);
        if (name === 'front') {
          brush(face, seed % 2 ? 0 : 6, 2, 2, 1, colors.hair);
          brush(face, 1, 4, 2, 1, '#fff1dc');
          brush(face, 5, 4, 2, 1, '#fff1dc');
          brush(face, 2, 4, 1, 1, colors.eye);
          brush(face, 5, 4, 1, 1, colors.eye);
          brush(face, 0, 5, 1, 1, '#7a493333');
          brush(face, 7, 5, 1, 1, '#7a493333');
          brush(face, 3, 6, 2, 1, '#724639');
        } else if (name === 'right' || name === 'left') {
          brush(face, name === 'right' ? 0 : 6, 2, 2, 3, colors.hair);
        }
      } else if (arm && height === 12) {
        brush(face, 0, 2, width, 2, trim);
        brush(face, 0, 9, width, 3, colors.skin);
      } else if (leg && height === 12) {
        brush(face, 0, 8, width, 4, '#242e36');
        brush(face, 0, 9, width, 1, '#4b5153');
      } else if (part.kind === 'body' && height === 12) {
        brush(face, 0, 10, width, 2, '#2a3341');
        if (name === 'front' || name === 'back') {
          brush(face, width / 2 - 2, 1, 4, 1, '#28373f');
          brush(face, width / 2 - 1, 4, 2, 2, trim);
        }
      }
    }
  }
  const outerFront = skinFaces(SKIN_PARTS[0].outer, SKIN_PARTS[0].size).front;
  brush(outerFront, seed % 2 ? 0 : 6, 1, 2, 2, colors.hair);
}

class PlayerSkins {
  constructor(gl, players) {
    this.gl = gl;
    this.texture = gl.createTexture();
    this.canvas = document.createElement('canvas');
    this.canvas.width = 256;
    this.canvas.height = Math.ceil(Object.keys(players).length / 4) * 64;
    this.context = this.canvas.getContext('2d');
    this.slots = new Map();
    this.presets = new Map();
    Object.keys(players).forEach((id, index) => {
      const group = index % 2 ? 3 : 4;
      const slot = {x: index % 4 * 64, y: Math.floor(index / 4) * 64,
        group, width: group, custom: false};
      this.slots.set(id, slot);
      paintBuiltinSkin(this.context, slot, id);
    });
    gl.bindTexture(gl.TEXTURE_2D, this.texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    this.update();
  }

  update() {
    const gl = this.gl;
    gl.bindTexture(gl.TEXTURE_2D, this.texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, this.canvas);
  }

  apply(id, image, width = 4) {
    const slot = this.slots.get(id);
    this.context.clearRect(slot.x, slot.y, 64, 64);
    slot.custom = Boolean(image);
    if (image) {
      slot.width = width;
      this.context.drawImage(image, slot.x, slot.y);
    } else {
      this.drawPreset(id, slot);
    }
    this.update();
  }

  drawPreset(id, slot) {
    slot.width = slot.group;
    const image = this.presets.get(slot.group);
    if (image) this.context.drawImage(image, slot.x, slot.y);
    else paintBuiltinSkin(this.context, slot, id);
  }

  applyGroup(width, image) {
    if (image) {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 64;
      canvas.getContext('2d').drawImage(image, 0, 0);
      this.presets.set(width, canvas);
    } else {
      this.presets.delete(width);
    }
    for (const [id, slot] of this.slots) {
      if (slot.group !== width || slot.custom) continue;
      this.context.clearRect(slot.x, slot.y, 64, 64);
      this.drawPreset(id, slot);
    }
    this.update();
  }
}

function addSkinPart(mesh, skins, slot, part, size, pivot, pitch, toWorld) {
  const [width, height, depth] = size.map(value => value * SKIN_UNIT);
  const sin = Math.sin(pitch), cos = Math.cos(pitch);
  const point = (x, y, z) => toWorld(
    pivot[0] + x, pivot[1] + y * cos - z * sin, pivot[2] + y * sin + z * cos);
  for (const outer of [false, true]) {
    const padding = outer ? (part.kind === 'head' ? .0425 : .022) : 0;
    const left = -width / 2 - padding, right = width / 2 + padding;
    const back = -depth / 2 - padding, front = depth / 2 + padding;
    const top = padding, bottom = -height - padding;
    const a = point(left, bottom, back), b = point(right, bottom, back);
    const c = point(right, bottom, front), d = point(left, bottom, front);
    const e = point(left, top, back), f = point(right, top, back);
    const g = point(right, top, front), h = point(left, top, front);
    const faces = skinFaces(outer ? part.outer : part.base, size);
    const draw = (side, corners, tint) => {
      const [x, y, w, h] = faces[side];
      const texel = .001;
      const u0 = (slot.x + x + texel) / skins.canvas.width;
      const u1 = (slot.x + x + w - texel) / skins.canvas.width;
      const v0 = (slot.y + y + texel) / skins.canvas.height;
      const v1 = (slot.y + y + h - texel) / skins.canvas.height;
      mesh.face(...corners, [tint, tint, tint], [[u0, v0], [u1, v0], [u1, v1], [u0, v1]]);
    };
    draw('top', [e, f, g, h], 1.06);
    draw('bottom', [d, c, b, a], .65);
    draw('right', [e, h, d, a], .92);
    draw('front', [h, g, c, d], .91);
    draw('left', [g, f, b, c], .76);
    draw('back', [f, e, a, b], .80);
  }
}
