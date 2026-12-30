// 執行 node tests/test_render.js。用假時鐘驅動實際的動畫迴圈，不開視窗或下載模型。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const read = name => fs.readFileSync(__dirname + '/../web/' + name, 'utf8');
let now = 0, paints = 0, tick = null, app;
let serial = 0, requests = 0;
const timers = new Map();
const noop = () => {};
const canvas = () => ({
  style: {}, addEventListener: noop,
  getContext: () => new Proxy({
    getImageData: () => ({ data: new Uint8Array(384 * 850 * 4) }),
    getShaderParameter: () => true, getProgramParameter: () => true,
    drawElements: () => paints++,
    createLinearGradient: () => ({ addColorStop: noop }),
    createRadialGradient: () => ({ addColorStop: noop }),
  }, { get: (obj, key) => obj[key] || noop }),
});
const host = { children: [canvas(), canvas()], style: {} };
const context = vm.createContext({
  console, performance: { now: () => now },
  document: { getElementById: id => id === 'builtin' ? host : canvas(), createElement: canvas },
  Image: class { set src(value) { this.onload(); } },
  requestAnimationFrame(fn) {
    assert.equal(tick, null, '同一時間只能排一格');
    tick = fn;
    return ++requests;
  },
  cancelAnimationFrame() { tick = null; },
  clearTimeout(id) { timers.delete(id); },
  setTimeout(fn, ms, ...args) {
    timers.set(++serial, { due: now + ms, run: () => fn(...args) });
    return serial;
  },
  innerWidth: 230, innerHeight: 270, addEventListener: noop,
  PIXI: {
    Ticker: { shared: {} },
    Application: class {
      constructor(options) {
        app = this;
        this.view = options.view;
        this.ticker = {};
        this.stage = { addChild: noop, removeChild: noop };
      }
      start() { this.running = true; }
      stop() { this.running = false; }
    },
    live2d: { Live2DModel: { from: async () => ({
      internalModel: { height: 200, width: 120, on: noop },
      scale: { set: noop }, destroy: noop,
    }) } },
  },
});
context.window = context;
vm.runInContext('Math.random = () => 0.95', context);
vm.runInContext(read('catgirl_art.js'), context);
vm.runInContext(read('catgirl.js'), context);
vm.runInContext(read('index.html').match(/<script>([\s\S]*?)<\/script>/)[1], context);

function frames(count, hz = 60) {
  const before = paints;
  for (let i = 0; i < count; i++) {
    const next = now + 1000 / hz;
    for (const [id, timer] of timers) {
      if (timer.due > next) continue;
      now = timer.due;
      timers.delete(id);
      timer.run();
    }
    now = next;
    const fn = tick;
    tick = null;
    if (fn) fn(now);
  }
  return paints - before;
}

async function test() {
  const view = { zoom: 100, x: 0, y: 0 };
  context.setFps(30);
  await context.loadPet({ builtin: true, view }, 30);
  await new Promise(resolve => setImmediate(resolve));
  frames(72);
  const start = requests;
  assert.equal(frames(192, 240), 16, '高更新率螢幕待機每秒畫二十格');
  assert.equal(requests - start, 16, '等待期間不可反覆要求動畫格');
  frames(14);
  assert.equal(frames(10), 5, '眨眼');
  frames(38);
  assert.equal(frames(18), 9, '耳朵抽動');
  frames(18);
  context.setBackground(true);
  assert.equal(frames(60), 5, '背景待機');
  context.setBackground(false);
  assert.equal(frames(1), 1, '回到前景立即更新');
  assert.equal(tick, null);
  context.setGameIdle(true);
  assert.equal(frames(60), 10, '置頂全螢幕待機');
  context.setGlobalFocus(-0.9, 0.5);
  assert.equal(tick, null, '遠處移動不提高幀率');
  context.setGameIdle(false);
  assert.equal(frames(1), 1, '離開全螢幕立即更新');
  assert.equal(frames(12), 4, '一般待機恢復二十格');
  context.setGlobalFocus(0.2, 0.3);
  assert.equal(timers.size, 0);
  assert.ok(tick);
  assert.equal(frames(60), 30, '追蹤滑鼠');
  frames(30);
  context.setGameIdle(true);
  context.startSpeaking(Array(60).fill(0));
  assert.ok(tick);
  assert.equal(frames(90), 45, '說話中的停頓');
  context.stopSpeaking();
  frames(90);
  assert.equal(tick, null);
  context.ponder(true);
  assert.ok(tick);
  assert.equal(frames(90), 45, '思考手勢');
  context.ponder(false);
  frames(90);
  context.setSleeping(true);
  assert.equal(frames(30), 15, '打瞌睡的過渡動作');
  frames(72);
  context.setSleeping(false);
  assert.equal(frames(30), 15, '醒來');
  frames(90);
  assert.equal(tick, null);
  context.BuiltinCharacter.setMood('happy');
  assert.ok(tick);
  context.setFps(60);
  context.setMood('happy');
  assert.equal(frames(30), 30, '依設定更新表情');
  await context.loadPet({ settings: { url: '測試' }, view }, 30);
  assert.equal(tick, null);
  assert.equal(app.running, true);
  assert.equal(app.ticker.maxFPS, 30);
  context.setGameIdle(true);
  assert.equal(app.ticker.maxFPS, 30, '全螢幕不改自備模型幀率');
  context.setGameIdle(false);
  context.setBackground(true);
  assert.equal(app.ticker.maxFPS, 10);
  context.setFps(60);
  context.setBackground(false);
  assert.equal(context.PIXI.Ticker.shared.maxFPS, 60);
  assert.equal(app.ticker.maxFPS, 60);
  await context.loadPet({ builtin: true, view }, 60);
  assert.equal(app.running, false);
  assert.equal(app.view.style.display, 'none');
  assert.equal(frames(1), 1);
  frames(150);  // 避開眨眼
  assert.equal(tick, null);
  context.BuiltinCharacter.show(false);
  assert.equal(timers.size, 0, '隱藏後不再喚醒');
  assert.equal(frames(120), 0);
}

test().catch(error => { console.error(error); process.exitCode = 1; });
