// 角色在 Minecraft 裡的身體：開伺服器、進世界、執行動作。
// 和 play.py 用標準輸入輸出溝通，一行一個 JSON。這裡不做任何 AI 判斷，只做收到的動作。
const path = require('path')
const fs = require('fs')
const net = require('net')
const { spawn } = require('child_process')
const readline = require('readline')
const { createRequire } = require('module')

const HOME = process.env.XIAOYU_MC
const SERVER = process.env.XIAOYU_MC_SERVER || path.join(HOME, 'server')
const PORT = Number(process.env.XIAOYU_MC_PORT || 25599)
const NAME = process.env.XIAOYU_MC_NAME || 'Xiaoyu'
const VERSION = '1.21.1'

console.log = console.error // 標準輸出只留給 JSON，套件自己的訊息改走錯誤輸出
const load = createRequire(path.join(HOME, 'package.json'))
const mineflayer = load('mineflayer')
const { pathfinder, Movements, goals } = load('mineflayer-pathfinder')
const { Vec3 } = load('vec3')
const data = load('minecraft-data')(VERSION)
const names = JSON.parse(fs.readFileSync(path.join(HOME, 'zh_tw.json'), 'utf8'))

const emit = (event, fields = {}) => process.stdout.write(JSON.stringify({ event, ...fields }) + '\n')
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const zh = name => names[`item.minecraft.${name}`] || names[`block.minecraft.${name}`] || names[`entity.minecraft.${name}`] || name

class Stopped extends Error {} // 主人叫停，或換做別的事
class Cannot extends Error {} // 做不到，訊息會直接告訴主人

let bot = null
let server = null
let owner = '' // 主人的遊戲名稱：第一個進來的人
let quitting = false
let following = true
let guarding = true
let job = null // 正在做的事 { label, stopped }
let fight = null // 正在打的怪
let lastHit = 0
let farSince = 0
let toolBlocks = null

// ----------------- 伺服器 -----------------
const portOpen = () => new Promise(resolve => {
  const socket = net.connect(PORT, '127.0.0.1')
  socket.once('connect', () => { socket.destroy(); resolve(true) })
  socket.once('error', () => resolve(false))
})

const PROPERTIES = {
  // 只有這台電腦連得到。不向 Mojang 驗證帳號，角色才不用另外買一份
  'server-ip': '127.0.0.1',
  'server-port': PORT,
  'online-mode': false,
  'enforce-secure-profile': false,
  'max-players': 4,
  'spawn-protection': 0,
  'allow-flight': true,
  pvp: false, // 一起打怪時不會誤傷對方
  difficulty: 'easy',
  'view-distance': 10,
  'simulation-distance': 8,
  motd: 'Play together'
}

async function startServer () {
  if (await portOpen()) return emit('server', { text: '世界已經開著', own: false })
  const eula = path.join(SERVER, 'eula.txt')
  if (!fs.existsSync(eula) || !/^eula=true/m.test(fs.readFileSync(eula, 'utf8'))) {
    throw new Cannot('還沒有同意 Minecraft 的使用條款')
  }
  const properties = path.join(SERVER, 'server.properties')
  if (!fs.existsSync(properties)) {
    const extra = JSON.parse(process.env.XIAOYU_MC_WORLD || '{}') // 測試用的世界設定
    fs.writeFileSync(properties, Object.entries({ ...PROPERTIES, ...extra }).map(([k, v]) => `${k}=${v}`).join('\n') + '\n')
  }
  emit('server', { text: '正在打開世界', own: true })
  server = spawn(process.env.XIAOYU_JAVA || 'java', ['-Xms512M', '-Xmx1536M', '-jar', path.join(HOME, 'server', 'server.jar'), 'nogui'], {
    cwd: SERVER, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore']
  })
  await new Promise((resolve, reject) => {
    const tail = []
    server.once('error', () => reject(new Cannot('找不到 Java，這個版本需要 Java 21')))
    server.once('exit', code => {
      server = null
      reject(new Cannot(`伺服器沒有開起來（${code}）：${tail.slice(-3).join(' / ')}`))
      if (!quitting) emit('stopped', { text: '伺服器關閉了' })
    })
    readline.createInterface({ input: server.stdout }).on('line', line => {
      tail.push(line)
      tail.splice(0, tail.length - 20)
      if (/: Done \(/.test(line)) resolve()
    })
  })
  command('gamerule keepInventory true') // 測試階段，死掉不掉東西
  command('gamerule playersSleepingPercentage 50') // 角色不會睡覺，主人自己睡就能跳過晚上
}

const command = line => server && server.stdin.write(line + '\n')

// ----------------- 進入世界 -----------------
function join () {
  bot = mineflayer.createBot({ host: '127.0.0.1', port: PORT, username: NAME, auth: 'offline', version: VERSION })
  const me = bot
  bot.loadPlugin(pathfinder)
  bot.once('spawn', () => {
    prepareMovements()
    owner = Object.keys(bot.players).find(name => name !== NAME) || ''
    emit('ready', { name: NAME, port: PORT, owner })
    command(`recipe give ${NAME} *`) // 配方書要先解鎖才能用
    if (owner) teleport()
  })
  bot.on('error', error => console.error('[bot]', error.message))
  bot.on('kicked', reason => console.error('[kicked]', JSON.stringify(reason)))
  bot.once('end', () => {
    cancel()
    fight = null
    if (quitting || bot !== me) return
    emit('left')
    setTimeout(() => !quitting && join(), 5000)
  })

  bot.on('playerJoined', ({ username }) => {
    if (username === NAME || owner) return
    owner = username
    emit('owner_joined', { name: owner })
    setTimeout(teleport, 1500)
  })
  bot.on('playerLeft', ({ username }) => {
    if (username !== owner) return
    owner = ''
    cancel()
    emit('owner_left')
  })
  bot.on('chat', (username, text) => {
    if (username !== NAME && username === owner) emit('chat', { text })
  })
  bot.on('message', message => {
    // 成就和死亡都是系統訊息，第一個參數是當事人
    const key = message.translate || ''
    const [who, what] = message.with || []
    if (!owner || !who || who.toString() !== owner) return
    if (key.startsWith('chat.type.advancement')) {
      const title = JSON.stringify(what?.json ?? '').match(/advancements\.[\w.]+\.title/)
      emit('advancement', { text: (title && names[title[0]]) || String(what) })
    } else if (key.startsWith('death.')) {
      emit('owner_died')
    }
  })
  bot.on('death', () => {
    cancel()
    fight = null
    emit('died')
    setTimeout(teleport, 3000)
  })
  bot.on('health', () => {
    if (bot.food < 15) eat()
  })
  bot.on('entityDead', entity => {
    if (fight && entity.id === fight.id) emit('killed', { text: zh(entity.name) })
  })
  bot.on('entityCrouch', entity => {
    // 主人蹲一下，他也跟著蹲一下
    if (entity.username !== owner || job || fight) return
    bot.setControlState('sneak', true)
    setTimeout(() => bot.setControlState('sneak', false), 300)
  })
  bot.on('playerCollect', collector => {
    if (collector === bot.entity) setTimeout(wear, 500)
  })
}

const ownerEntity = () => bot?.players[owner]?.entity
const teleport = () => { // 像狼一樣，離太遠就直接回到主人身邊
  if (!server || !bot?.entity || !/^\w{1,16}$/.test(owner)) return
  command(`effect give ${NAME} minecraft:slow_falling 10 0 true`) // 主人可能在高空，不要摔死
  command(`tp ${NAME} ${owner}`)
}

// ----------------- 移動 -----------------
const NATURAL = /^(grass_block|dirt|coarse_dirt|podzol|sand|red_sand|gravel|stone|deepslate|granite|diorite|andesite|tuff|snow|snow_block|clay|short_grass|tall_grass|fern|large_fern|dead_bush|vine|netherrack|\w+_leaves|\w+_ore)$/
let walking, digging

function prepareMovements () {
  walking = new Movements(bot) // 平常走路：不挖也不放任何東西，才不會弄壞主人的房子
  walking.canDig = false
  walking.scafoldingBlocks = []
  walking.allow1by1towers = false
  walking.canOpenDoors = true
  digging = new Movements(bot) // 挖東西時：只挖天然的方塊
  digging.canOpenDoors = true
  digging.maxDropDown = 3
  bot.pathfinder.thinkTimeout = 2500 // 走不到的地方不要想太久
  for (const block of data.blocksArray) if (!NATURAL.test(block.name)) digging.blocksCantBreak.add(block.id)
}

async function calm (me) {
  while (fight && !me.stopped) await sleep(200)
  if (me.stopped) throw new Stopped()
}

async function go (me, goal, seconds = 40, movements = digging) {
  if (goal.isEnd(bot.entity.position.floored())) return true
  for (let attempt = 0; attempt < 5; attempt++) {
    await calm(me)
    bot.pathfinder.setMovements(movements)
    const timer = setTimeout(() => bot.pathfinder.setGoal(null), seconds * 1000)
    try {
      await bot.pathfinder.goto(goal)
      return true
    } catch (error) {
      if (me.stopped) throw new Stopped()
      if (!fight) {
        console.error('[走不到]', error.name, error.message)
        return false
      }
    } finally {
      clearTimeout(timer)
    }
  }
  return false
}

async function goToOwner (me, distance = 2) {
  const target = ownerEntity()
  if (!target || !(await go(me, new goals.GoalFollow(target, distance), 40, walking))) {
    if (!owner) throw new Cannot('主人不在世界裡')
    teleport()
    await sleep(1200)
  }
  if (me.stopped) throw new Stopped()
}

function resume () { // 事情做完、打完怪，回到跟著主人的狀態
  if (!bot?.entity || job || fight) return
  const target = ownerEntity()
  bot.pathfinder.setMovements(walking)
  bot.pathfinder.setGoal(following && target ? new goals.GoalFollow(target, 3) : null, true)
}

function stayClose () {
  if (!bot.pathfinder.isMoving()) bot.setControlState('jump', Boolean(bot.entity.isInWater)) // 停在水裡要浮著，不然會淹死
  const target = ownerEntity()
  const far = following && owner && !job && !fight && (!target || target.position.distanceTo(bot.entity.position) > 14)
  if (!far) farSince = 0
  else if (!farSince) farSince = Date.now()
  else if (Date.now() - farSince > 8000) { farSince = 0; teleport(); setTimeout(resume, 1000) }
  if (following && target && !job && !fight) {
    if (bot.pathfinder.goal?.entity !== target) resume()
    if (!bot.pathfinder.isMoving() && target.position.distanceTo(bot.entity.position) < 8) {
      bot.lookAt(target.position.offset(0, 1.6, 0)).catch(() => {})
    }
  }
}

// ----------------- 打怪 -----------------
const PEACEFUL = new Set(['enderman', 'zombified_piglin', 'piglin', 'creeper', 'warden', 'wither', 'elder_guardian'])
const warned = new Set()
const wasWarned = id => warned.has(id) || !warned.add(id)

function canSee (entity) {
  const eye = bot.entity.position.offset(0, 1.6, 0)
  const line = entity.position.offset(0, entity.height * 0.8, 0).minus(eye)
  return !bot.world.raycast(eye, line.normalize(), Math.max(0.1, line.norm()))
}

function nearest (test, range) {
  const spots = [bot.entity.position, ownerEntity()?.position].filter(Boolean)
  const near = entity => Math.min(...spots.map(spot => spot.distanceTo(entity.position)))
  return Object.values(bot.entities)
    .filter(entity => entity !== bot.entity && entity.isValid !== false && test(entity) && near(entity) < range)
    .sort((a, b) => near(a) - near(b))[0]
}

const isMonster = entity => entity.type === 'hostile' || entity.name === 'slime' || entity.name === 'phantom'
const best = pattern => {
  const order = ['netherite', 'diamond', 'iron', 'stone', 'golden', 'wooden']
  return bot.inventory.items().filter(item => pattern.test(item.name))
    .sort((a, b) => order.findIndex(x => a.name.startsWith(x)) - order.findIndex(x => b.name.startsWith(x)))[0]
}

function defend () {
  if (!bot?.entity || bot.health <= 0) return
  const creeper = nearest(entity => entity.name === 'creeper' && canSee(entity), 9)
  if (creeper && !wasWarned(creeper.id)) emit('creeper')

  if (fight) {
    const gone = !bot.entities[fight.id] || fight.position.distanceTo(bot.entity.position) > 18
    if (gone || !guarding || Date.now() - fight.started > 30000) {
      fight = null
      return resume()
    }
    if (bot.health <= 6) { // 快撐不住了，先退開吃東西
      if (!fight.fled) { fight.fled = true; emit('weak') }
      bot.pathfinder.setMovements(walking)
      bot.pathfinder.setGoal(new goals.GoalInvert(new goals.GoalFollow(fight, 12)), true)
      return eat()
    }
    const distance = fight.position.distanceTo(bot.entity.position)
    if (distance < 3.2 && Date.now() - lastHit > 650) {
      lastHit = Date.now()
      bot.lookAt(fight.position.offset(0, fight.height * 0.8, 0), true).catch(() => {})
      bot.attack(fight)
    }
    return
  }
  if (!guarding || bot.health <= 6) return
  const target = nearest(entity => isMonster(entity) && !PEACEFUL.has(entity.name) && canSee(entity), 9)
  if (!target) return
  fight = target
  fight.started = Date.now()
  bot.stopDigging()
  const weapon = best(/_sword$/) || best(/_axe$/)
  if (weapon) bot.equip(weapon, 'hand').catch(() => {})
  bot.pathfinder.setMovements(walking)
  bot.pathfinder.setGoal(new goals.GoalFollow(target, 2), true)
}

let eating = false
async function eat () {
  if (eating || !bot?.entity || (bot.food >= 20)) return
  const bad = /rotten|spider_eye|poison|puffer|chorus|suspicious|golden|enchanted/
  const food = bot.inventory.items().filter(item => data.foodsByName[item.name] && !bad.test(item.name))
    .sort((a, b) => data.foodsByName[b.name].foodPoints - data.foodsByName[a.name].foodPoints)[0]
  if (!food) return
  eating = true
  try {
    await bot.equip(food, 'hand')
    await bot.consume()
  } catch {} finally { eating = false }
}

async function wear () {
  const slots = { helmet: ['head', 5], chestplate: ['torso', 6], leggings: ['legs', 7], boots: ['feet', 8] }
  for (const [kind, [place, slot]] of Object.entries(slots)) {
    const item = best(new RegExp(`_${kind}$`))
    if (item && !bot.inventory.slots[slot]) await bot.equip(item, place).catch(() => {})
  }
}

// ----------------- 採集 -----------------
const KINDS = {
  木頭: { blocks: /^(oak|birch|spruce|jungle|acacia|dark_oak|mangrove|cherry)_log$/, items: /_log$/, tree: true },
  石頭: { blocks: /^stone$/, items: /^(cobblestone|stone)$/ },
  泥土: { blocks: /^(dirt|grass_block)$/, items: /^dirt$/ },
  沙子: { blocks: /^sand$/, items: /^sand$/ },
  礫石: { blocks: /^gravel$/, items: /^(gravel|flint)$/ },
  煤礦: { blocks: /^(deepslate_)?coal_ore$/, items: /^coal$/ },
  銅礦: { blocks: /^(deepslate_)?copper_ore$/, items: /^raw_copper$/ },
  鐵礦: { blocks: /^(deepslate_)?iron_ore$/, items: /^raw_iron$/ },
  金礦: { blocks: /^(deepslate_)?gold_ore$/, items: /^raw_gold$/ },
  紅石: { blocks: /^(deepslate_)?redstone_ore$/, items: /^redstone$/ },
  青金石: { blocks: /^(deepslate_)?lapis_ore$/, items: /^lapis_lazuli$/ },
  鑽石: { blocks: /^(deepslate_)?diamond_ore$/, items: /^diamond$/ }
}
const count = pattern => bot.inventory.items().filter(item => pattern.test(item.name)).reduce((sum, item) => sum + item.count, 0)

function isTree (position) {
  // 房子也會用原木蓋，上方連著天然的樹葉才算是樹
  let top = position
  for (let i = 0; i < 12 && /_log$/.test(bot.blockAt(top.offset(0, 1, 0))?.name || ''); i++) top = top.offset(0, 1, 0)
  for (let x = -2; x <= 2; x++) {
    for (let y = -1; y <= 2; y++) {
      for (let z = -2; z <= 2; z++) {
        const block = bot.blockAt(top.offset(x, y, z))
        if (block && /_leaves$/.test(block.name) && String(block.getProperties().persistent) === 'false') return true
      }
    }
  }
  return false
}

async function pickUp (me, range = 7) {
  await sleep(300) // 等掉到地上
  for (let i = 0; i < 12; i++) {
    const drop = Object.values(bot.entities)
      .filter(e => e.name === 'item' && e.position.distanceTo(bot.entity.position) < range && !e.skipped)
      .sort((a, b) => a.position.distanceTo(bot.entity.position) - b.position.distanceTo(bot.entity.position))[0]
    if (!drop) return
    drop.skipped = true // 撿不到的不要一直試
    const { x, y, z } = drop.position
    await go(me, new goals.GoalNear(x, y, z, 1), 6)
    await sleep(250)
  }
}

async function gather (me, kind, amount) {
  const want = KINDS[kind]
  if (!want) throw new Cannot(`不會採集「${kind}」`)
  const ids = data.blocksArray.filter(block => want.blocks.test(block.name)).map(block => block.id)
  const before = count(want.items)
  const skipped = new Set()
  let failures = 0
  const collect = async () => { loose = 0; await pickUp(me) }
  let loose = 0 // 挖下來還沒撿的。同一棵樹砍完再一起撿，比較快
  while (failures < 6) {
    await calm(me)
    if (loose && count(want.items) - before + loose >= amount) await collect()
    if (count(want.items) - before >= amount) break
    const target = bot.findBlocks({ matching: ids, maxDistance: want.tree ? 64 : 40, count: 200 })
      .find(position => !skipped.has(String(position)) && (!want.tree || isTree(position)) &&
        !(ownerEntity()?.position.distanceTo(position) < 2.5)) // 不挖主人腳下
    if (loose && (!target || target.distanceTo(bot.entity.position) > 6)) { await collect(); continue }
    if (!target) break
    if (!want.tree) await needTool(me, bot.blockAt(target))
    skipped.add(String(target))
    if (!(await go(me, new goals.GoalLookAtBlock(target, bot.world, { reach: 4 }), 45))) { failures++; continue }
    if (await dig(me, target)) { failures = 0; loose++ } else failures++
  }
  if (loose) await collect()
  const got = count(want.items) - before
  const label = kind === '石頭' ? '鵝卵石' : kind
  if (got >= amount) return `${kind}採好了，拿到 ${got} 個${label}`
  if (got) return `附近能採的${kind}不夠，只拿到 ${got} 個`
  throw new Cannot(`附近找不到採得到的${kind}`)
}

async function dig (me, position) {
  for (let attempt = 0; attempt < 3; attempt++) {
    await calm(me)
    const block = bot.blockAt(position)
    if (!block || block.type === 0) return true
    const tool = bot.pathfinder.bestHarvestTool(block)
    for (let i = 0; i < 20 && !bot.entity.onGround && !bot.entity.isInWater; i++) await sleep(50) // 在半空中挖會慢五倍
    try {
      if (tool) await bot.equip(tool, 'hand')
      await bot.dig(block, true)
      return true
    } catch (error) {
      if (me.stopped) throw new Stopped()
      await sleep(200) // 多半是被怪打斷，打完再挖
    }
  }
  return false
}

async function needTool (me, block) {
  if (!block?.harvestTools) return
  const able = () => bot.inventory.items().some(item => block.harvestTools[item.type])
  if (able()) return
  for (const tool of ['wooden_pickaxe', 'stone_pickaxe']) {
    if (block.harvestTools[data.itemsByName[tool].id]) {
      await makeTool(me, tool)
      if (able()) return
    }
  }
  throw new Cannot(`挖${zh(block.name)}需要更好的鎬子，我身上沒有`)
}

// ----------------- 合成 -----------------
const PLANKS = /_planks$/
const TOOLS = { 鎬子: 'pickaxe', 斧頭: 'axe', 劍: 'sword', 鏟子: 'shovel' }

// 用遊戲內建的配方書合成，由伺服器擺材料。Mineflayer 自己一格一格點的做法，
// 在同一台電腦上會因為伺服器回應太快而對不上，材料會卡住
async function simple (name, times, table = null) {
  for (let i = 0; i < times; i++) {
    const window = table ? await bot.openBlock(table) : bot.inventory
    try {
      bot._client.write('craft_recipe_request', { windowId: window.id, recipe: `minecraft:${name}`, makeAll: false })
      for (let wait = 0; wait < 20 && window.slots[0]?.name !== name; wait++) await sleep(50)
      if (window.slots[0]?.name !== name) return false // 材料不夠
      await Promise.race([bot.clickWindow(0, 0, 1).catch(() => {}), sleep(1000)])
      await sleep(100)
      await Promise.race([bot._syncWindow(window), sleep(1000)])
    } finally {
      if (table) bot.closeWindow(window)
      await sleep(100)
    }
  }
  return true
}

function woods () { // 每種木頭各能湊出幾塊木板。合成時不能混用不同的木頭
  const kinds = {}
  for (const { name, count: n } of bot.inventory.items()) {
    const [, wood, form] = name.match(/^(\w+)_(log|planks)$/) || []
    if (wood) kinds[wood] = (kinds[wood] || 0) + (form === 'log' ? n * 4 : n)
  }
  return Object.entries(kinds).sort((a, b) => b[1] - a[1])
}

async function needPlanks (me, amount) {
  for (let round = 0; round < 6; round++) {
    const [wood, total] = woods()[0] || ['', 0]
    if (total < amount) {
      await gather(me, '木頭', Math.ceil((amount - total) / 4))
      continue
    }
    const planks = new RegExp(`^${wood}_planks$`)
    while (count(planks) < amount) if (!(await simple(`${wood}_planks`, 1))) throw new Cannot('木頭不夠')
    return
  }
  throw new Cannot('附近的木頭不夠')
}

async function useTable (me, work) {
  const id = data.blocksByName.crafting_table.id
  let block = bot.findBlock({ matching: id, maxDistance: 12 })
  let mine = false
  if (block && !(await go(me, new goals.GoalLookAtBlock(block.position, bot.world, { reach: 4 }), 20))) block = null
  if (!block) {
    if (!count(/^crafting_table$/)) {
      await needPlanks(me, 4)
      await simple('crafting_table', 1)
    }
    block = await place(me, 'crafting_table')
    mine = true
  }
  try {
    return await work(block)
  } finally {
    if (mine && !me.stopped) { // 自己放的收回來
      await dig(me, block.position)
      await sleep(300)
      await pickUp(me, 5)
    }
  }
}

async function place (me, name) {
  const item = bot.inventory.items().find(x => x.name === name)
  const feet = bot.entity.position.floored()
  for (const [x, z] of [[1, 0], [-1, 0], [0, 1], [0, -1], [2, 0], [-2, 0], [0, 2], [0, -2]]) {
    for (const y of [0, -1, 1]) {
      const spot = feet.offset(x, y, z)
      const ground = bot.blockAt(spot.offset(0, -1, 0))
      const space = bot.blockAt(spot)
      if (ground?.boundingBox !== 'block' || !/^(air|cave_air|short_grass)$/.test(space?.name || '')) continue
      if (ownerEntity()?.position.distanceTo(spot.offset(0.5, 0, 0.5)) < 1) continue
      try {
        if (space.name === 'short_grass') await dig(me, spot)
        await bot.equip(item, 'hand')
        await bot.placeBlock(ground, new Vec3(0, 1, 0))
        return bot.blockAt(spot)
      } catch (error) {
        if (me.stopped) throw new Stopped()
      }
    }
  }
  throw new Cannot(`附近沒有地方放${zh(name)}`)
}

async function makeTool (me, name) {
  const [tier, type] = name.split('_')
  const heads = { pickaxe: 3, axe: 3, sword: 2, shovel: 1 }[type]
  if (tier === 'stone' && count(/^cobblestone$/) < heads) await gather(me, '石頭', heads)
  const table = bot.findBlock({ matching: data.blocksByName.crafting_table.id, maxDistance: 12 }) || count(/^crafting_table$/)
  const sticks = count(/^stick$/) >= 2 ? 0 : 2
  await needPlanks(me, (tier === 'wooden' ? heads : 0) + sticks + (table ? 0 : 4))
  if (sticks) await simple('stick', 1)
  const done = await useTable(me, block => simple(name, 1, block))
  if (!done) throw new Cannot(`做${zh(name)}的材料不夠`)
}

async function craft (me, what, amount) {
  if (TOOLS[what]) {
    // 身上或附近有石頭就做石製的，材料由自己去找
    const tier = best(/_pickaxe$/) || count(/^cobblestone$/) >= 3 ? 'stone' : 'wooden'
    const name = `${tier}_${TOOLS[what]}`
    await makeTool(me, name)
    return `做好了一把${zh(name)}`
  }
  if (what === '工作台') {
    await needPlanks(me, 4)
    await simple('crafting_table', 1)
    return '做好了一張工作台'
  }
  if (what === '木板') {
    await needPlanks(me, (woods()[0]?.[1] || 0) + amount)
    return `做好了木板，身上有 ${count(PLANKS)} 塊`
  }
  if (what === '火把') {
    const times = Math.ceil(amount / 4)
    if (count(/^coal$/) < times) await gather(me, '煤礦', times - count(/^coal$/))
    while (count(/^stick$/) < times) {
      await needPlanks(me, 2)
      if (!(await simple('stick', 1))) break
    }
    if (!(await simple('torch', times))) throw new Cannot('做火把的材料不夠')
    return `做好了 ${times * 4} 根火把`
  }
  throw new Cannot(`還不會做「${what}」`)
}

// ----------------- 給東西 -----------------
function matching (what) {
  const items = bot.inventory.items()
  if (!what || what === '全部') return items.filter(item => !/_(pickaxe|axe|sword|shovel|hoe)$/.test(item.name) && !data.foodsByName[item.name])
  if (KINDS[what]) return items.filter(item => KINDS[what].items.test(item.name))
  if (TOOLS[what]) return items.filter(item => item.name.endsWith(`_${TOOLS[what]}`))
  if (what === '食物') return items.filter(item => data.foodsByName[item.name])
  return items.filter(item => zh(item.name).includes(what))
}

async function give (me, what, amount) {
  if (!matching(what).length) throw new Cannot(what && what !== '全部' ? `身上沒有${what}` : '身上沒有可以給的東西')
  await goToOwner(me, 2)
  const target = ownerEntity()
  if (target) await bot.lookAt(target.position.offset(0, 1, 0), true)
  await sleep(200)
  const given = {}
  let left = amount || Infinity
  for (const item of matching(what)) {
    if (left <= 0) break
    const n = Math.min(left, item.count)
    await bot.toss(item.type, null, n)
    given[zh(item.name)] = (given[zh(item.name)] || 0) + n
    left -= n
    await sleep(150)
  }
  // 丟出去的東西兩秒後誰都能撿，退開幾步才不會自己又撿回來
  if (target) await go(me, new goals.GoalInvert(new goals.GoalFollow(target, 4)), 3, walking)
  await sleep(2000)
  return `把${Object.entries(given).map(([name, n]) => ` ${n} 個${name}`).join('、')} 丟給主人了`
}

// ----------------- 工作安排 -----------------
const ACTIONS = {
  gather: { label: a => `採 ${a.amount} 個${a.kind}`, run: (me, a) => gather(me, a.kind, a.amount) },
  craft: { label: a => `做${a.kind}`, run: (me, a) => craft(me, a.kind, a.amount) },
  give: { label: a => `把${a.kind || '東西'}拿給主人`, run: (me, a) => give(me, a.kind, a.amount) },
  come: { label: () => '到主人身邊', run: async me => { await goToOwner(me); return '到主人身邊了' } }
}

function cancel () {
  if (job) job.stopped = true
  job = null
  if (!bot?.entity) return
  bot.stopDigging()
  bot.pathfinder?.setGoal(null)
}

async function work (steps) {
  cancel()
  const me = { label: steps.map(step => ACTIONS[step.name].label(step)).join('，然後'), stopped: false }
  job = me
  const results = []
  let ok = true
  try {
    for (const step of steps) results.push(await ACTIONS[step.name].run(me, step))
  } catch (error) {
    if (me.stopped || error instanceof Stopped) return
    ok = false
    results.push(error instanceof Cannot ? error.message : '中途出了問題，沒有做完')
    if (!(error instanceof Cannot)) console.error(error)
  }
  if (job !== me) return
  job = null
  resume()
  emit('done', { ok, label: me.label, text: results.join('；'), quiet: steps.every(step => step.name === 'come') })
}

const clamp = (n, low, high, fallback) => Math.min(high, Math.max(low, Math.round(Number(n)) || fallback))

function perform (orders) {
  const steps = []
  const said = []
  for (const { name, args = {} } of orders) {
    if (name === 'follow') { cancel(); following = true; resume(); said.push('開始跟著主人走') }
    else if (name === 'stay') { cancel(); following = false; said.push('停下來，在原地等主人') }
    else if (name === 'guard') {
      guarding = args.on !== false
      said.push(guarding ? '有怪物靠近會幫忙打' : '不主動打怪了')
    } else if (ACTIONS[name]) {
      const fallback = { gather: 5, craft: name === 'craft' && args.kind === '火把' ? 4 : 1, give: 0 }[name] || 0
      steps.push({ name, kind: String(args.kind || ''), amount: clamp(args.amount, 0, 64, fallback) || fallback })
    }
  }
  if (steps.length) {
    if (!owner && steps.some(step => step.name !== 'gather' && step.name !== 'craft')) return { ok: false, text: '主人還沒有進到世界裡' }
    if (steps.some(step => step.name === 'come')) following = true
    work(steps)
    said.push(`開始${job.label}，現在還沒做完`)
  }
  return { ok: said.length > 0, text: said.join('；') || '沒有聽懂要做什麼' }
}

// ----------------- 狀況 -----------------
function status () {
  if (!bot?.entity) return null
  const items = {}
  for (const item of bot.inventory.items()) items[zh(item.name)] = (items[zh(item.name)] || 0) + item.count
  const target = ownerEntity()
  const monsters = {}
  for (const entity of Object.values(bot.entities)) {
    if (isMonster(entity) && entity.position.distanceTo(bot.entity.position) < 16 && canSee(entity)) {
      monsters[zh(entity.name)] = (monsters[zh(entity.name)] || 0) + 1
    }
  }
  const time = bot.time.timeOfDay
  const { x, y, z } = bot.entity.position.floored()
  return {
    owner,
    distance: target ? Math.round(target.position.distanceTo(bot.entity.position)) : null,
    health: Math.round(bot.health),
    food: bot.food,
    items,
    monsters,
    night: time > 12800 && time < 23200,
    rain: bot.isRaining,
    place: names[`biome.minecraft.${data.biomes[bot.blockAt(bot.entity.position)?.biome?.id]?.name}`] || '',
    position: [x, y, z],
    doing: fight ? `正在打${zh(fight.name)}` : job ? `正在${job.label}` : following ? '跟著主人' : '在原地等'
  }
}

let wasNight = null
function watch () {
  const now = status()
  if (!now) return
  emit('status', now)
  if (wasNight === false && now.night && owner) emit('night')
  wasNight = now.night
}

const safely = task => () => { try { if (bot?.entity) task() } catch (error) { console.error(error) } }
setInterval(safely(defend), 200)
setInterval(safely(stayClose), 700)
setInterval(safely(watch), 2000)

// ----------------- 和 play.py 溝通 -----------------
function say (text) {
  // 一則訊息最多 256 字，控制字元會被伺服器踢出去；開頭的斜線會變成指令
  for (const line of String(text).split('\n')) {
    const clean = line.replace(/[\u0000-\u001f\u007f§]/g, '').replace(/^\s*\/+/, '').trim()
    for (let i = 0; i < clean.length; i += 200) bot.chat(clean.slice(i, i + 200))
  }
}

const hint = text => { // 畫面下方短暫顯示的字，只有主人看得到
  if (!/^\w{1,16}$/.test(owner)) return
  const clean = String(text).replace(/[\u0000-\u001f\u007f§]/g, ' ').slice(0, 100)
  command(`title ${owner} actionbar ${JSON.stringify({ text: clean })}`)
}

async function quit () {
  if (quitting) return
  quitting = true
  bot?.quit()
  if (server) {
    const closed = new Promise(resolve => server.once('exit', resolve))
    command('stop') // 讓世界存檔後再關
    await Promise.race([closed, sleep(30000)])
    server?.kill()
  }
  process.exit(0)
}

const input = readline.createInterface({ input: process.stdin })
input.on('line', line => {
  let message
  try { message = JSON.parse(line) } catch { return }
  if (message.type === 'quit') return quit()
  if (message.type === 'say') return bot?.entity && say(message.text)
  if (message.type === 'hint') return hint(message.text)
  if (message.type === 'orders') {
    let result = { ok: false, text: '我還沒進到世界裡' }
    try { if (bot?.entity) result = perform(message.orders) } catch (error) {
      console.error(error)
      result = { ok: false, text: '出了問題，沒有做成' }
    }
    emit('answer', { id: message.id, ...result })
  }
})
input.on('close', quit) // 桌寵關掉或當機時，世界也要存檔關閉
process.on('unhandledRejection', error => console.error('[unhandled]', error))
process.on('uncaughtException', error => console.error('[uncaught]', error))

startServer().then(join).catch(error => {
  emit('stopped', { text: error instanceof Cannot ? error.message : `沒辦法進入世界：${error.message}` })
  quit()
})
