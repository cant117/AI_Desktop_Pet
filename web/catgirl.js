/*
 * 內建角色「曉妤」：一張立繪鋪上網格，用程式模擬 Live2D 的動態。
 * 頭部、頭髮、耳朵、緞帶、手臂與裙襬由網格變形；眼睛與嘴巴即時繪製在臉上。
 * 座標以立繪為準：寬 384、高 850，單位和視窗大小無關。
 */
(function () {
  const W = 384, H = 850, CELL = 5, CX = 191.9;
  const VISIBLE = 465; // 縮放 100% 時由頭頂顯示到指尖；縮小可以看到全身
  const FACE = { x: 140, y: 88, w: 104, h: 64, scale: 5 };
  const LASH = '#3d271f', LINE = '#8f635a';

  const SPRITES = window.CATGIRL_SPRITES;

  const host = document.getElementById('builtin');
  host.innerHTML = '<canvas></canvas><canvas></canvas>';
  const [view3d, marks] = host.children;
  for (const canvas of host.children) canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%';
  const pen = marks.getContext('2d');
  const face = document.createElement('canvas');
  face.width = FACE.w * FACE.scale;
  face.height = FACE.h * FACE.scale;
  const ink = face.getContext('2d');

  // 表情參數：eye 眼睛張開程度、smile 瞇眼笑、brow 眉毛傾斜、lift 眉毛高低、curve 嘴角
  const FACES = {
    '': { eye: 1, smile: 0, brow: 0, lift: 0, curve: 1, open: 0, blush: 0, tilt: 0, nod: 0, iris: 1, lookX: 0, lookY: 0, pout: 0, laugh: 0, round: 0, wave: 0 },
    shy: { eye: 0.88, brow: -0.6, lift: 0.4, curve: 0.5, blush: 1, tilt: 4.5, nod: -0.4, lookX: 0.8, lookY: -0.55, wave: 1 },
    happy: { eye: 0, smile: 1, lift: 0.7, curve: 1.5, open: 0.75, blush: 0.6, tilt: -2.5, laugh: 1 },
    angry: { eye: 0.9, brow: 1.2, lift: -1.1, curve: -1.25, blush: 0.4, nod: -0.2, iris: 0.95, pout: 1 },
    sad: { eye: 0.88, brow: -1, lift: 0.4, curve: -1.35, blush: 0.25, tilt: -3.5, nod: -0.45, lookY: -0.2, pout: 0.75 },
    shock: { eye: 1.35, lift: 2.1, curve: 0, open: 0.6, iris: 0.84, round: 1 },
  };
  const KEYS = Object.keys(FACES['']);
  const state = { x: 0, y: 0, ...FACES[''] };
  let target = { x: 0, y: 0 }, view = { x: 0, y: 0, zoom: 100 };
  let mood = '', sleeping = false, visible = false, ready = false, interval = 33, last = 0;
  let frameId = null, forcePaint = true, marksVisible = false;
  let waitId = null, activeUntil = 0, speaking = false, background = false;
  let gameIdle = false;

  function requestFrame() {
    if (visible && ready && frameId === null) frameId = requestAnimationFrame(frame);
  }

  function refresh() {
    forcePaint = true;
    clearTimeout(waitId);
    waitId = null;
    requestFrame();
  }

  function wake() {
    activeUntil = performance.now() + 1100; // 視線、手臂與髮絲回穩後才降頻
    if (waitId !== null) refresh();
  }
  const torso = { x: 0, y: 0, waist: 0, hem: 0 };
  let getMouth = () => 0;
  let nextBlink = 2200, blinkStart = -1000, nextTwitch = 3000, twitchStart = -1000, twitchSide = 0;

  const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
  const mix = (a, b, t) => a + (b - a) * t;
  const step = (a, b, v) => { const t = clamp((v - a) / (b - a)); return t * t * (3 - 2 * t); };

  // ----------------- 臉 -----------------
  const MX = 190.9; // 嘴巴中心
  const EYES = [{ side: -1, cx: 166.6, iris: 168 }, { side: 1, cx: 215.2, iris: 213.4 }];

  /** side：-1 是畫面左眼、1 是右眼；u 往眼尾為正 */
  function drawEye({ side, cx, iris: center }, open, smile, gx, gy) {
    const X = (u) => cx + side * u;
    const shut = 1 - clamp(open), wide = Math.max(0, open - 1) * 9;
    const follow = (gy < 0 ? -gy * 2.3 : -gy * 1.1) * (1 - shut); // 上眼瞼跟著視線走，往下看時才不會露出眼白
    const strict = Math.max(0, state.brow) * (1 - smile), weak = Math.max(0, -state.brow) * (1 - smile);
    const fall = clamp(shut * 1.7); // 眼角先落下，半閉時仍保持弧度
    const mid = mix(mix(104.1 - wide + follow + strict * 1.9 + weak * 0.6, 117.6, shut), 108.6, smile);
    const inY = mix(mix(109.2, 114.8, fall), 115.4, smile) + strict * 3.4 * (1 - shut) - weak * 1.2;
    const outY = mix(mix(108.7, 113.8, fall), 115.2, smile) - strict * 0.8 + weak * 3 * (1 - shut * 0.5);
    const low = mix(120.2, 118.6, shut);
    const lid = (dy) => {
      ink.bezierCurveTo(X(-9.4), mix(inY, mid, 0.72) + dy, X(-5), mid + dy, X(0.6), mid + dy);
      ink.bezierCurveTo(X(6.4), mid + dy, X(10.6), mix(outY, mid, 0.6) + dy, X(14.2), outY);
    };
    // 雙眼皮，閉眼時淡掉
    const fold = (1 - shut) * (1 - smile);
    if (fold > 0.05) {
      ink.beginPath();
      ink.moveTo(X(-8.6), 101.4 + follow * 0.5);
      ink.quadraticCurveTo(X(0), 98.2 + follow * 0.5 - wide * 0.6, X(7.6), 100.6 + follow * 0.5);
      ink.lineWidth = 0.55;
      ink.strokeStyle = `rgba(140,112,102,${0.72 * fold})`;
      ink.stroke();
    }
    if (open > 0.14 && smile < 0.6) {
      ink.save();
      ink.beginPath();
      ink.moveTo(X(-12.2), inY);
      lid(0.4);
      ink.bezierCurveTo(X(12.4), low - 4.6, X(8.4), low - 0.2, X(1), low);
      ink.bezierCurveTo(X(-5), low, X(-9.4), low - 3, X(-12.2), inY);
      ink.clip();
      ink.fillStyle = '#fff5ed';
      ink.fillRect(cx - 17, 96, 34, 28);
      const size = state.iris, ix = center + gx * 1.75, iy = 111.4 - gy * 1.1, rx = 6.9 * size, ry = 8.7 * size;
      const color = ink.createLinearGradient(0, iy - ry, 0, iy + ry);
      color.addColorStop(0, '#6d533f');
      color.addColorStop(0.27, '#a08966');
      color.addColorStop(0.5, '#d6c492');
      color.addColorStop(0.75, '#f0e3b2');
      color.addColorStop(1, '#fbf1cc');
      ink.beginPath();
      ink.ellipse(ix, iy, rx, ry, 0, 0, 7);
      ink.fillStyle = color;
      ink.fill();
      ink.lineWidth = 0.8;
      ink.strokeStyle = '#7d6852';
      ink.stroke();
      const pupil = ink.createRadialGradient(ix, iy - 0.6, 0.4, ix, iy - 0.6, 3.2 * size);
      pupil.addColorStop(0, '#57421f');
      pupil.addColorStop(0.45, 'rgba(98,78,42,.9)');
      pupil.addColorStop(1, 'rgba(140,118,72,0)');
      ink.fillStyle = pupil;
      ink.fillRect(ix - 5, iy - 6, 10, 11);
      ink.fillStyle = 'rgba(255,253,244,.92)';
      ink.beginPath();
      ink.ellipse(ix - 2.7, iy - 2.6, 1.25, 1.65, 0, 0, 7);
      ink.fill();
      ink.fillStyle = 'rgba(255,253,240,.6)';
      ink.beginPath();
      ink.ellipse(ix + 2.6, iy + 4.2, 1.5, 1, -0.4, 0, 7);
      ink.fill();
      // 上眼瞼落在眼球上的影子
      ink.beginPath();
      ink.moveTo(X(-12.2), inY);
      lid(3.6);
      ink.lineTo(X(15), 94);
      ink.lineTo(X(-14), 94);
      ink.fillStyle = 'rgba(112,86,92,.25)';
      ink.fill();
      ink.restore();
      ink.beginPath();
      ink.moveTo(X(7.6), low - 0.7);
      ink.quadraticCurveTo(X(2), low + 0.6, X(-3.6), low + 0.1);
      ink.lineWidth = 0.45;
      ink.strokeStyle = 'rgba(140,108,94,.5)';
      ink.stroke();
    }
    // 上睫毛：中間厚、兩端收尖
    const thick = mix(2.9, 1.7, Math.max(shut, smile));
    ink.beginPath();
    ink.moveTo(X(-13), inY + 0.6);
    ink.bezierCurveTo(X(-9.8), mix(inY, mid, 0.76) - thick * 0.45, X(-5.2), mid - thick * 0.55, X(0.6), mid - thick * 0.55);
    ink.bezierCurveTo(X(7), mid - thick * 0.5, X(11), mix(outY, mid, 0.62) - thick * 0.45, X(15.4), outY - 0.4);
    ink.bezierCurveTo(X(12.6), outY + 0.7, X(11.2), mix(outY, mid, 0.42) + thick * 0.45, X(8.6), mix(outY, mid, 0.78) + thick * 0.4);
    ink.bezierCurveTo(X(5.6), mid + thick * 0.52, X(3), mid + thick * 0.46, X(0.6), mid + thick * 0.46);
    ink.bezierCurveTo(X(-5), mid + thick * 0.42, X(-9.4), mix(inY, mid, 0.66) + thick * 0.3, X(-13), inY + 0.6);
    ink.fillStyle = LASH;
    ink.fill();
    if (smile < 0.5) { // 眼尾往下的小睫毛
      const drop = mix(4.8, 2, shut);
      ink.beginPath();
      ink.moveTo(X(13.6), outY - 0.2);
      ink.quadraticCurveTo(X(11.4), outY + drop * 0.5, X(9.7), outY + drop);
      ink.quadraticCurveTo(X(10.3), outY + drop * 0.35, X(11), outY - 0.6);
      ink.fill();
    }
  }

  /** 眉毛透出瀏海，表情越明顯越清楚；傾斜與高低由網格變形處理 */
  function drawBrow({ side, cx }) {
    const alpha = clamp(Math.max(Math.abs(state.brow), state.lift * 0.6)) * 0.88;
    if (alpha < 0.04) return;
    const X = (u) => cx + side * u;
    ink.beginPath();
    const slant = state.brow * 1.5, bold = 0.5 * Math.abs(state.brow);
    ink.moveTo(X(-11.6), 92.4 + slant - bold);
    ink.quadraticCurveTo(X(0), 90 - bold, X(13), 93.6 - slant);
    ink.quadraticCurveTo(X(0), 91.9 + bold, X(-11.2), 94.4 + slant + bold);
    ink.closePath();
    ink.fillStyle = `rgba(98,62,60,${alpha})`;
    ink.fill();
  }

  function drawMouth(open) {
    const y = 141.2, { curve, pout, laugh, round, wave } = state;
    ink.lineCap = 'round';
    ink.lineJoin = 'round';
    ink.strokeStyle = LINE;
    if (open > 0.07) {
      const w = mix(mix(2.6 + 1.9 * open, 5.6 + 2 * open, laugh), 3.3, round);
      const depth = mix(mix(1.4 + 5.4 * open, 2 + 8 * open, laugh), 9 * open / 0.6, round);
      const top = y - 0.6 + round * 0.4, sag = mix(0.5, 1.8, laugh) * (1 - round) - round * 1.6;
      ink.save();
      ink.beginPath();
      ink.moveTo(MX - w, top + round * 1.6);
      ink.quadraticCurveTo(MX, top + sag, MX + w, top + round * 1.6);
      ink.bezierCurveTo(MX + w * 1.02, top + depth * 0.72, MX + w * 0.55, top + depth, MX, top + depth);
      ink.bezierCurveTo(MX - w * 0.55, top + depth, MX - w * 1.02, top + depth * 0.72, MX - w, top + round * 1.6);
      ink.closePath();
      ink.fillStyle = '#a8505a';
      ink.fill();
      ink.lineWidth = 0.8;
      ink.stroke();
      ink.clip();
      if (depth > 3.6) {
        ink.beginPath();
        ink.ellipse(MX, top + depth + 0.5, w * 0.72, depth * 0.4, 0, 0, 7);
        ink.fillStyle = '#e99391';
        ink.fill();
      }
      if (laugh > 0.6 && open > 0.35) { // 開心大笑才露出小虎牙
        ink.beginPath();
        ink.moveTo(MX + w * 0.42, top);
        ink.lineTo(MX + w * 0.58, top + 3);
        ink.lineTo(MX + w * 0.78, top - 0.2);
        ink.fillStyle = '#fff';
        ink.fill();
      }
      ink.restore();
      return;
    }
    ink.lineWidth = 0.85;
    ink.beginPath();
    if (wave > 0.5) { // 害羞時抿著的小波浪嘴
      ink.moveTo(MX - 4.6, y);
      ink.quadraticCurveTo(MX - 2.4, y + 2, MX, y + 0.2);
      ink.quadraticCurveTo(MX + 2.4, y + 2, MX + 4.6, y);
      ink.stroke();
      return;
    }
    const w = mix(8.3, 4.9, pout), top = y + (curve < 0 ? 1.8 : -0.9), bend = (curve < 0 ? 4.2 : 2.9) * curve;
    if (curve > 0.4) { // 平常的淺笑：中段淡出，和原圖一樣像兩小筆
      const fade = ink.createLinearGradient(MX - w, 0, MX + w, 0);
      for (const [at, alpha] of [[0, 0.95], [0.34, 0.8], [0.47, 0.12], [0.53, 0.12], [0.66, 0.8], [1, 0.95]]) fade.addColorStop(at, `rgba(138,100,90,${alpha})`);
      ink.strokeStyle = fade;
    }
    ink.moveTo(MX - w, top);
    ink.quadraticCurveTo(MX, top + bend, MX + w, top);
    ink.stroke();
  }

  let drawn = '';
  /** 參數沒有變化時不重畫，回傳是否需要更新貼圖 */
  function drawFace(open, talk, gx, gy, time) {
    const tear = mood === 'sad' && !sleeping;
    const key = [open, talk, gx, gy, ...KEYS.map((name) => state[name])].map((v) => v.toFixed(2)).join() + (tear ? (time * 8 | 0) : '');
    if (key === drawn) return false;
    drawn = key;
    ink.setTransform(1, 0, 0, 1, 0, 0);
    ink.clearRect(0, 0, face.width, face.height);
    ink.setTransform(FACE.scale, 0, 0, FACE.scale, -FACE.x * FACE.scale, -FACE.y * FACE.scale);
    if (state.blush > 0.02) {
      for (const side of [-1, 1]) {
        const x = MX + side * 23.5, y = 126.4;
        ink.save();
        ink.translate(x, y);
        ink.scale(1, 0.48);
        const glow = ink.createRadialGradient(0, 0, 0, 0, 0, 13);
        glow.addColorStop(0, `rgba(238,112,118,${0.46 * state.blush})`);
        glow.addColorStop(0.55, `rgba(240,120,124,${0.24 * state.blush})`);
        glow.addColorStop(1, 'rgba(240,120,124,0)');
        ink.fillStyle = glow;
        ink.fillRect(-13, -13, 26, 26);
        ink.restore();
        if (state.blush > 0.8) {
          ink.strokeStyle = `rgba(206,96,102,${(state.blush - 0.8) * 3})`;
          ink.lineWidth = 0.55;
          ink.lineCap = 'round';
          for (const k of [-3, 0, 3]) {
            ink.beginPath();
            ink.moveTo(x + k - 0.6, y + 1.5);
            ink.lineTo(x + k + 0.6, y - 1.5);
            ink.stroke();
          }
        }
      }
    }
    ink.beginPath(); // 鼻子
    ink.moveTo(190.6, 127.2);
    ink.quadraticCurveTo(191.2, 128.4, 190.5, 129.4);
    ink.lineWidth = 0.7;
    ink.lineCap = 'round';
    ink.strokeStyle = 'rgba(150,112,100,.8)';
    ink.stroke();
    for (const item of EYES) {
      drawEye(item, open, state.smile, gx, gy);
      drawBrow(item);
    }
    if (tear) {
      const wave = Math.sin(time * 3) * 0.25;
      for (const { side, cx } of EYES) {
        const x = cx + side * 1.5;
        const water = ink.createLinearGradient(0, 116.4, 0, 121.4);
        water.addColorStop(0, 'rgba(190,224,248,0)');
        water.addColorStop(1, 'rgba(150,206,250,.95)');
        ink.beginPath();
        ink.ellipse(x, 118.8 + wave, 7, 2.3, 0, 0, 7);
        ink.fillStyle = water;
        ink.fill();
        ink.fillStyle = 'rgba(255,255,255,.95)';
        for (const [u, r] of [[4.4, 1.25], [-3.2, 0.9]]) {
          ink.beginPath();
          ink.arc(x + side * u, 119.4 + wave, r, 0, 7);
          ink.fill();
        }
        ink.beginPath(); // 眼尾的淚珠
        ink.moveTo(cx + side * 9.4, 118.6 + wave);
        ink.quadraticCurveTo(cx + side * 12, 122.6 + wave, cx + side * 9.6, 123.4 + wave);
        ink.quadraticCurveTo(cx + side * 7.2, 122.6 + wave, cx + side * 9.4, 118.6 + wave);
        ink.fillStyle = 'rgba(128,194,248,.98)';
        ink.fill();
      }
    }
    drawMouth(talk);
    return true;
  }

  // ----------------- 網格 -----------------
  const cols = Math.ceil(W / CELL) + 1, rows = Math.ceil(H / CELL) + 1, count = cols * rows;
  const rest = new Float32Array(count * 2), moved = new Float32Array(count * 2), weights = [];
  const NAMES = ['head', 'dome', 'hair', 'skirt', 'earL', 'earR', 'ribbon', 'browL', 'browR', 'chest', 'upper', 'puffL', 'puffR'];
  const w = Object.fromEntries(NAMES.map((name) => [name, new Float32Array(count)]));

  /** 找出頭髮的位置並柔化，讓頭髮擺動時不會拉到衣服 */
  function hairMask(image) {
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    context.drawImage(image, 0, 0, W, H);
    const data = context.getImageData(0, 0, W, H).data;
    let mask = new Float32Array(W * H), solid = new Float32Array(W * H);
    for (let i = 0; i < W * H; i++) {
      const [r, g, b, a] = [data[i * 4], data[i * 4 + 1], data[i * 4 + 2], data[i * 4 + 3]];
      const light = (r + g + b) / 3, y = i / W | 0;
      solid[i] = a > 40 ? 1 : 0;
      if (a > 40 && y < 372 && r - g > 13 && b > g - 7 && r >= b && light > 78 && light < 226) mask[i] = 1;
    }
    const blur = (source, radius) => {
      const across = new Float32Array(W * H), out = new Float32Array(W * H);
      for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
        let sum = 0;
        for (let k = -radius; k <= radius; k++) sum += source[y * W + clamp(x + k, 0, W - 1)];
        across[y * W + x] = sum / (radius * 2 + 1);
      }
      for (let x = 0; x < W; x++) for (let y = 0; y < H; y++) {
        let sum = 0;
        for (let k = -radius; k <= radius; k++) sum += across[clamp(y + k, 0, H - 1) * W + x];
        out[y * W + x] = sum / (radius * 2 + 1);
      }
      return out;
    };
    mask = blur(blur(mask, 4), 3);
    solid = blur(blur(solid, 4), 3); // 空白處不算，髮尾邊緣才不會變弱
    return (x, y) => {
      const i = clamp(Math.round(y), 0, H - 1) * W + clamp(Math.round(x), 0, W - 1);
      return step(0.25, 0.75, mask[i] / Math.max(0.08, solid[i]));
    };
  }

  function buildMesh(image) {
    const hairAt = hairMask(image);
    const index = [];
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const i = r * cols + c, x = Math.min(W, c * CELL), y = Math.min(H, r * CELL);
      rest[i * 2] = x;
      rest[i * 2 + 1] = y;
      if (r && c) index.push(i, i - 1, i - cols, i - 1, i - cols - 1, i - cols);
      const away = Math.abs(x - CX), hair = hairAt(x, y), side = x < CX ? 'L' : 'R';
      const neck = 1 - step(158, 188, y), long = hair * (1 - step(150, 310, y));
      w.head[i] = y < 152 ? 1 : mix(neck, Math.max(long, away < 74 ? neck * 0.6 : 0), step(24, 40, away));
      const nx = (x - CX) / 74, ny = (y - 100) / 92;
      w.dome[i] = Math.sqrt(Math.max(0, 1 - nx * nx - ny * ny)) * w.head[i];
      const front = away < 72 && y < 275;
      w.hair[i] = hair * (front ? 0.55 * step(150, 262, y) : step(140, 350, y));
      // 上臂：手肘附近跟著手勢移動，身體那一側不動
      const puff = (px, inner) => (1 - step(8, 52, Math.hypot(x - px, (y - 258) * 0.8))) * (1 - step(4, 20, inner));
      w.puffL[i] = puff(112, x - 118);
      w.puffR[i] = puff(CX * 2 - 112, CX * 2 - 118 - x);
      w.skirt[i] = Math.pow(clamp((y - 338) / 258), 1.4) * (1 - step(597, 650, y));
      // 離耳根越遠動得越多，髮箍的蕾絲不跟著動
      const base = (ex) => step(7, 34, ((160 - ex) * 46 + (32 - y) * 30) / 54.9) * (1 - step(66, 84, y));
      w.earL[i] = base(x);
      w.earR[i] = base(CX * 2 - x);
      w.ribbon[i] = step(84, 148, y) * (1 - step(151, 162, y)) * step(50, 58, away) * (1 - step(80, 90, away));
      const brow = (center) => Math.exp(-(((y - 92.5) / 4.6) ** 2)) * (1 - step(10, 17, Math.abs(x - center)));
      w.browL[i] = brow(168);
      w.browR[i] = brow(215.8);
      w.chest[i] = step(150, 215, y) * (1 - step(225, 335, y)) * (1 - step(62, 90, away));
      w.upper[i] = 1 - step(230, 600, y);
    }
    // 交界處的權重抹平，變形時邊緣才不會出現鋸齒
    for (const [name, times] of [['head', 3], ['hair', 3], ['skirt', 4]]) {
      for (let n = 0; n < times; n++) {
        const old = w[name].slice(), at = (r, c) => old[clamp(r, 0, rows - 1) * cols + clamp(c, 0, cols - 1)];
        for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
          w[name][r * cols + c] = at(r, c) / 4 + (at(r - 1, c) + at(r + 1, c) + at(r, c - 1) + at(r, c + 1)) / 8 + (at(r - 1, c - 1) + at(r - 1, c + 1) + at(r + 1, c - 1) + at(r + 1, c + 1)) / 16;
        }
      }
    }
    return new Uint16Array(index);
  }

  const springs = { hair: [46, 6.5], ribbon: [80, 7], skirt: [38, 6], ear: [120, 12] };
  for (const key in springs) springs[key] = { k: springs[key][0], c: springs[key][1], v: 0, s: 0 };
  function spring(name, goal, push, dt) {
    const s = springs[name];
    s.s += ((goal - s.v) * s.k - s.s * s.c + push) * dt;
    s.v = clamp(s.v + s.s * dt, -14, 14);
    return s.v;
  }

  // 視線先到，胸口、腰、裙襬依序跟上。以秒為單位，切換幀率不改變動作快慢。
  function followBody(dt) {
    const follow = (value, goal, seconds) => mix(value, goal, 1 - Math.exp(-dt / seconds));
    torso.x = follow(torso.x, state.x, 0.09);
    torso.y = follow(torso.y, state.y, 0.11);
    torso.waist = follow(torso.waist, torso.x, 0.09);
    torso.hem = follow(torso.hem, torso.waist, 0.12);
  }

  // 胸口稍轉、腰部移重心，腳底保持原位。網格和兩邊袖子共用同一套位移。
  function posture(y) {
    const waist = step(176, 355, y), hem = step(335, 490, y);
    const shift = mix(7.2 * torso.x, 3.2 * torso.waist, waist);
    const upper = step(112, 190, y) * (1 - step(260, 365, y));
    return {
      x: mix(shift, 1.4 * torso.hem, hem) * (1 - step(485, 720, y)),
      y: -torso.y * (3.4 - 2.6 * waist) * (1 - hem),
      roll: torso.x * 0.029 * upper,
      turn: torso.x * 0.014 * upper,
    };
  }

  function deform(time, dt, twitch, render) {
    const slow = sleeping ? 1.2 : 1.9, breath = Math.sin(time * slow);
    const tilt = (state.tilt + state.x * 2.4 + Math.sin(time * 0.7) * 0.8 + poise.tilt + (sleeping ? 5 : 0)) * Math.PI / 180;
    const yaw = state.x, pitch = state.y + state.nod;
    const turn = (tilt - (deform.tilt ?? tilt)) / Math.max(dt, 0.001), slide = (yaw - (deform.yaw ?? yaw)) / Math.max(dt, 0.001);
    deform.tilt = tilt;
    deform.yaw = yaw;
    const wind = Math.sin(time * 0.9) * 1.5 + Math.sin(time * 1.7 + 1) * 0.6;
    const hair = spring('hair', wind - yaw * 1.4, -turn * 90 - slide * 9, dt);
    const ribbon = spring('ribbon', Math.sin(time * 1.3) * 0.8, -turn * 110 - slide * 10, dt);
    const skirt = spring('skirt', Math.sin(time * 0.8 + 2) * 1.6 + (torso.hem - torso.waist) * 2, slide * 5, dt);
    const droop = { sad: 13, shy: 9, angry: 11, happy: -3, shock: -5 }[mood] || 0;
    const ear = spring('ear', sleeping ? 9 : droop, 0, dt) * Math.PI / 180;
    // 物理拆成小步時只在最後一步算整片網格、上傳頂點。
    if (!render) return;
    const cos = Math.cos(tilt) - 1, sin = Math.sin(tilt);
    const bounce = mood === 'happy' && !sleeping ? Math.abs(Math.sin(time * 4.2)) * 2.4 : 0;
    const browTilt = state.brow * 3.6, browLift = state.lift * 1.5;
    let pose;
    for (let i = 0; i < count; i++) {
      const x = rest[i * 2], y = rest[i * 2 + 1], h = w.head[i], d = w.dome[i], u = w.upper[i];
      if (i % cols === 0) pose = posture(y);
      let dx = 0, dy = 0;
      // 眉毛
      const bl = w.browL[i], br = w.browR[i];
      if (bl > 0.01) dy += bl * (-browLift + browTilt * (x - 168) / 11);
      if (br > 0.01) dy += br * (-browLift - browTilt * (x - 215.8) / 11);
      // 耳朵
      const el = w.earL[i], er = w.earR[i];
      if (el) { const a = -(ear + (twitchSide < 1 ? twitch : 0)) * el; dx -= (y - 74) * a; dy += (x - 148) * a; }
      if (er) { const a = (ear + (twitchSide > 0 ? twitch : 0)) * er; dx -= (y - 74) * a; dy += (x - 236) * a; }
      // 頭：以脖子為軸傾斜，加上轉頭的視差
      if (h) {
        dx += h * ((x - CX) * cos - (y - 172) * sin + yaw * 0.6) + d * yaw * 3.4;
        dy += h * ((x - CX) * sin + (y - 172) * cos - pitch * 1.2) - d * pitch * 3.8;
      }
      const f = w.hair[i];
      if (f) { dx += f * (hair + Math.sin(time * 1.5 + y * 0.03) * 0.7) * 1.15; dy -= f * Math.abs(hair) * 0.12; }
      const rb = w.ribbon[i];
      if (rb) dx += rb * ribbon * 0.9;
      const s = w.skirt[i];
      if (s) { dx += s * (skirt + Math.sin(time * 1.6 + x * 0.045) * 0.9); dy += s * Math.sin(time * 1.6 + x * 0.05) * 0.7; }
      // 呼吸與身體重心
      const c = w.chest[i];
      if (c) dy -= c * breath * 0.55;
      dx += u * poise.x + pose.x - pose.turn * Math.abs(x - CX);
      dy += pose.y + pose.roll * (x - CX);
      const pl = w.puffL[i], pr = w.puffR[i];
      if (pl) { dx += pl * arms[0].ex; dy += pl * arms[0].ey; }
      if (pr) { dx -= pr * arms[1].ex; dy += pr * arms[1].ey; }
      dy -= u * (breath * 1.1 + bounce + poise.lift) - (sleeping ? u * 1.5 : 0);
      moved[i * 2] = x + dx;
      moved[i * 2 + 1] = y + dy;
    }
    return { breath, x: poise.x, y: -(breath * 1.1 + bounce + poise.lift) + (sleeping ? 1.5 : 0) };
  }

  // ----------------- 手臂 -----------------
  // 袖子留在上臂，前臂繞手肘轉動，手掌繞手腕轉動。手臂彎起來時手肘會先伸出袖口，才不會從布料中間穿出來。都以畫面左邊那隻手為準，右邊用鏡射
  const SHOULDER = [118, 258], ELBOW = [101, 300], WRIST = [56, 398.9];
  const REACH = Math.hypot(WRIST[0] - ELBOW[0], WRIST[1] - ELBOW[1]);
  const AXIS = [(WRIST[0] - ELBOW[0]) / REACH, (WRIST[1] - ELBOW[1]) / REACH];
  const OUT = 22; // 手臂彎起來時，手肘伸出袖口多遠
  const UPPER = [-0.24, 0.971], UPPER_TURN = Math.atan2(-UPPER[0], UPPER[1]) * 180 / Math.PI; // 上臂的方向
  const REST = { a: 0, k: 1, h: 0, hand: 'rest' };
  /*
   * a：前臂角度，0 是自然下垂，156 是朝正上方，負值是往身體前面收
   * k：前臂長度（朝鏡頭彎時看起來比較短），h：手腕角度，hand：手勢，flat：手掌翻平的程度
   * lift：上臂抬起的程度，sway：來回擺動 [前臂幅度, 手腕幅度, 每秒次數]，both：兩手相同，turns：兩手輪流，other：另一隻手（單手動作時自然垂下）
   */
  const GESTURES = {
    wave: { a: 154, k: 1.06, h: 0, hand: 'open', sway: [9, 20, 1.25], lift: 1.7, other: REST, time: 3000 },
    cheer: { a: 148, k: 1.06, h: 4, hand: 'open', sway: [6, 9, 1.8], lift: 1.7, both: true, time: 2600 },
    paw: { a: 166, k: 1.06, h: -4, hand: 'curl', sway: [5, 12, 1.1], lift: 1.4, both: true, turns: true, time: 3000 },
    point: { a: 156, k: 1.06, h: 0, hand: 'point', sway: [4, 6, 0.9], other: REST, time: 2800 },
    think: { a: 186, k: 1.13, h: -30, hand: 'chin', sway: [1, 4, 0.45], lift: 2.7, other: REST, time: 3000 },
    cheek: { a: 178, k: 1.14, h: -10, hand: 'soft', sway: [1.2, 4, 0.6], lift: 2.5, other: REST, time: 3200 },
    heart: { a: 194, k: 1.05, h: 36, hand: 'back', sway: [1.2, 3, 0.55], lift: 2.1, other: REST, time: 3000 },
    fold: { a: -71, k: 1, h: -8, hand: 'fold', sway: [0.8, 2, 0.4], both: true, time: 3600 },
    startle: { a: 157, k: 0.96, h: 0, hand: 'open', sway: [1.5, 3, 4], both: true, quick: 1.7, time: 2000 },
    huff: { a: -10, k: 0.84, h: 4, hand: 'fist', sway: [4, 5, 3], both: true, turns: true, time: 2600 },
    offer: { a: 131, k: 0.76, h: -24, hand: 'open', flat: 0.88, sway: [5, 7, 0.7], both: true, time: 2600 },
  };
  const LETTER_MS = 190, LINE_GAP_MS = 450, MOST_LINES = 6; // 唸一個字大約多久；很長的回覆只配合前幾句
  const MOOD_GESTURE = { shy: 'cheek', happy: 'cheer', angry: 'huff', sad: 'fold', shock: 'startle' };
  // 依回覆裡的字挑動作，由上往下找第一個符合的
  const WORDS = [
    ['wave', /哈囉|你好(?=[，。！～呀啊\s]|$)|嗨|歡迎|回來啦|早安|晚安|掰掰|拜拜|再見|明天見|揮(?:揮)?手/],
    ['cheer', /加油|太好了|太棒|好耶|恭喜|成功|厲害|萬歲|耶[！!～]/],
    ['think', /想想|想一下|不知道|不確定|不記得|也許|好像|為什麼|歪(?:著)?頭|嗯…|唔/],
    ['heart', /沒關係|辛苦|謝謝|放心|陪你|陪著|委屈|休息|摸摸胸口/],
    ['point', /提醒|記得|第一|首先|其實|因為|所以|答案|重點|建議|告訴你|別忘/],
    ['paw', /喵|撒嬌|摸摸|抱抱|蹭|嘛[，。！～]|小魚|草莓/],
  ];
  function chooseGesture(text, feeling) {
    const strong = feeling === 'angry' || feeling === 'shock' || feeling === 'sad';
    if (strong) return MOOD_GESTURE[feeling];
    const found = WORDS.find(([, words]) => words.test(text));
    return found ? found[0] : MOOD_GESTURE[feeling] || 'offer';
  }

  const REST_TURN = Math.atan2(WRIST[1] - ELBOW[1], WRIST[0] - ELBOW[0]);
  const degree = 180 / Math.PI, LEAN = 90 - (180 - REST_TURN * 180 / Math.PI); // 垂下時前臂往外斜的角度
  const arms = [-1, 1].map((side) => ({
    side, x: WRIST[0] - ELBOW[0], y: WRIST[1] - ELBOW[1], vx: 0, vy: 0, // 手腕相對手肘的位置
    a: 0, k: 1, h: 0, vh: 0, bend: 0, vb: 0, // bend：指尖慢半拍的彎曲
    ex: 0, ey: 0, vex: 0, vey: 0, // 手肘跟著上臂移動
    hand: 'rest', turn: 1, flat: 1, goal: REST, span: 1,
  }));
  const poise = { tilt: 0, lift: 0, x: 0, vt: 0, vl: 0, vx: 0 }; // 身體與頭配合手勢的動作
  let gesture = null, gestureEnd = 0, gestureStart = 0, mainSide = 0;

  function perform(name, time) {
    wake();
    const next = GESTURES[name];
    if (next && next !== gesture) mainSide = 1 - mainSide; // 單手動作左右輪流
    if (next !== gesture) gestureStart = performance.now();
    gesture = next || null;
    gestureEnd = performance.now() + (time || (next ? next.time : 0));
  }

  let nextLine = 0; // 等著做下一句動作的計時器
  /** 逐句配合回覆做動作，回傳全部做完要多久（毫秒） */
  function act(text, feeling) {
    clearTimeout(nextLine);
    const lines = (text.match(/[^。！？!?…～\n]+[。！？!?…～\n]*/g) || [text]).slice(0, MOST_LINES);
    const times = lines.map((line) => Math.max(1500, line.length * LETTER_MS));
    const play = (i) => {
      perform(chooseGesture(lines[i], feeling), times[i] + LINE_GAP_MS + 170);
      if (i + 1 < lines.length) nextLine = setTimeout(play, times[i] + LINE_GAP_MS, i + 1);
    };
    play(0);
    return times.reduce((sum, time) => sum + time + LINE_GAP_MS, 0);
  }

  function moveArms(now, dt) {
    if (gesture && (now > gestureEnd || sleeping)) {
      gesture = null;
      wake();
    }
    const pose = sleeping ? GESTURES.fold : gesture;
    const seconds = (now - gestureStart) / 1000;
    const pull = (value, speed, to, stiff, damp) => speed + ((to - value) * stiff - speed * damp) * dt;
    // 到位之後才開始擺動，幅度稍有變化才不像機器
    const strength = pose ? step(0.3, 0.8, seconds) * (0.86 + 0.14 * Math.sin(seconds * 1.7 + 0.6)) * (sleeping ? 0.4 : 1) : 0;
    let raised = 0, beat = 0;
    arms.forEach((arm, index) => {
      const leading = pose && (pose.both || index === mainSide);
      const goal = !pose ? REST : leading ? pose : pose.other;
      const second = index !== mainSide;
      const phase = leading ? seconds * pose.sway[2] * Math.PI * 2 - (second ? (pose.turns ? Math.PI : 0.35) : 0) : 0;
      const swing = leading ? Math.sin(phase) * strength : 0, late = leading ? Math.sin(phase - 0.9) * strength : 0;
      if (goal !== arm.goal) {
        arm.goal = goal;
        arm.span = 0;
      }
      const idle = goal === REST ? 0.8 + Math.sin(now / 1000 * 1.9) * 0.5 : 0;
      const aim = REST_TURN + (goal.a + (leading ? swing * pose.sway[0] : 0) + idle) / degree;
      const tx = Math.cos(aim) * REACH * goal.k, ty = Math.sin(aim) * REACH * goal.k;
      const far = Math.hypot(tx - arm.x, ty - arm.y);
      arm.span = Math.max(arm.span, far);
      // 手腕走直線、手肘彎曲，看起來就是從身體前面抬手；兩手差一點點時間
      const quick = (goal.quick || 1) * (second ? 0.84 : 1);
      arm.vx = pull(arm.x, arm.vx, tx, 78 * quick, 12.5 * Math.sqrt(quick)); arm.x += arm.vx * dt;
      arm.vy = pull(arm.y, arm.vy, ty, 78 * quick, 12.5 * Math.sqrt(quick)); arm.y += arm.vy * dt;
      const near = Math.hypot(arm.x, arm.y), px = arm.x - Math.max(0, 46 - near) * 0.55;
      let a = (Math.atan2(arm.y, px) - REST_TURN) * degree;
      a = ((a + 110) % 360 + 360) % 360 - 110;
      const spin = clamp((a - arm.a) / Math.max(dt, 0.004), -500, 500);
      arm.a = a;
      arm.k = Math.max(0.27, Math.hypot(px, arm.y) / REACH);
      // 手腕、指尖依序慢半拍
      const h = goal.h + (leading ? late * pose.sway[1] : 0);
      arm.vh = pull(arm.h, arm.vh, h - clamp(spin * 0.05, -24, 24), 130, 14); arm.h += arm.vh * dt;
      arm.vb = pull(arm.bend, arm.vb, clamp(-(spin + arm.vh) * 0.13, -30, 30), 110, 12); arm.bend += arm.vb * dt;
      const up = (1 - step(-80, 20, arm.y)) * (goal.lift || 0.8);
      arm.vex = pull(arm.ex, arm.vex, -up * 3 + swing * 1.4 * up, 60, 10); arm.ex += arm.vex * dt;
      arm.vey = pull(arm.ey, arm.vey, -up * 9 - (goal === GESTURES.huff ? 7 : 0) + late * 1.2 * up, 60, 10); arm.ey += arm.vey * dt;
      raised += up * arm.side;
      if (!second) beat = late;
      // 換手勢時像翻手一樣先變窄再展開
      if (arm.hand !== goal.hand && far < Math.max(60, arm.span * 0.55)) {
        arm.turn -= dt * 9;
        if (arm.turn <= 0.55) { arm.hand = goal.hand; arm.turn = 0.55; }
      } else arm.turn = Math.min(1, arm.turn + dt * 7);
      arm.flat += ((goal.flat || 1) - arm.flat) * Math.min(1, dt * 9);
    });
    // 舉手那一側的身體微微上提，頭也跟著歪一點
    const moving = pose && !sleeping ? 1 : 0;
    poise.vt = pull(poise.tilt, poise.vt, raised * 2.6 + beat * 0.9 * moving, 45, 9); poise.tilt += poise.vt * dt;
    poise.vl = pull(poise.lift, poise.vl, moving * (1.2 + beat * 0.8), 70, 9); poise.lift += poise.vl * dt;
    poise.vx = pull(poise.x, poise.vx, raised * 1.4 + beat * 0.7 * moving, 40, 8); poise.x += poise.vx * dt;
  }

  // 二維矩陣 [a, b, c, d, e, f]：x' = ax + cy + e，y' = bx + dy + f
  const times = (m, n) => [m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3], m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]];
  const shift = (x, y) => [1, 0, 0, 1, x, y];
  const rotate = (degree) => { const r = degree * Math.PI / 180, c = Math.cos(r), s = Math.sin(r); return [c, s, -s, c, 0, 0]; };
  const chain = (...list) => list.reduce(times);

  const ROWS = 7; // 手掌切成幾段，才能彎
  const quads = new Float32Array((4 * 6 + ROWS * 6) * 2 * 5);
  function placeArms(body) {
    let at = 0;
    quads.fill(0);
    const corner = (matrix, sprite, px, py, p, q, alpha) => {
      quads[at++] = matrix[0] * px + matrix[2] * py + matrix[4];
      quads[at++] = matrix[1] * px + matrix[3] * py + matrix[5];
      quads[at++] = (sprite.u + sprite.w * p) / SPRITES.width;
      quads[at++] = (sprite.v + sprite.h * q) / SPRITES.height;
      quads[at++] = alpha;
    };
    const SQUARE = [[0, 0], [1, 0], [0, 1], [0, 1], [1, 0], [1, 1]];
    const put = (name, matrix, alpha) => {
      const sprite = SPRITES[name];
      for (const [p, q] of SQUARE) corner(matrix, sprite, sprite.x + sprite.w * p, sprite.y + sprite.h * q, p, q, alpha);
    };
    // 沿著手掌逐段彎曲，越靠近指尖彎越多
    const putBent = (name, matrix, cx, wristY, bend) => {
      const sprite = SPRITES[name], out = wristY > sprite.y + sprite.h / 2 ? -1 : 1, line = [];
      const from = out < 0 ? sprite.y + sprite.h : sprite.y, size = sprite.h / ROWS;
      let x = cx, y = wristY;
      for (let i = 0; i <= ROWS; i++) {
        const own = from + out * size * i, along = (own - wristY) * out;
        const turn = bend / degree * Math.pow(clamp(along / 55), 1.4);
        if (along <= 0) { x = cx; y = own; } else {
          const go = Math.min(size, along);
          x += -Math.sin(turn) * go * out; y += Math.cos(turn) * go * out;
        }
        line.push([x, y, Math.cos(turn), Math.sin(turn), (own - sprite.y) / sprite.h]);
      }
      for (let i = 0; i < ROWS; i++) {
        for (const [p, q] of SQUARE) {
          const [mx, my, c, s, v] = line[i + q], wide = sprite.x + sprite.w * p - cx;
          corner(matrix, sprite, mx + c * wide, my + s * wide, p, v, 1);
        }
      }
    };
    for (const arm of arms) {
      const bent = step(14, 60, Math.abs(arm.a)), up = step(90, 140, arm.a);
      const pose = posture(SHOULDER[1]);
      const offset = (CX - SHOULDER[0]) * arm.side;
      const x = body.x + pose.x - pose.turn * Math.abs(offset);
      const y = body.y + pose.y + pose.roll * offset;
      const base = chain(arm.side < 0 ? shift(x, y) : [-1, 0, 0, 1, CX * 2 + x, y], shift(arm.ex, arm.ey));
      // 上臂抬起時袖子跟著往外轉一點，手肘位置也跟著動
      const sleeve = chain(base, shift(...SHOULDER), rotate(-arm.ey * 0.7), [1 - 0.14 * bent * (up + step(158, 176, arm.a)), 0, 0, 1, 0, 0], shift(-SHOULDER[0], -SHOULDER[1]));
      const ex = ELBOW[0] + UPPER[0] * OUT * bent, ey = ELBOW[1] + UPPER[1] * OUT * bent;
      const elbow = shift(sleeve[0] * ex + sleeve[2] * ey + sleeve[4], sleeve[1] * ex + sleeve[3] * ey + sleeve[5]);
      const joint = chain(elbow, [arm.side < 0 ? 1 : -1, 0, 0, 1, 0, 0], rotate(arm.a));
      // 沿著前臂方向縮短
      const [ax, ay] = AXIS, s = arm.k - 1;
      const squeeze = [1 + s * ax * ax, s * ax * ay, s * ax * ay, 1 + s * ay * ay, 0, 0];
      const fore = chain(joint, squeeze, shift(-ELBOW[0], -ELBOW[1]));
      const wrist = chain(joint, shift(AXIS[0] * REACH * arm.k, AXIS[1] * REACH * arm.k));
      const wide = arm.turn * arm.flat, long = 0.7 + 0.3 * step(0.3, 0.62, arm.k);
      const flip = chain(rotate(LEAN), [wide, 0, 0, long, 0, 0], rotate(-LEAN));
      const raised = arm.hand !== 'rest', front = arm.y < -14; // 舉起來時前臂在袖子前面
      const hand = raised
        ? chain(wrist, rotate(arm.h), flip, rotate(180 + LEAN), [1.12, 0, 0, 1.12, 0, 0], shift(-40, -73))
        : chain(wrist, rotate(arm.h), flip, shift(-WRIST[0], -WRIST[1]));
      const drawFore = () => {
        if (raised) putBent(arm.hand, hand, 40, 73, arm.bend); // 重畫的手掌塞進袖口裡
        put('fore', fore, 1);
      };
      if (bent > 0) put('upper', chain(elbow, [arm.side < 0 ? 1 : -1, 0, 0, 1, 0, 0], rotate(UPPER_TURN - arm.ey * 0.7), [clamp(arm.k, 0.6, 1), 0, 0, 1, 0, 0]), 1);
      if (!front) drawFore();
      put('sleeve', sleeve, 1);
      if (front) drawFore();
      else put('lower', fore, 1 - step(3, 9, Math.abs(arm.a))); // 自然垂下時就是原畫
      if (!raised) putBent('rest', hand, WRIST[0], WRIST[1], arm.bend);
    }
  }

  // ----------------- 繪圖 -----------------
  let gl, uniforms, buffer, indexCount = 0, faceTexture, main, limbs;
  function setup(image) {
    const index = buildMesh(image);
    indexCount = index.length;
    gl = view3d.getContext('webgl2', {
      alpha: true, premultipliedAlpha: true, antialias: true, preserveDrawingBuffer: true
    });
    if (!gl) throw new Error('WebGL2 unavailable');
    const compile = (type, source) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      return shader;
    };
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, `#version 300 es
      in vec2 rest; in vec2 moved; uniform vec4 fit; out vec2 at;
      void main() { at = rest; gl_Position = vec4(moved * fit.xy + fit.zw, 0., 1.); }`));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, `#version 300 es
      precision highp float; in vec2 at; uniform sampler2D art, face; uniform vec4 box; out vec4 color;
      void main() {
        color = texture(art, at / vec2(${W}., ${H}.));
        vec2 f = (at - box.xy) / box.zw;
        if (all(greaterThan(f, vec2(0.))) && all(lessThan(f, vec2(1.)))) {
          vec4 top = texture(face, f);
          color = top + color * (1. - top.a);
        }
      }`));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    main = { program, vao: gl.createVertexArray() };
    gl.bindVertexArray(main.vao);
    uniforms = { fit: gl.getUniformLocation(program, 'fit') };
    gl.uniform4f(gl.getUniformLocation(program, 'box'), FACE.x, FACE.y, FACE.w, FACE.h);
    gl.uniform1i(gl.getUniformLocation(program, 'face'), 1);
    const attribute = (name, data, usage) => {
      const id = gl.createBuffer(), where = gl.getAttribLocation(program, name);
      gl.bindBuffer(gl.ARRAY_BUFFER, id);
      gl.bufferData(gl.ARRAY_BUFFER, data, usage);
      gl.enableVertexAttribArray(where);
      gl.vertexAttribPointer(where, 2, gl.FLOAT, false, 0, 0);
      return id;
    };
    attribute('rest', rest, gl.STATIC_DRAW);
    buffer = attribute('moved', moved, gl.DYNAMIC_DRAW);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, index, gl.STATIC_DRAW);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    const texture = (unit) => {
      const id = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, id);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      return id;
    };
    texture(0);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
    gl.generateMipmap(gl.TEXTURE_2D);
    faceTexture = texture(1);
    texture(2);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, parts);
    gl.generateMipmap(gl.TEXTURE_2D);
    limbs = { program: gl.createProgram(), vao: gl.createVertexArray(), buffer: gl.createBuffer() };
    gl.attachShader(limbs.program, compile(gl.VERTEX_SHADER, `#version 300 es
      in vec2 point; in vec3 look; uniform vec4 fit; out vec3 at;
      void main() { at = look; gl_Position = vec4(point * fit.xy + fit.zw, 0., 1.); }`));
    gl.attachShader(limbs.program, compile(gl.FRAGMENT_SHADER, `#version 300 es
      precision highp float; in vec3 at; uniform sampler2D parts; out vec4 color;
      void main() { color = texture(parts, at.xy) * at.z; }`));
    gl.linkProgram(limbs.program);
    if (!gl.getProgramParameter(limbs.program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(limbs.program));
    gl.useProgram(limbs.program);
    gl.uniform1i(gl.getUniformLocation(limbs.program, 'parts'), 2);
    limbs.fit = gl.getUniformLocation(limbs.program, 'fit');
    gl.bindVertexArray(limbs.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, limbs.buffer);
    gl.bufferData(gl.ARRAY_BUFFER, quads.byteLength, gl.DYNAMIC_DRAW);
    for (const [name, size, offset] of [['point', 2, 0], ['look', 3, 8]]) {
      const where = gl.getAttribLocation(limbs.program, name);
      gl.enableVertexAttribArray(where);
      gl.vertexAttribPointer(where, size, gl.FLOAT, false, 20, offset);
    }
    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    drawn = '';
    ready = true;
  }

  function resize() {
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(window.innerWidth * ratio)), height = Math.max(1, Math.round(window.innerHeight * ratio));
    if (view3d.width === width && view3d.height === height) return;
    for (const canvas of [view3d, marks]) { canvas.width = width; canvas.height = height; }
    if (gl) gl.viewport(0, 0, width, height);
  }

  /** 生氣記號與 Zzz 畫在最上層 */
  function drawMarks(scale, left, top, breath) {
    const needed = !gl || sleeping || mood === 'angry';
    if (!needed && !marksVisible) return;
    marksVisible = needed;
    pen.setTransform(1, 0, 0, 1, 0, 0);
    pen.clearRect(0, 0, marks.width, marks.height);
    if (!gl) { // 顯示卡暫時中斷時使用同一套原畫，表情與視線仍可更新。
      left += torso.x * 5 * scale;
      top -= torso.y * 2 * scale;
      pen.setTransform(scale, 0, 0, scale, left, top);
      pen.drawImage(art, 0, 0, W, H);
      pen.drawImage(face, FACE.x, FACE.y, FACE.w, FACE.h);
      for (const [name, mirror] of [['lower', 1], ['sleeve', 1], ['rest', 1], ['lower', -1], ['sleeve', -1], ['rest', -1]]) {
        const { x, y, w: wide, h: tall, u, v } = SPRITES[name];
        pen.setTransform(scale * mirror, 0, 0, scale, left + (mirror < 0 ? CX * 2 * scale : 0), top);
        pen.drawImage(parts, u * 3, v * 3, wide * 3, tall * 3, x, y, wide, tall);
      }
      pen.setTransform(1, 0, 0, 1, 0, 0);
    }
    if (!sleeping && mood !== 'angry') return;
    pen.setTransform(scale, 0, 0, scale, left, top);
    if (sleeping) {
      pen.fillStyle = '#9a7bb0';
      pen.strokeStyle = '#fff';
      pen.lineJoin = 'round';
      pen.globalAlpha = 0.86 + breath * 0.14;
      for (const [text, size, x, y] of [['z', 20, 268, 66], ['Z', 28, 284, 44]]) {
        pen.font = `700 ${size}px "Segoe UI", sans-serif`;
        pen.lineWidth = 3.5;
        pen.strokeText(text, x, y - breath * 3);
        pen.fillText(text, x, y - breath * 3);
      }
      pen.globalAlpha = 1;
    } else {
      pen.translate(247, 66);
      pen.lineCap = 'round';
      for (const [color, width] of [['#fff', 6.5], ['#d6455b', 3.4]]) {
        pen.strokeStyle = color;
        pen.lineWidth = width;
        pen.beginPath();
        for (const [a, b] of [[-1, -1], [1, -1], [-1, 1], [1, 1]]) {
          pen.moveTo(9 * a, 3 * b);
          pen.quadraticCurveTo(3 * a, 3 * b, 3 * a, 9 * b);
        }
        pen.stroke();
      }
    }
  }

  function advance(now, dt, goal, twitch, render) {
    const ease = 1 - Math.exp(-dt * 10);
    state.x += ((sleeping ? 0.15 : target.x) - state.x) * ease;
    state.y += ((sleeping ? 0 : target.y) - state.y) * ease;
    followBody(dt);
    for (const key of KEYS) state[key] += (goal[key] - state[key]) * ease;
    moveArms(now, dt);
    return deform(now / 1000, dt, twitch, render && gl);
  }

  function frame(now) {
    frameId = null;
    if (!visible || !ready) return;
    if (!forcePaint && now - last < interval - 4) return requestFrame();
    forcePaint = false;
    const time = now / 1000;
    const goal = { ...FACES[''], ...(sleeping ? { eye: 0, nod: -0.9, curve: 0.6 } : FACES[mood]) };
    if (now > nextBlink) { blinkStart = now; nextBlink = now + 2200 + Math.random() * 3800; }
    if (now > nextTwitch) { twitchStart = now; twitchSide = Math.floor(Math.random() * 3) - 1 || 1; nextTwitch = now + 3500 + Math.random() * 6000; }
    const passed = now - blinkStart;
    const blink = passed < 170 && mood !== 'shock' ? Math.abs(1 - passed / 85) : 1;
    const twitch = now - twitchStart < 340 ? Math.sin((now - twitchStart) / 340 * Math.PI * 2) * 0.12 : 0;
    const talk = getMouth();
    // 待機間隔較長時分步更新彈簧，只在最後一步算網格。從隱藏狀態回來不補整段動畫。
    const elapsed = clamp(now - last, 0, 200);
    const steps = Math.max(1, Math.ceil((elapsed - 0.1) / (1000 / 30)));
    const stepMs = elapsed / steps;
    let body;
    for (let i = steps - 1; i >= 0; i--) {
      body = advance(now - i * stepMs, stepMs / 1000, goal, twitch, i === 0);
    }
    last = now;
    const mouth = Math.max(sleeping ? 0 : state.open * (talk ? 0.35 : 1), talk * 0.85);
    const eye = state.eye * blink;
    const gazeX = sleeping ? state.x : mix(state.x, target.x, 0.24);
    const gazeY = sleeping ? state.y : mix(state.y, target.y, 0.24);
    const changed = drawFace(eye, mouth, clamp(gazeX + state.lookX, -1, 1), clamp(gazeY + state.lookY, -1, 1), time);
    if (gl) placeArms(body);

    resize();
    const scale = view3d.height / VISIBLE * view.zoom / 100;
    const left = view3d.width / 2 - CX * scale + view3d.width * view.x / 100, top = 4 * scale - view3d.height * view.y / 100;
    if (gl) paint(changed, scale, left, top);
    drawMarks(scale, left, top, gl ? body.breath : Math.sin(time * (sleeping ? 1.2 : 1.9)));
    if (gl && view3d.hidden) view3d.hidden = false;
    if (speaking || talk || gesture || mood || now < activeUntil || passed < 170 || now - twitchStart < 340) {
      requestFrame();
    } else {
      // 待機時不跟著螢幕每次刷新喚醒網頁。預留幾毫秒等垂直同步，並扣除這格的繪圖時間。
      const idle = background ? 200 : gameIdle ? 100 : 50;
      const due = Math.min(now + Math.max(interval, idle), nextBlink, nextTwitch);
      waitId = setTimeout(() => {
        waitId = null;
        requestFrame();
      }, Math.max(0, due - performance.now() - 3));
    }
  }

  function paint(changed, scale, left, top) {
    if (changed) {
      gl.activeTexture(gl.TEXTURE1);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, face);
      gl.generateMipmap(gl.TEXTURE_2D);
    }
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    const fit = [2 * scale / view3d.width, -2 * scale / view3d.height, 2 * left / view3d.width - 1, 1 - 2 * top / view3d.height];
    gl.useProgram(main.program);
    gl.bindVertexArray(main.vao);
    gl.uniform4f(uniforms.fit, ...fit);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, moved);
    gl.drawElements(gl.TRIANGLES, indexCount, gl.UNSIGNED_SHORT, 0);
    gl.useProgram(limbs.program);
    gl.bindVertexArray(limbs.vao);
    gl.uniform4f(limbs.fit, ...fit);
    gl.bindBuffer(gl.ARRAY_BUFFER, limbs.buffer);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, quads);
    gl.drawArrays(gl.TRIANGLES, 0, quads.length / 5);
  }

  const art = new Image(), parts = new Image();
  function initRenderer() {
    try {
      setup(art);
    } catch (error) {
      console.warn('[Builtin] ' + error.message);
      gl = null;
      ready = true;
    }
    refresh();
  }
  Promise.all([art, parts].map((image) => new Promise((done) => { image.onload = done; }))).then(initRenderer);
  art.src = window.CATGIRL_ART;
  parts.src = window.CATGIRL_PARTS;
  window.addEventListener('resize', refresh);
  view3d.addEventListener('webglcontextlost', (event) => {
    event.preventDefault();
    gl = null;
    view3d.hidden = true;
    refresh();
    if (visible && ready) {
      const scale = view3d.height / VISIBLE * view.zoom / 100;
      drawMarks(scale, view3d.width * (0.5 + view.x / 100) - CX * scale, 4 * scale - view3d.height * view.y / 100, 0);
    }
  });
  view3d.addEventListener('webglcontextrestored', initRenderer);

  const api = window.BuiltinCharacter = {
    show(on) {
      if (on === visible) return;
      visible = on;
      host.style.display = on ? 'block' : 'none';
      if (on) {
        wake();
        last = performance.now();
        refresh();
      } else {
        clearTimeout(waitId);
        waitId = null;
        cancelAnimationFrame(frameId);
        frameId = null;
        clearTimeout(nextLine);
        gesture = null;
      }
    },
    setView(value) { view = value; refresh(); },
    setFocus(x, y) {
      if (!gameIdle && (target.x !== x || target.y !== y)) wake();
      target = { x, y };
    },
    setMood(value) { mood = value || ''; wake(); },
    setSpeaking(value) { speaking = value; wake(); },
    setBackground(value) { background = value; if (!value) refresh(); },
    setGameIdle(value) {
      if (gameIdle === value) return;
      gameIdle = value;
      refresh();
    },
    setSleeping(value) {
      wake();
      sleeping = value;
      if (!value) return;
      clearTimeout(nextLine);
      gestureStart = performance.now();
    },
    /** 只有情緒、沒有文字時的動作，例如被摸頭 */
    react(feeling, time) {
      clearTimeout(nextLine);
      perform(MOOD_GESTURE[feeling], time);
    },
    act,
    ponder(on) {
      clearTimeout(nextLine);
      perform(on ? 'think' : null, on ? 60000 : 0);
    },
    setFps(fps) {
      if (interval !== 1000 / fps) {
        interval = 1000 / fps;
        refresh();
      }
    },
    set mouth(reader) { getMouth = reader; },
  };
})();
