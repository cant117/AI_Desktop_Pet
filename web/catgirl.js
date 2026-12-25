/*
 * 內建角色：原創貓耳少女。
 * 以向量零件組成，並用程式模擬 Live2D 的動態：頭部視差、視線、眨眼、嘴型、
 * 呼吸，以及頭髮、耳朵、尾巴的彈性擺動。不含任何外部素材，可以自由散布。
 */
(function () {
  const HAIR = '#C9B6D6', HAIR_DARK = '#A48DB8', HAIR_LINE = '#6F5A86', HAIR_LIGHT = '#EADFF2';
  const SKIN = '#FFEBE1', SKIN_SHADE = '#F6CDBF', SKIN_LINE = '#B9776B';
  const CLOTH = '#FFFBFA', CLOTH_SHADE = '#E6DCE6', NAVY = '#4A4468', NAVY_DARK = '#37324F';
  const ROSE = '#D65F82', ROSE_DARK = '#A9405F', GOLD = '#F0C04E', INK = '#40304A';

  /** 髮束：從髮根兩點收到一個髮尾 */
  function lock(ax, ay, bx, by, tx, ty, bend = 0) {
    const my = (ay + by) / 2 + (ty - (ay + by) / 2) * 0.55;
    return `M${ax} ${ay}C${ax - 4 + bend} ${my} ${tx - 9 + bend} ${ty - 24} ${tx} ${ty}` +
      `C${tx + 7 + bend} ${ty - 26} ${bx + 4 + bend} ${my} ${bx} ${by}Z`;
  }
  const hair = (id, d, x, y, fill = HAIR) =>
    `<g data-swing="${id}" data-x="${x}" data-y="${y}"><path d="${d}" fill="${fill}" stroke="${HAIR_LINE}" stroke-width="2.6" stroke-linejoin="round"/></g>`;

  function ear(side) {
    const m = side < 0 ? '' : ' transform="translate(460 0) scale(-1 1)"';
    return `<g data-ear="${side}"><g${m}>
      <path d="M136 118C122 84 118 46 126 22C152 32 184 56 200 82Z" fill="${HAIR}" stroke="${HAIR_LINE}" stroke-width="3" stroke-linejoin="round"/>
      <path d="M145 104C135 80 132 58 136 42C154 50 172 64 183 81Z" fill="#F7B9C6"/>
      <path d="M150 108C146 92 148 80 152 70C156 82 160 88 166 92C166 84 168 78 171 74C176 84 180 88 188 92Z" fill="${HAIR_LIGHT}"/>
    </g></g>`;
  }

  function eye(id, cx) {
    return `<g transform="translate(${cx} 200)">
      <clipPath id="clip-${id}"><path data-lid="${id}"/></clipPath>
      <g data-eyeball="${id}" clip-path="url(#clip-${id})">
        <rect x="-32" y="-34" width="64" height="66" fill="#FFFDFB"/>
        <rect x="-32" y="-34" width="64" height="15" fill="#D9CBDD" opacity=".75"/>
        <g data-iris>
          <ellipse rx="17.5" ry="22.5" fill="url(#iris)" stroke="#7A3E22" stroke-width="2.4"/>
          <ellipse cy="1" rx="7" ry="11" fill="#4A2417"/>
          <path d="M-12 9Q0 24 12 9Q8 19 0 20.5Q-8 19 -12 9Z" fill="#FFE9A8" opacity=".9"/>
          <ellipse cx="-6.5" cy="-10" rx="5.6" ry="7" fill="#fff"/>
          <circle cx="7" cy="7" r="3.2" fill="#fff" opacity=".9"/>
        </g>
      </g>
      <path data-lash="${id}" fill="none" stroke="${INK}" stroke-width="6" stroke-linecap="round"/>
      <path data-under="${id}" fill="none" stroke="${SKIN_LINE}" stroke-width="1.8" stroke-linecap="round" opacity=".65"/>
    </g>`;
  }

  const arm = (side) => `<g data-arm="${side}"${side > 0 ? ' transform="translate(460 0) scale(-1 1)"' : ''}><g data-arm-in>
      <path d="M166 372C158 392 152 408 150 421C146 432 148 442 157 444C167 445 172 436 173 425C178 408 184 392 188 378Z" fill="${SKIN}" stroke="${SKIN_LINE}" stroke-width="2.2"/>
      <path d="M190 312C170 316 158 344 154 372C160 384 184 388 194 380C200 360 204 336 206 318Z" fill="${CLOTH}" stroke="${NAVY_DARK}" stroke-width="2.6" stroke-linejoin="round"/>
      <path d="M154 370C160 384 184 388 194 379L193 388C182 396 160 392 152 380Z" fill="${NAVY}" stroke="${NAVY_DARK}" stroke-width="2"/>
      <path d="M176 330C168 344 165 356 164 370" stroke="${CLOTH_SHADE}" stroke-width="4" fill="none" stroke-linecap="round"/>
    </g></g>`;

  const leg = (x) => `<g>
      <path d="M${x - 15} 440L${x - 12} 520L${x + 12} 520L${x + 15} 440Z" fill="${SKIN}" stroke="${SKIN_LINE}" stroke-width="2.2"/>
      <path d="M${x - 14} 474L${x - 12} 522L${x + 12} 522L${x + 14} 474Q${x} 480 ${x - 14} 474Z" fill="${CLOTH}" stroke="${NAVY_DARK}" stroke-width="2.2"/>
      <path d="M${x - 14} 480Q${x} 486 ${x + 14} 480" stroke="${ROSE}" stroke-width="3" fill="none"/>
      <path d="M${x - 15} 518Q${x} 510 ${x + 15} 518L${x + 17} 533Q${x} 540 ${x - 17} 533Z" fill="${NAVY}" stroke="${NAVY_DARK}" stroke-width="2.2"/>
    </g>`;

  const markup = `
    <defs>
      <linearGradient id="iris" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8E4A1E"/><stop offset=".5" stop-color="#E39A2D"/><stop offset="1" stop-color="#FFD867"/></linearGradient>
      <linearGradient id="hair-back" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${HAIR_DARK}"/><stop offset="1" stop-color="#DDA9C2"/></linearGradient>
      <linearGradient id="hair-side" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${HAIR}"/><stop offset=".6" stop-color="${HAIR}"/><stop offset="1" stop-color="#EBBBCF"/></linearGradient>
      <radialGradient id="blush"><stop offset="0" stop-color="#F58CA0" stop-opacity=".8"/><stop offset="1" stop-color="#F58CA0" stop-opacity="0"/></radialGradient>
    </defs>
    <g data-part="tail">
      <path data-tail="line" fill="none" stroke="${HAIR_LINE}" stroke-width="25" stroke-linecap="round"/>
      <path data-tail="fill" fill="none" stroke="${HAIR}" stroke-width="20" stroke-linecap="round"/>
      <path data-tail="tip" fill="none" stroke="#EBBBCF" stroke-width="20" stroke-linecap="round"/>
    </g>
    <g data-part="hairBack">
      ${hair('backL', 'M138 150C108 230 104 320 118 398C124 390 130 388 136 384C138 396 144 404 152 410C156 398 164 392 172 388C176 398 186 404 196 406C206 330 210 240 214 150Z', 170, 160, 'url(#hair-back)')}
      ${hair('backR', 'M322 150C352 230 356 320 342 398C336 390 330 388 324 384C322 396 316 404 308 410C304 398 296 392 288 388C284 398 274 404 264 406C254 330 250 240 246 150Z', 290, 160, 'url(#hair-back)')}
      <path d="M190 200H270V392Q230 408 190 392Z" fill="#B99BC4"/>
    </g>
    <g data-part="body">
      ${leg(208)}${leg(252)}
      <g data-skirt>
        <path d="M190 378C176 404 160 432 150 456C176 472 284 472 310 456C300 432 284 404 270 378Z" fill="${NAVY}" stroke="${NAVY_DARK}" stroke-width="3" stroke-linejoin="round"/>
        <path d="M204 384L184 464M222 384L214 467M240 384L247 467M257 384L277 464" stroke="${NAVY_DARK}" stroke-width="2.6"/>
        <path d="M153 449C180 463 280 463 307 449" fill="none" stroke="${ROSE}" stroke-width="3.4"/>
      </g>
      <path d="M216 262H244V306Q230 320 216 306Z" fill="${SKIN_SHADE}" stroke="${SKIN_LINE}" stroke-width="2"/>
      <path d="M192 310C206 302 254 302 268 310C274 334 272 360 272 384C250 392 210 392 188 384C188 360 186 334 192 310Z" fill="${CLOTH}" stroke="${NAVY_DARK}" stroke-width="2.6"/>
      <path d="M194 352C196 366 196 376 194 384M266 352C264 366 264 376 266 384" stroke="${CLOTH_SHADE}" stroke-width="5" fill="none" stroke-linecap="round"/>
      ${arm(-1)}${arm(1)}
      <path d="M212 300C200 302 188 308 180 318C192 336 212 346 230 352C248 346 268 336 280 318C272 308 260 302 248 300L230 332Z" fill="${NAVY}" stroke="${NAVY_DARK}" stroke-width="2.6" stroke-linejoin="round"/>
      <path d="M190 319C202 332 216 339 230 344C244 339 258 332 270 319" fill="none" stroke="${CLOTH}" stroke-width="2.4"/>
      <g data-swing="bow" data-x="230" data-y="340">
        <path d="M226 344L212 384L224 380L231 350ZM234 344L248 384L236 380L229 350Z" fill="${ROSE_DARK}" stroke="${ROSE_DARK}" stroke-width="2" stroke-linejoin="round"/>
        <path d="M230 342C214 324 200 326 198 338C196 352 212 360 230 346C248 360 264 352 262 338C260 326 246 324 230 342Z" fill="${ROSE}" stroke="${ROSE_DARK}" stroke-width="2.6" stroke-linejoin="round"/>
        <circle cx="230" cy="345" r="8.5" fill="${GOLD}" stroke="#9A6B1B" stroke-width="2.2"/>
        <path d="M224 347H236M230 347V352" stroke="#9A6B1B" stroke-width="2"/>
      </g>
    </g>
    <g data-part="head">
      <g data-depth="-4">${ear(-1)}${ear(1)}</g>
      <g data-depth="0">
        <path d="M146 166C146 212 156 238 186 258C206 270 222 276 230 276C238 276 254 270 274 258C304 238 314 212 314 166C312 96 148 96 146 166Z" fill="${SKIN}" stroke="${SKIN_LINE}" stroke-width="2.6"/>
        <path d="M148 150C170 188 290 188 312 150L312 130H148Z" fill="${SKIN_SHADE}" opacity=".7"/>
      </g>
      <g data-depth="6">
        <ellipse data-blush cx="172" cy="233" rx="20" ry="11" fill="url(#blush)"/>
        <ellipse data-blush cx="288" cy="233" rx="20" ry="11" fill="url(#blush)"/>
        <g data-blush-lines stroke="#E8748C" stroke-width="2.2" stroke-linecap="round"><path d="M163 236l4-7M171 237l4-7M179 236l4-7M277 236l4-7M285 237l4-7M293 236l4-7"/></g>
        ${eye('L', 188)}${eye('R', 272)}
        <g data-tears fill="#9AD3F3" stroke="#6FB3DB" stroke-width="1.4"><path d="M176 226c-8 12-8 19 0 19s8-7 0-19zM284 226c-8 12-8 19 0 19s8-7 0-19z"/></g>
      </g>
      <g data-depth="8">
        <path d="M228 229Q230 232 232 229" stroke="${SKIN_LINE}" stroke-width="2.4" fill="none" stroke-linecap="round"/>
        <path data-mouth="open" fill="#A93F56" stroke="${SKIN_LINE}" stroke-width="2.2" stroke-linejoin="round"/>
        <path data-mouth="line" fill="none" stroke="#9A4B4B" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        <path data-fang d="M238 247L242 254L245 246Z" fill="#fff"/>
      </g>
      <g data-depth="3">
        ${hair('sideL', lock(134, 140, 164, 146, 134, 344, -6), 148, 150, 'url(#hair-side)')}
        ${hair('sideR', lock(296, 146, 326, 140, 326, 344, 6), 312, 150, 'url(#hair-side)')}
      </g>
      <g data-depth="5">
        <path d="M132 176C120 96 172 54 230 54C288 54 340 96 328 176C322 160 318 150 312 142C290 120 170 120 148 142C142 150 138 160 132 176Z" fill="${HAIR}" stroke="${HAIR_LINE}" stroke-width="3" stroke-linejoin="round"/>
        ${hair('b1', lock(140, 132, 180, 112, 150, 202, -3), 160, 122)}
        ${hair('b7', lock(280, 112, 320, 132, 310, 202, 3), 300, 122)}
        ${hair('b2', lock(164, 110, 206, 104, 180, 184, -2), 185, 107)}
        ${hair('b6', lock(254, 104, 296, 110, 280, 184, 2), 275, 107)}
        ${hair('b3', lock(190, 100, 232, 98, 212, 178, -3), 210, 99)}
        ${hair('b5', lock(228, 98, 270, 100, 250, 176, 3), 250, 99)}
        ${hair('b4', lock(212, 98, 248, 98, 233, 188, 2), 230, 98)}
        <path d="M138 146C144 92 190 60 230 60C270 60 316 92 322 146C296 112 262 106 230 106C198 106 164 112 138 146Z" fill="${HAIR}"/>
        <path d="M164 112C178 90 204 80 230 80C256 80 282 90 296 112C288 106 284 104 278 104C274 98 270 96 264 96C260 92 256 91 250 92C244 88 216 88 210 92C204 91 200 92 196 96C190 96 186 98 182 104C176 104 172 106 164 112Z" fill="${HAIR_LIGHT}"/>
        <g fill="none" stroke="${HAIR_LINE}" stroke-width="4" stroke-linecap="round"><path data-brow="L" transform="translate(188 200)"/><path data-brow="R" transform="translate(272 200)"/></g>
        <g data-swing="ahoge" data-x="230" data-y="58"><path d="M228 60C222 38 236 24 254 26C246 32 240 42 238 60Z" fill="${HAIR}" stroke="${HAIR_LINE}" stroke-width="2.6" stroke-linejoin="round"/></g>
        <g transform="translate(300 118) rotate(24)"><path d="M0 0C-12-12-22-8-21 0C-22 9-12 11 0 2C12 11 22 9 21 0C22-8 12-12 0 0Z" fill="${ROSE}" stroke="${ROSE_DARK}" stroke-width="2.4"/><circle cy="1" r="4.6" fill="${GOLD}" stroke="#9A6B1B" stroke-width="1.6"/></g>
      </g>
      <g data-anger transform="translate(322 92)" fill="none" stroke="#D6455B" stroke-width="5" stroke-linecap="round"><path d="M-12-4Q-4-4-4-12M12-4Q4-4 4-12M-12 4Q-4 4-4 12M12 4Q4 4 4 12"/></g>
    </g>
    <g data-zzz fill="${HAIR_LINE}" font-family="Segoe UI, sans-serif" font-weight="700"><text x="336" y="92" font-size="30">z</text><text x="358" y="62" font-size="40">Z</text></g>`;

  const svg = document.getElementById('builtin');
  svg.innerHTML = markup;
  const all = (query) => [...svg.querySelectorAll(query)];
  const one = (query) => svg.querySelector(query);

  // 表情參數：eye 眼睛張開程度、smile 瞇眼笑、brow 眉毛傾斜、lift 眉毛高低、curve 嘴角
  const FACES = {
    '': { eye: 1, smile: 0, brow: 0, lift: 0, curve: 1, open: 0, blush: 0.55 },
    shy: { eye: 0.72, smile: 0, brow: -0.6, lift: 0, curve: 0.5, open: 0, blush: 1, lines: 1, tilt: 4 },
    happy: { eye: 0, smile: 1, brow: 0, lift: 1, curve: 1.4, open: 0.7, blush: 0.8 },
    angry: { eye: 0.82, smile: 0, brow: 1, lift: -0.8, curve: -1, open: 0, blush: 0.5, anger: 1 },
    sad: { eye: 0.7, smile: 0, brow: -1, lift: 0.3, curve: -0.8, open: 0, blush: 0.6, tears: 1, tilt: -4 },
    shock: { eye: 1.18, smile: 0, brow: 0, lift: 1.6, curve: 0, open: 0.55, blush: 0.4, iris: 0.8 },
  };

  const swings = all('[data-swing]').map((el, i) => ({
    el, x: +el.dataset.x, y: +el.dataset.y, angle: 0, speed: 0,
    long: /back|side/.test(el.dataset.swing), phase: i * 0.7,
  }));
  const depths = all('[data-depth]').map((el) => ({ el, depth: +el.dataset.depth }));
  const state = { x: 0, y: 0, eye: 1, smile: 0, brow: 0, lift: 0, curve: 1, open: 0, blush: 0.55, tilt: 0, iris: 1 };
  let target = { x: 0, y: 0 };
  let mood = '', sleeping = false, visible = false, interval = 33;
  let getMouth = () => 0;
  let nextBlink = 2000, blinkStart = -1000, nextTwitch = 3000, twitchStart = -1000, last = 0, headAngle = 0;

  function drawEye(id, open, smile, brow, lift, side) {
    // 上眼瞼的中點隨張開程度移動；瞇眼笑時整條線往上彎
    const top = smile > 0.5 ? -20 : 15 - 50 * open;
    const base = smile > 0.5 ? 8 : 4;
    const outer = 25 * side, inner = -21 * side;
    const lid = `M${outer} ${base - 3}C${outer * 0.86} ${top} ${inner * 0.8} ${top - 2} ${inner} ${base}`;
    one(`[data-lid="${id}"]`).setAttribute('d', `${lid}C${inner * 0.8} 30 ${outer * 0.8} 32 ${outer} ${base - 3}Z`);
    one(`[data-lash="${id}"]`).setAttribute('d', `${lid}M${outer} ${base - 3}l${6 * side} ${smile > 0.5 ? 3 : -5}`);
    one(`[data-eyeball="${id}"]`).style.display = open > 0.14 && smile < 0.5 ? '' : 'none';
    one(`[data-under="${id}"]`).setAttribute('d', open > 0.25 && smile < 0.5 ? `M${outer * 0.55} 25Q0 29 ${inner * 0.5} 25` : '');
    const y = -45 - lift * 6;
    one(`[data-brow="${id}"]`).setAttribute('d', `M${20 * side} ${y - brow * 7 + 3}Q0 ${y - 5} ${-17 * side} ${y + brow * 9}`);
  }

  function drawMouth(curve, open) {
    const y = 246, line = one('[data-mouth="line"]'), shape = one('[data-mouth="open"]');
    if (open > 0.08) {
      const width = 11 + 3 * open, depth = 5 + 17 * open;
      shape.setAttribute('d', `M${230 - width} ${y - 1}Q230 ${y + 3 * curve} ${230 + width} ${y - 1}Q${230 + width * 0.7} ${y + depth} 230 ${y + depth}Q${230 - width * 0.7} ${y + depth} ${230 - width} ${y - 1}Z`);
      line.setAttribute('d', '');
    } else {
      shape.setAttribute('d', '');
      // 平常是貓嘴，不開心時變成往下彎的弧線
      line.setAttribute('d', curve > 0.2
        ? `M216 ${y - 2}Q223 ${y + 6 * curve} 230 ${y - 1}Q237 ${y + 6 * curve} 244 ${y - 2}`
        : `M220 ${y + 3}Q230 ${y + 3 + 9 * curve} 240 ${y + 3}`);
    }
    one('[data-fang]').style.display = open > 0.3 && curve > 0.5 ? '' : 'none';
  }

  function frame(now) {
    if (!visible) return;
    requestAnimationFrame(frame);
    if (now - last < interval - 4) return;
    const dt = Math.min(0.06, (now - last) / 1000);
    last = now;
    const time = now / 1000;
    const face = { ...FACES[''], tilt: 0, iris: 1, ...(FACES[sleeping ? '' : mood] || {}) };
    const ease = 1 - Math.exp(-dt * 11);
    const goal = sleeping ? { x: 0.25, y: -0.75 } : target;
    state.x += (goal.x - state.x) * ease * 0.7;
    state.y += (goal.y - state.y) * ease * 0.7;
    for (const key of ['eye', 'smile', 'brow', 'lift', 'curve', 'open', 'blush', 'tilt', 'iris']) {
      const value = sleeping && key === 'eye' ? 0 : face[key];
      state[key] += (value - state[key]) * ease;
    }

    if (now > nextBlink) { blinkStart = now; nextBlink = now + 2200 + Math.random() * 3800; }
    if (now > nextTwitch) { twitchStart = now; nextTwitch = now + 3500 + Math.random() * 6000; }
    const blink = now - blinkStart < 170 ? Math.abs(1 - (now - blinkStart) / 85) : 1;
    const twitch = now - twitchStart < 320 ? Math.sin((now - twitchStart) / 320 * Math.PI * 2) * 7 : 0;

    const breath = Math.sin(time * (sleeping ? 1.3 : 2));
    const angle = state.x * 5 + state.tilt + Math.sin(time * 0.8) * 1.1 + (sleeping ? 6 : 0);
    const headY = breath * 1.4 - state.y * 3 + (sleeping ? 6 : 0);
    one('[data-part="head"]').setAttribute('transform', `translate(${state.x * 5} ${headY}) rotate(${angle} 230 285)`);
    one('[data-part="body"]').setAttribute('transform', `rotate(${state.x * 1.2} 230 530) translate(0 ${breath * 0.8})`);
    one('[data-part="hairBack"]').setAttribute('transform', `translate(${state.x * 1.5} ${headY}) rotate(${angle * 0.6} 230 285)`);
    one('[data-skirt]').setAttribute('transform', `rotate(${-state.x * 0.8 + breath * 0.4} 230 380)`);
    for (const el of all('[data-arm-in]')) el.setAttribute('transform', `rotate(${breath * 1.1 + (mood === 'happy' && !sleeping ? 7 : 0)} 196 320)`);
    for (const { el, depth } of depths) {
      el.setAttribute('transform', `translate(${state.x * depth} ${-state.y * depth * 0.8})`);
    }

    // 髮束是掛在頭上的彈簧：頭一轉，髮尾會慢半拍跟上
    const headSpeed = (angle - headAngle) / Math.max(dt, 0.001);
    headAngle = angle;
    for (const s of swings) {
      const wind = Math.sin(time * 1.1 + s.phase) * (s.long ? 1.5 : 0.7);
      const rest = (s.long ? -angle * 0.75 : 0) + wind;
      const pull = (rest - s.angle) * (s.long ? 46 : 95) - s.speed * (s.long ? 6 : 9) - headSpeed * (s.long ? 1.4 : 0.7);
      s.speed += pull * dt;
      s.angle = Math.max(-16, Math.min(16, s.angle + s.speed * dt));
      s.el.setAttribute('transform', `rotate(${s.angle} ${s.x} ${s.y})`);
    }
    const droop = { sad: 16, shy: 9, angry: 12 }[mood] || (sleeping ? 12 : 0);
    one('[data-ear="-1"]').setAttribute('transform', `rotate(${-droop - twitch} 168 100)`);
    one('[data-ear="1"]').setAttribute('transform', `rotate(${droop} 292 100)`);

    const pace = { happy: 5, angry: 7 }[mood] || (sleeping ? 0.7 : 1.7);
    const wag = Math.sin(time * pace) * (mood === 'happy' ? 24 : 13);
    const curl = Math.sin(time * pace - 1) * 16;
    const tail = `M262 420C312 452 366 440 ${372 + wag * 0.5} 388C${378 + wag} 352 ${344 + wag + curl * 0.4} 336 ${362 + wag + curl} 300`;
    one('[data-tail="line"]').setAttribute('d', tail);
    const fill = one('[data-tail="fill"]'), tip = one('[data-tail="tip"]');
    fill.setAttribute('d', tail);
    tip.setAttribute('d', tail);
    const length = tip.getTotalLength();
    tip.setAttribute('stroke-dasharray', `26 ${length}`);
    tip.setAttribute('stroke-dashoffset', -(length - 26));

    const open = state.eye * blink;
    drawEye('L', open, state.smile, state.brow, state.lift, -1);
    drawEye('R', open, state.smile, state.brow, state.lift, 1);
    for (const el of all('[data-iris]')) {
      el.setAttribute('transform', `translate(${state.x * 6} ${1 - state.y * 5}) scale(${state.iris})`);
    }
    const talking = getMouth();
    drawMouth(state.curve, Math.max(sleeping ? 0 : state.open * (talking ? 0.4 : 1), talking));
    for (const el of all('[data-blush]')) el.setAttribute('opacity', state.blush);
    const show = (query, on) => { one(query).style.display = on && !sleeping ? '' : 'none'; };
    show('[data-blush-lines]', face.lines);
    show('[data-tears]', face.tears);
    show('[data-anger]', face.anger);
    const zzz = one('[data-zzz]');
    zzz.style.display = sleeping ? '' : 'none';
    zzz.setAttribute('opacity', 0.65 + breath * 0.35);
    zzz.setAttribute('transform', `translate(0 ${-breath * 5})`);
  }

  window.BuiltinCharacter = {
    show(on) {
      svg.style.display = on ? 'block' : 'none';
      if (on && !visible) {
        visible = true;
        last = performance.now();
        requestAnimationFrame(frame);
      }
      visible = on;
    },
    setView(view) {
      svg.style.transform = `translate(${view.x}%, ${-view.y}%) scale(${view.zoom / 100})`;
    },
    setFocus(x, y) { target = { x, y }; },
    setMood(value) { mood = value || ''; },
    setSleeping(value) { sleeping = value; },
    setFps(fps) { interval = 1000 / fps; },
    set mouth(reader) { getMouth = reader; },
  };
})();
