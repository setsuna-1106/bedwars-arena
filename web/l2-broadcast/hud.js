'use strict';

function itemIcon(item) {
  const mesh = new VoxelMesh();
  addHeldItem((...box) => mesh.box(...box), item, [0, 0, 0]);
  const vertices = [];
  for (let i = 0; i < mesh.vertices.length; i += 8) {
    const [x, y, z, red, green, blue] = mesh.vertices.slice(i, i + 6);
    vertices.push({x: x * .91 - z * .41, y: -y * .93 + (x * .41 + z * .91) * .36,
      depth: (x * .41 + z * .91) * .93 + y * .36,
      color: `rgb(${[red, green, blue].map(value => Math.round(value * 255)).join(' ')})`});
  }
  const minX = Math.min(...vertices.map(vertex => vertex.x));
  const maxX = Math.max(...vertices.map(vertex => vertex.x));
  const minY = Math.min(...vertices.map(vertex => vertex.y));
  const maxY = Math.max(...vertices.map(vertex => vertex.y));
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 24;
  const scale = 19 / Math.max(maxX - minX, maxY - minY);
  const ctx = canvas.getContext('2d');
  const triangles = [];
  for (let i = 0; i < vertices.length; i += 3) {
    const corners = vertices.slice(i, i + 3);
    triangles.push({corners, depth: corners.reduce((sum, point) => sum + point.depth, 0)});
  }
  for (const {corners} of triangles.sort((a, b) => a.depth - b.depth)) {
    ctx.beginPath();
    for (const point of corners) {
      ctx.lineTo(Math.round(12 + (point.x - (minX + maxX) / 2) * scale),
        Math.round(12 + (point.y - (minY + maxY) / 2) * scale));
    }
    ctx.closePath();
    ctx.fillStyle = corners[0].color;
    ctx.fill();
  }
  return canvas.toDataURL();
}

function initPlayerHud(replay) {
  const length = 9;
  const itemOrder = Object.keys(ITEMS);
  const stackable = new Set(replay.stackable_items);
  const icons = new Map();
  const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits: 2});
  const health = document.getElementById('pov-health');
  const armor = document.getElementById('pov-armor');
  const held = document.getElementById('pov-held');

  const meter = (root, kind) => {
    const label = document.createElement('span');
    const amount = document.createTextNode('');
    const bonus = document.createElement('b');
    bonus.className = 'pov-absorption';
    bonus.hidden = true;
    label.append(amount, bonus);
    const track = document.createElement('div');
    track.className = 'pov-pips';
    track.setAttribute('aria-hidden', 'true');
    const pips = Array.from({length: 10}, () => {
      const pip = document.createElement('span');
      pip.className = `pov-pip ${kind}`;
      track.append(pip);
      return pip;
    });
    root.setAttribute('role', 'img');
    root.append(label, track);
    let previousValue, previousDescription;
    return (value, display, description, extra = '') => {
      if (description !== previousDescription) {
        amount.data = display;
        bonus.textContent = extra;
        bonus.hidden = !extra;
        root.setAttribute('aria-label', description);
        previousDescription = description;
      }
      if (value === previousValue) return;
      previousValue = value;
      pips.forEach((pip, i) =>
        pip.style.setProperty('--fill', `${Math.max(0, Math.min(1, value * pips.length - i)) * 100}%`));
    };
  };
  const healthMeter = meter(health, 'heart');
  const armorMeter = meter(armor, 'shield');
  const slots = Array.from({length}, () => {
    const slot = document.createElement('li');
    slot.className = 'pov-slot';
    slot.setAttribute('aria-label', '空槽');
    const icon = document.createElement('img');
    icon.alt = '';
    icon.hidden = true;
    icon.draggable = false;
    const badge = document.createElement('b');
    badge.className = 'pov-quantity';
    badge.setAttribute('aria-hidden', 'true');
    slot.append(icon, badge);
    document.getElementById('pov-hotbar').append(slot);
    let previousItem, previousCount, previousSelection;
    return (item, count, selected) => {
      if (item !== previousItem) {
        if (item) {
          if (!icons.has(item)) icons.set(item, itemIcon(item));
          icon.src = icons.get(item);
        }
        icon.hidden = !item;
      }
      if (item !== previousItem || count !== previousCount) {
        slot.title = item ? `${ITEMS[item]?.name || item} ×${count}` : '';
        badge.textContent = item && (count > 1 || stackable.has(item)) ? count : '';
        slot.setAttribute('aria-label', slot.title || '空槽');
      }
      if (selected !== previousSelection) {
        if (selected) slot.setAttribute('aria-current', 'true');
        else slot.removeAttribute('aria-current');
      }
      previousItem = item;
      previousCount = count;
      previousSelection = selected;
    };
  });

  let lastPlayer, lastUpgrade;
  return {
    render(player, team) {
      if (lastPlayer === player && lastUpgrade === team.armor_upgrade) return;
      lastPlayer = player;
      lastUpgrade = team.armor_upgrade;
      const hp = `${number.format(player.health)} / ${number.format(replay.max_health)}`;
      const absorption = player.absorption > 0 ? `+${number.format(player.absorption)}` : '';
      healthMeter(player.health / replay.max_health, hp, `生命值 ${hp}${absorption ? `，吸收生命 ${absorption}` : ''}`, absorption);
      const armorReduction = Math.min(replay.armor_cap,
        replay.armor_reduction[player.armor_tier] + replay.armor_bonus[team.armor_upgrade]);
      const percent = `${number.format(armorReduction * 100)}%`;
      armorMeter(armorReduction, `护甲 ${percent}`, `护甲减伤 ${percent}`);

      const inventory = player.inventory;
      const available = itemOrder.filter(item => inventory[item] > 0);
      available.push(...Object.keys(inventory).filter(item => !Object.hasOwn(ITEMS, item)).sort());
      const items = available.slice(0, length);
      const hand = player.held_item;
      if (hand && !items.includes(hand)) items[length - 1] = hand;
      slots.forEach((update, i) => {
        const item = items[i];
        update(item, inventory[item], Boolean(item && item === hand));
      });
      const more = available.length - items.length;
      const name = hand ? ITEMS[hand]?.name || hand : '空手';
      const label = more > 0 ? `${name} · +${more}` : name;
      if (held.textContent !== label) {
        held.textContent = label;
        held.title = more > 0 ? `${name}，另有 ${more} 类物品` : name;
      }
    },
  };
}
