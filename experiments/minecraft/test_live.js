// 用假玩家在真的伺服器裡測每個動作。用暫存的世界和另一個連接埠，不會碰到平常玩的世界。
// 執行：node test_live.js <空的暫存資料夾> move 或 work（裡面要先有自己同意過的 eula.txt）
const path = require('path')
const fs = require('fs')
const os = require('os')
const crypto = require('crypto')
const { spawn } = require('child_process')
const readline = require('readline')
const HOME = path.join(process.env.XIAOYU_EXPERIMENT || path.join(os.homedir(), 'Xiaoyu_Experiment'), 'minecraft')
const load = require('module').createRequire(path.join(HOME, 'package.json'))
const mineflayer = load('mineflayer')
const { Vec3 } = load('vec3')

const folder = path.resolve(process.argv[2])
const part = process.argv[3] // move：移動和打怪；work：採集和合成
const PORT = part === 'move' ? 25598 : Number(process.argv[4] || 25597)
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
const md5 = crypto.createHash('md5').update('OfflinePlayer:Tester').digest()
md5[6] = (md5[6] & 0x0f) | 0x30; md5[8] = (md5[8] & 0x3f) | 0x80
const uuid = md5.toString('hex').replace(/(.{8})(.{4})(.{4})(.{4})(.{12})/, '$1-$2-$3-$4-$5')
fs.writeFileSync(path.join(folder, 'ops.json'), JSON.stringify([{ uuid, name: 'Tester', level: 4, bypassesPlayerLimit: true }]))

const child = spawn(process.execPath, [path.join(__dirname, 'bot.js')], {
  env: { ...process.env, XIAOYU_MC: HOME, XIAOYU_MC_SERVER: folder, XIAOYU_MC_PORT: PORT, XIAOYU_MC_WORLD: JSON.stringify({ 'level-type': 'minecraft\\:flat', 'generate-structures': false, 'view-distance': 6 }) },
  stdio: ['pipe', 'pipe', fs.openSync(path.join(folder, 'bot.log'), 'w')]
})
const events = []
readline.createInterface({ input: child.stdout }).on('line', line => {
  const event = JSON.parse(line)
  events.push(event)
  if (event.event !== 'status') console.log('   ', line)
})
let id = 0
const wait = async (test, seconds, from = 0) => {
  for (let i = 0; i < seconds * 10; i++) {
    const found = events.slice(from).find(test)
    if (found) return found
    await sleep(100)
  }
}
const until = async (test, seconds) => {
  for (let i = 0; i < seconds * 10; i++) { if (test()) return true; await sleep(100) }
  return false
}
const order = async (...orders) => {
  const from = events.length
  child.stdin.write(JSON.stringify({ type: 'orders', id: ++id, orders: orders.map(([name, args]) => ({ name, args })) }) + '\n')
  const mine = id
  return { from, answer: await wait(e => e.event === 'answer' && e.id === mine, 5, from) }
}
const finish = async (seconds, ...orders) => {
  const { from } = await order(...orders)
  return await wait(e => e.event === 'done', seconds, from) || { ok: false, text: '超過時間' }
}
let failed = 0
const check = (label, ok, detail = '') => { if (!ok) failed++; console.log(`${ok ? '通過' : '失敗'}　${label}　${detail}`) }

async function main () {
  const started = Date.now()
  check('世界開起來、角色進場', await wait(e => e.event === 'ready', 120), `${Math.round((Date.now() - started) / 1000)} 秒`)
  const me = mineflayer.createBot({ host: '127.0.0.1', port: PORT, username: 'Tester', auth: 'offline', version: '1.21.1' })
  await new Promise(resolve => me.once('spawn', resolve))
  const run = async text => { me.chat('/' + text); await sleep(150) }
  const him = () => me.players.Xiaoyu?.entity
  const near = () => him() ? him().position.distanceTo(me.entity.position) : 999
  const have = pattern => me.inventory.items().filter(i => pattern.test(i.name)).reduce((n, i) => n + i.count, 0)
  check('認得主人', await wait(e => e.event === 'owner_joined' && e.name === 'Tester', 5))

  // 平坦的測試場：y=100 的草地平台，種兩棵樹，旁邊有一間原木小屋
  await run('gamerule doMobSpawning false')
  await run('time set day')
  await run('gamemode creative')
  await run('tp Tester 20 120 20')
  await run('forceload add 0 0 60 60')
  await sleep(3500)
  await sleep(1500)
  check('主人在高空，他過來也不會摔死', !events.some(e => e.event === 'died'))
  await run('fill 0 95 0 60 98 60 stone')
  await run('fill 0 99 0 60 99 60 grass_block')
  await run('tp Tester 20 100 20')
  await sleep(500)
  check('測試場準備好了', me.blockAt(new Vec3(20, 99, 20))?.name === 'grass_block')
  await run('tp Xiaoyu 24 100 20')
  for (let y = 100; y < 124; y += 8) await run(`fill 0 ${y} 0 60 ${y + 7} 60 air`)
  await run('place feature minecraft:oak 35 100 20')
  await run('place feature minecraft:birch 35 100 30')
  await run('place feature minecraft:oak 10 100 35')
  await run('place feature minecraft:oak 45 100 25')
  await run('place feature minecraft:oak 30 100 8')
  await run('fill 26 100 16 26 102 18 oak_log')
  await run('tp Tester 20 100 20')
  await sleep(1500)
  await run('gamemode survival')

  check('跟在旁邊', await until(() => near() < 5, 10), near().toFixed(1))
  await run('tp Tester 20 100 31')
  check('主人走開會跟上', await until(() => near() < 5, 12), near().toFixed(1))

  me.chat('幫我砍樹')
  check('聽得到主人打的字', await wait(e => e.event === 'chat' && e.text === '幫我砍樹', 3))

  await (part === 'move' ? move : work)()

  async function work () {
    let result = await finish(90, ['gather', { kind: '木頭', amount: 4 }], ['give', { kind: '木頭', amount: 4 }])
    await until(() => have(/_log$/) >= 4, 4)
    check('砍樹再拿給主人', result.ok && have(/_log$/) >= 4, `${result.text}（主人收到 ${have(/_log$/)}）`)
    const wall = [16, 17, 18].every(z => [100, 101, 102].every(y => me.blockAt(new Vec3(26, y, z))?.name === 'oak_log'))
    check('沒有拆掉原木小屋', wall)

    result = await finish(120, ['craft', { kind: '鎬子', amount: 1 }])
    const tools = () => events.filter(e => e.event === 'status').pop().items
    await sleep(2200)
    check('從砍樹開始做出木鎬', result.ok && tools().木鎬, `${result.text} ${JSON.stringify(tools())}`)
    result = await finish(90, ['gather', { kind: '石頭', amount: 5 }])
    check('挖石頭', result.ok, result.text)
    result = await finish(90, ['craft', { kind: '劍', amount: 1 }], ['craft', { kind: '火把', amount: 4 }])
    check('做得到的做，做不到的老實說', !result.ok && /石劍/.test(result.text) && /煤/.test(result.text), result.text)
    result = await finish(20, ['gather', { kind: '鑽石', amount: 1 }])
    check('找不到的東西會說找不到', !result.ok, result.text)
  }

  async function move () {
    let from = events.length
    await order(['gather', { kind: '石頭', amount: 60 }])
    await sleep(4000)
    await order(['stay', {}])
    await sleep(3000)
    const last = events.filter(e => e.event === 'status').pop()
    check('做到一半可以叫停', last.doing === '在原地等' && !events.slice(from).some(e => e.event === 'done'), last.doing)
    await order(['come', {}])
    check('叫他過來', await until(() => near() < 4, 15), near().toFixed(1))

    await run('time set midnight')
    from = events.length
    await run('execute at Tester run summon zombie ~6 ~ ~ {IsBaby:0b}')
    check('打倒靠近的殭屍', await wait(e => e.event === 'killed', 30, from), `主人生命 ${me.health}`)
    check('天黑會提醒', events.some(e => e.event === 'night'))
    from = events.length
    await run('execute at Tester run summon creeper ~7 ~ ~ {NoAI:1b}')
    check('苦力怕會警告', await wait(e => e.event === 'creeper', 5, from))
    await run('kill @e[type=creeper]')
    await order(['guard', { on: false }])
    from = events.length
    await run('execute at Tester run summon zombie ~5 ~ ~ {NoAI:1b}')
    check('叫他別打就不打', !(await wait(e => e.event === 'killed', 6, from)))
    await run('kill @e[type=zombie]')
    await order(['guard', { on: true }])

    await run('fill 2 95 45 12 99 55 water')
    await order(['stay', {}])
    await run('tp Xiaoyu 7 95 50')
    await sleep(400)
    check('在水裡會浮上來', await until(() => him()?.position.y > 99, 10), him()?.position.y.toFixed(1))
    await order(['come', {}])
    check('從水裡走回來', await until(() => near() < 4, 20), near().toFixed(1))

    await run('tp Tester 20 -60 420')
    check('離太遠會回到身邊', await until(() => near() < 6, 25), near().toFixed(1))
    from = events.length
    await run('kill Xiaoyu')
    check('死掉會重新出生並回來', await wait(e => e.event === 'died', 5, from) && await until(() => near() < 6, 25), near().toFixed(1))
    from = events.length
    await run('advancement grant Tester only minecraft:story/mine_stone')
    check('看得到主人的成就', await wait(e => e.event === 'advancement', 5, from))
    let shown = ''
    me._client.on('action_bar', packet => { shown = JSON.stringify(packet.text) })
    child.stdin.write(JSON.stringify({ type: 'hint', text: '聽到：幫我"砍樹"\n/kill Tester' }) + '\n')
    check('聽到的話會顯示在畫面上', await until(() => shown.includes('聽到：幫我'), 3) && me.health > 0, shown)
    let heard = ''
    me.on('chat', (who, text) => { if (who === 'Xiaoyu') heard += text })
    child.stdin.write(JSON.stringify({ type: 'say', text: '/kill Tester\n主人你好～\u0007' }) + '\n')
    await sleep(1000)
    check('說的話不會變成指令', heard.includes('主人你好') && me.health > 0, heard)
  }

  me.quit()
  check('知道主人離開', await wait(e => e.event === 'owner_left', 5))
}

main().catch(error => { failed++; console.error(error) }).finally(async () => {
  const closed = new Promise(resolve => child.once('exit', resolve))
  child.stdin.end() // 模擬桌寵突然關掉
  const code = await Promise.race([closed, sleep(35000).then(() => '沒有關閉')])
  const log = fs.readFileSync(path.join(folder, 'logs', 'latest.log'), 'utf8')
  check('關掉後世界有存檔、伺服器有關閉', code === 0 && /All dimensions are saved/.test(log), String(code))
  console.log(failed ? `${failed} 項沒過` : '全部通過')
  process.exit(failed ? 1 : 0)
})
