'use strict';

const $ = id => document.getElementById(id);
const replay = JSON.parse($('replay-data').textContent);
const {frames, initial, map, bed_events: bedEvents} = replay;
const equipmentItems = new Set(replay.equipment_items);
const playerHud = initPlayerHud(replay);
const firstTick = frames[0].tick;
const lastIndex = frames.length - 1;
const tickIndex = new Map(frames.map((frame, index) => [frame.tick, index]));
const tickRate = 20;
const normalCamera = {x: 0, z: 0, lift: -1.45, zoom: 1};
const clamp = (v, min, max) => Math.min(max, Math.max(min, v));
const ease = value => {
  const x = clamp(value, 0, 1);
  return x * x * (3 - 2 * x);
};
const teamName = id => TEAM_PALETTE[id].name;
const eventName = event => `${teamName(event.team)}床被拆除`;
const opening = bedEvents[0];
const defaultPlayer = opening?.player || Object.keys(initial.players)[0];
const armorNames = ['基础', 'I 级', 'II 级'];
const lifeLabels = {alive: '存活', respawning: '等待复活', eliminated: '已淘汰'};
const initialPositions = Object.fromEntries(Object.entries(initial.players).filter(([, player]) => player.kind === 'alive'));
const cameraButtons = {director: 'director', wide: 'wide', free: 'free', player: 'lock', pov: 'first-person'};

let state = initial;
let lastPositions = {...initialPositions};
let displayed = 0;
let cursor = 0;
let cameraMode = 'director';
let selectedPlayer = '';
let followTarget = defaultPlayer;
let freeCamera = normalCamera;
let followLens = null;
let displayedPlayer = null;
let skinPlayer = '';
let playing = false;
let previousTime = null;
let updatePending = null;
let scene;

try {
  scene = initVoxelScene($('arena'), $('sky'), $('overlays'), map, initial.players);
} catch (error) {
  console.error(error);
}
$('render-error').hidden = Boolean(scene);
$('match-meta').textContent = `${replay.controlled ? '受控样片' : '对局回放'} / ${map.teams.length} 队 / ${Object.keys(initial.players).length} 席`;
$('match-meta').title = replay.match;
$('slider').max = lastIndex;
$('slider').disabled = lastIndex === 0;
$('play').disabled = lastIndex === 0;
for (const {team_id: team} of map.teams) {
  const group = document.createElement('optgroup');
  group.label = teamName(team);
  for (const [id, player] of Object.entries(initial.players)) {
    if (player.team_id === team) group.append(new Option(id, id));
  }
  $('player-select').append(group);
}

function renderScoreboard() {
  const players = Object.values(state.players);
  $('teams').replaceChildren(...map.teams.map(({team_id: id}) => {
    const roster = players.filter(player => player.team_id === id);
    const remaining = roster.filter(player => player.kind !== 'eliminated').length;
    const bed = state.teams[id].bed_state.status;
    const card = document.createElement('div');
    card.className = `team ${id}`;
    card.dataset.bed = bed;
    const insignia = document.createElement('span');
    insignia.className = 'team-mark';
    insignia.setAttribute('aria-hidden', 'true');
    const info = document.createElement('div');
    const name = document.createElement('strong');
    name.className = 'team-name';
    name.textContent = teamName(id);
    const bedLabel = document.createElement('span');
    bedLabel.className = 'team-bed';
    bedLabel.textContent = bed === 'present' ? '床完好' : '床已破';
    info.append(name, bedLabel);
    const count = document.createElement('div');
    count.className = 'team-count';
    count.setAttribute('aria-label', `剩余 ${remaining} / ${roster.length} 人`);
    const current = document.createElement('b');
    current.textContent = remaining;
    const total = document.createElement('small');
    total.textContent = `/${roster.length}`;
    const seats = document.createElement('div');
    seats.className = 'seats';
    for (const player of roster) {
      const seat = document.createElement('span');
      seat.className = 'seat';
      seat.dataset.life = player.kind;
      seats.append(seat);
    }
    count.append(current, total, seats);
    card.append(insignia, info, count);
    return card;
  }));
}

function renderTransport() {
  const tick = frames[displayed].tick;
  const time = tick / tickRate;
  const second = (time % 60).toFixed(2).padStart(5, '0');
  $('clock').textContent = `${Math.floor(time / 60)}:${second}`;
  $('tick').textContent = `TICK ${tick} / ${frames[lastIndex].tick}`;
  $('slider').value = displayed;
  $('slider').style.setProperty('--progress', `${100 * displayed / Math.max(1, lastIndex)}%`);
  $('slider').setAttribute('aria-valuetext', `tick ${tick}`);
  $('back').disabled = displayed === 0;
  $('next').disabled = displayed === lastIndex;
}

function renderPlayer(id) {
  const player = state.players[id];
  if (player === displayedPlayer) return;
  displayedPlayer = player;
  $('player-identity').dataset.team = player.team_id;
  $('player-team').textContent = teamName(player.team_id);
  $('player-name').textContent = id;
  $('player-life').textContent = lifeLabels[player.kind];
  const active = player.kind === 'alive';
  const item = player.held_item;
  $('held-item').textContent = active ? (item ? ITEMS[item]?.name || item : '空手') : '—';
  const armor = armorNames[player.armor_tier];
  const reduction = replay.armor_reduction?.[player.armor_tier];
  $('player-armor').textContent = armor && reduction !== undefined
    ? `${armor} · ${Math.round(reduction * 100)}%` : armor || '—';
  const carried = Object.entries(player.inventory || {}).filter(([key]) => equipmentItems.has(key));
  const items = $('carried-items');
  items.replaceChildren(...carried.map(([key, count]) => {
    const chip = document.createElement('span');
    chip.className = 'item-chip';
    chip.dataset.held = String(key === item);
    const name = ITEMS[key]?.name || key;
    chip.textContent = count === 1 ? name : `${name} ×${count}`;
    return chip;
  }));
  if (!carried.length) items.textContent = '—';
}

function refreshSkinControls(id) {
  skinPlayer = id;
  const skins = scene?.skins;
  const slot = skins?.slots.get(id);
  const target = $('skin-target').value;
  const individual = target === 'player';
  const preset = skins?.presets.has(Number(target));
  $('skin-width').value = String(slot?.width ?? 4);
  $('skin-width-label').hidden = !individual;
  $('skin-target').disabled = !skins;
  $('skin-file').disabled = !skins;
  $('skin-reset').disabled = !(individual ? slot?.custom : preset);
  $('skin-reset').textContent = individual ? '恢复该玩家的组皮肤' : '恢复组默认皮肤';
  $('skin-status').textContent = individual
    ? (slot?.custom ? '正在使用个人皮肤' : '')
    : (preset ? '已导入组皮肤，个人皮肤优先' : '此组正在使用内置皮肤');
}

async function readSkinPng(file) {
  const header = new Uint8Array(await file.slice(0, 24).arrayBuffer());
  const signature = [137, 80, 78, 71, 13, 10, 26, 10];
  const view = new DataView(header.buffer);
  if (header.length !== 24 || !signature.every((byte, i) => header[i] === byte)
      || view.getUint32(16) !== 64 || view.getUint32(20) !== 64) {
    throw new Error('请选择 64 × 64 的 PNG 皮肤。');
  }
  return createImageBitmap(file);
}

function advanceWorld(index) {
  if (index === displayed) return;
  let scoreboardChanged = index < displayed;
  if (index < displayed) {
    state = initial;
    lastPositions = {...initialPositions};
    displayed = 0;
  }
  while (displayed < index) {
    const {delta} = frames[++displayed];
    if (delta.teams || delta.players) scoreboardChanged = true;
    for (const [id, player] of Object.entries(delta.players || {})) {
      if (player?.kind === 'alive') lastPositions[id] = player;
    }
    const updated = {...state};
    for (const [key, values] of Object.entries(delta)) {
      const layer = {...state[key]};
      for (const [name, value] of Object.entries(values)) {
        if (value === null) delete layer[name];
        else layer[name] = value;
      }
      updated[key] = layer;
    }
    state = updated;
  }
  if (scoreboardChanged) renderScoreboard();
  renderTransport();
}

function interpolateActors() {
  const amount = cursor - displayed;
  const delta = frames[displayed + 1]?.delta.players;
  if (amount <= 0 || !delta) return state;
  const actors = {...state.players};
  for (const [id, next] of Object.entries(delta)) {
    const previous = actors[id];
    if (previous?.kind !== 'alive' || next?.kind !== 'alive' || previous.life_index !== next.life_index) continue;
    const heading = next.facing - previous.facing;
    actors[id] = {...previous, x: previous.x + (next.x - previous.x) * amount,
      z: previous.z + (next.z - previous.z) * amount,
      facing: previous.facing + Math.atan2(Math.sin(heading), Math.cos(heading)) * amount};
  }
  return {...state, players: actors};
}

function eventNear(moment) {
  return bedEvents.find(event => moment >= event.tick - 25 && moment < event.tick + 11);
}

function effectiveSpeed(moment) {
  const speed = Number($('speed').value);
  const event = cameraMode === 'director' && eventNear(moment);
  return event && moment >= event.tick - 10 && moment <= event.tick + 6 ? Math.min(.25, speed) : speed;
}

function cameraAt(moment, renderedState) {
  if (cameraMode === 'free') return {camera: freeCamera, focus: null};
  if (cameraMode === 'player' || cameraMode === 'pov') {
    const inspected = renderedState.players[selectedPlayer];
    const anchor = inspected?.kind === 'alive' ? inspected : lastPositions[selectedPlayer];
    if (!anchor) return {camera: normalCamera, focus: null};
    const {x, z, facing} = anchor;
    const camera = cameraMode === 'pov'
      ? {x, z, lift: AVATAR_HEIGHT - 4 * SKIN_UNIT, yaw: -facing, elevation: .21, firstPerson: selectedPlayer}
      : {x, z, lift: 1.25, ...followLens};
    return {camera, focus: null};
  }
  const event = cameraMode === 'director' && eventNear(moment);
  if (!event) return {camera: normalCamera, focus: null};
  const bed = map.teams.find(team => team.team_id === event.team).bed;
  const attacker = renderedState.players[event.player];
  const mix = ease((moment - event.tick + 25) / 13) * ease((event.tick + 11 - moment) / 4.5);
  const x = (bed.x + .5) * .72 + (attacker?.x ?? bed.x + .5) * .28;
  const z = (bed.z + .5) * .72 + (attacker?.z ?? bed.z + .5) * .28;
  return {
    camera: {x: x * mix, z: z * mix, lift: normalCamera.lift + 2.6 * mix, zoom: 1 + 2.4 * mix},
    focus: {bed, team: event.team, player: event.player, eventTick: event.tick},
  };
}

function render() {
  const moment = firstTick + cursor;
  const renderedState = interpolateActors();
  const {camera, focus} = cameraAt(moment, renderedState);
  const viewedPlayer = selectedPlayer || focus?.player || defaultPlayer;
  renderPlayer(viewedPlayer);
  if (skinPlayer !== viewedPlayer) refreshSkinControls(viewedPlayer);
  scene?.draw(renderedState, camera, moment, focus, viewedPlayer);
  const currentShot = cameraMode === 'pov' ? '第一视角'
    : cameraMode === 'free' ? '自由镜头' : cameraMode === 'player' ? '玩家特写'
    : camera.zoom < 1.65 ? '九岛全景' : '拆床特写';
  if ($('shot').dataset.mode !== currentShot) {
    $('shot').dataset.mode = currentShot;
    $('shot').lastChild.textContent = currentShot;
  }
  $('arena').setAttribute('aria-label', currentShot);
  if (cameraMode === 'player') {
    const kind = state.players[selectedPlayer]?.kind;
    const caption = kind === 'alive' ? `锁定 ${selectedPlayer} · 拖动环绕 · 滚轮 / 双指缩放`
      : `锁定 ${selectedPlayer} · ${lifeLabels[kind] || '等待出现'} · 停留在最后位置`;
    if ($('camera-help').textContent !== caption) $('camera-help').textContent = caption;
  }
  if (cameraMode === 'pov') {
    const player = state.players[selectedPlayer];
    const active = player.kind === 'alive';
    $('pov-crosshair').hidden = !active;
    $('pov-state').hidden = active;
    $('pov-status').hidden = !active;
    if (active) playerHud.render(player, state.teams[player.team_id]);
    const caption = active ? '' : lifeLabels[player.kind];
    if ($('pov-state').textContent !== caption) $('pov-state').textContent = caption;
  }
  const event = bedEvents.find(item => moment >= item.tick && moment < item.tick + 9);
  $('announcement').hidden = !event;
  if (event) {
    $('announcement-time').textContent = `TICK ${event.tick}`;
    $('announcement-title').textContent = eventName(event);
    $('announcement-credit').textContent = `${teamName(event.attacker_team)} · ${event.player}`;
  }
  const speed = effectiveSpeed(moment);
  $('slow').hidden = speed === 1;
  if (speed !== 1) $('slow').textContent = `慢放 ${speed}×`;
}

function seek(index) {
  cursor = clamp(index, 0, lastIndex);
  advanceWorld(Math.floor(cursor));
  render();
}

function animate(now) {
  updatePending = null;
  if (!playing) return;
  if (previousTime !== null) {
    const elapsed = (now - previousTime) / 1000;
    seek(cursor + elapsed * tickRate * effectiveSpeed(firstTick + cursor));
  }
  previousTime = now;
  if (cursor >= lastIndex) setPlaying(false);
  else updatePending = requestAnimationFrame(animate);
}

function setPlaying(active) {
  playing = active;
  previousTime = null;
  $('play').setAttribute('aria-label', active ? '暂停' : '播放');
  $('play').firstElementChild.textContent = active ? 'Ⅱ' : '▶';
  if (updatePending !== null) cancelAnimationFrame(updatePending);
  updatePending = active ? requestAnimationFrame(animate) : null;
}

function defaultFollowLens(id) {
  const facing = lastPositions[id]?.facing;
  return {yaw: facing === undefined ? DEFAULT_YAW : -facing + .42, elevation: DEFAULT_ELEVATION, zoom: 6.2};
}

function setCamera(mode, player = followTarget) {
  if (mode === 'free' && cameraMode !== 'free' && cameraMode !== 'pov') {
    freeCamera = cameraAt(firstTick + cursor, interpolateActors()).camera;
  }
  const followsPlayer = mode === 'player' || mode === 'pov';
  if (mode === 'player' && (cameraMode !== 'player' || player !== followTarget)) {
    followLens = defaultFollowLens(player);
  }
  if (followsPlayer) followTarget = player;
  cameraMode = mode;
  selectedPlayer = followsPlayer ? followTarget : '';
  $('player-select').value = selectedPlayer;
  for (const [name, id] of Object.entries(cameraButtons)) {
    $(id).setAttribute('aria-pressed', String(mode === name));
  }
  const adjustable = mode === 'free' || mode === 'player';
  $('camera-tools').hidden = !adjustable;
  $('camera-drag-label').hidden = mode !== 'free';
  const stage = $('stage');
  stage.dataset.camera = mode;
  stage.tabIndex = adjustable ? 0 : -1;
  if (adjustable) stage.setAttribute('aria-describedby', 'camera-help');
  else stage.removeAttribute('aria-describedby');
  $('pov-hud').hidden = mode !== 'pov';
  if (mode === 'pov') {
    const team = TEAM_PALETTE[state.players[selectedPlayer].team_id];
    $('pov-team').textContent = team.name;
    $('pov-player').textContent = selectedPlayer;
    $('pov-identity').style.setProperty('--pov-color', team.light);
  }
  if (mode === 'free') $('camera-help').textContent = 'Shift / 右键拖动旋转 · 滚轮 / 双指缩放';
  render();
}

function manualCameraView() {
  if (!scene || (cameraMode !== 'free' && cameraMode !== 'player')) return null;
  return {camera: cameraAt(firstTick + cursor, interpolateActors()).camera, locked: cameraMode === 'player',
    rotation: $('camera-drag').value === 'orbit'};
}

function updateManualCamera(camera) {
  if (cameraMode === 'free') freeCamera = camera;
  else if (cameraMode === 'player') {
    const {yaw, elevation, zoom} = camera;
    followLens = {yaw, elevation, zoom};
  }
  render();
}

function togglePlay() {
  if (!playing && cursor >= lastIndex) seek(0);
  if (lastIndex > 0) setPlaying(!playing);
}

function jumpToEvent(event) {
  setPlaying(false);
  if (cameraMode !== 'pov') setCamera('director');
  seek(tickIndex.get(event.tick));
}

for (const event of bedEvents) {
  const marker = document.createElement('button');
  marker.type = 'button';
  marker.className = 'timeline-event';
  marker.style.left = `calc(7px + (100% - 14px) * ${tickIndex.get(event.tick) / Math.max(1, lastIndex)})`;
  marker.title = `TICK ${event.tick} · ${eventName(event)}`;
  marker.setAttribute('aria-label', marker.title);
  marker.addEventListener('click', () => jumpToEvent(event));
  $('timeline-track').append(marker);
}

if (opening) {
  $('highlight').hidden = false;
  $('event-entry').hidden = false;
  $('event-time').textContent = `TICK ${opening.tick}`;
  $('event-title').textContent = eventName(opening);
  $('event-info').textContent = `${teamName(opening.attacker_team)} · ${opening.player}`;
  $('event-jump').addEventListener('click', () => jumpToEvent(opening));
  $('highlight').addEventListener('click', () => {
    setCamera('director');
    $('speed').value = '1';
    seek(Math.max(0, tickIndex.get(opening.tick) - 29));
    setPlaying(true);
  });
}
$('play').addEventListener('click', togglePlay);
$('back').addEventListener('click', () => {setPlaying(false); seek(displayed - 1);});
$('next').addEventListener('click', () => {setPlaying(false); seek(displayed + 1);});
$('slider').addEventListener('input', event => {setPlaying(false); seek(Number(event.target.value));});
$('speed').addEventListener('change', render);
$('director').addEventListener('click', () => setCamera('director'));
$('wide').addEventListener('click', () => setCamera('wide'));
$('free').disabled = !scene;
$('lock').disabled = !scene;
$('first-person').disabled = !scene;
$('free').addEventListener('click', () => setCamera('free'));
$('lock').addEventListener('click', () => setCamera('player'));
$('first-person').addEventListener('click', () => setCamera('pov'));
bindCameraGestures($('stage'), manualCameraView, updateManualCamera);
for (const [id, factor] of [['camera-in', 1.25], ['camera-out', .8]]) {
  $(id).addEventListener('click', () => {
    const view = manualCameraView();
    if (view) updateManualCamera(zoomCamera(view.camera, $('stage').getBoundingClientRect(), factor));
  });
}
$('camera-reset').addEventListener('click', () => {
  if (cameraMode === 'free') freeCamera = normalCamera;
  else if (cameraMode === 'player') followLens = defaultFollowLens(selectedPlayer);
  render();
});
$('player-select').addEventListener('change', event => {
  const player = event.target.value;
  setCamera(player ? (cameraMode === 'pov' ? 'pov' : 'player') : 'director', player);
});
$('skin-target').addEventListener('change', () => refreshSkinControls(skinPlayer));
$('skin-file').addEventListener('change', async event => {
  const file = event.target.files[0];
  event.target.value = '';
  if (!file || !scene) return;
  const id = skinPlayer, target = $('skin-target').value;
  const individual = target === 'player';
  const width = Number(individual ? $('skin-width').value : target);
  try {
    const image = await readSkinPng(file);
    try {
      if (individual) scene.skins.apply(id, image, width);
      else scene.skins.applyGroup(width, image);
    }
    finally { image.close(); }
    if (individual && cameraMode !== 'pov') {
      setPlaying(false);
      setCamera('player', id);
    } else {
      render();
    }
    refreshSkinControls(skinPlayer);
  } catch {
    if ($('skin-target').value === target && (!individual || skinPlayer === id)) {
      $('skin-status').textContent = '无法读取。请选择 64 × 64 的 PNG 皮肤。';
    }
  }
});
$('skin-reset').addEventListener('click', () => {
  const target = $('skin-target').value;
  if (target === 'player') scene.skins.apply(skinPlayer, null);
  else scene.skins.applyGroup(Number(target), null);
  refreshSkinControls(skinPlayer);
  render();
});
window.addEventListener('keydown', event => {
  if (event.target.matches('input, button, select') || event.repeat) return;
  if (event.code === 'Space') {
    event.preventDefault();
    togglePlay();
  }
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden && playing) setPlaying(false);
});
new ResizeObserver(render).observe($('stage'));
renderScoreboard();
renderTransport();
render();
