// Exercise the player script with a controlled clock and no real sound or device.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'

const template = readFileSync(new URL('player.html', import.meta.url), 'utf8')
const script = template.split('<script>')[1].split('</script>')[0]
for (const sound of [false, true]) {
  const song = ['Song', 'Artist', 180, 'Album', null]
  if (sound) song.push('test.mp3')
  const library = [{name:'Mix', mix:true, tracks:[song], cover:'', tint:''}]
  const elements = new Map()
  const noop = () => {}
  function element(id) {
    if (['target', 'fill'].includes(id)) return null
    if (!elements.has(id)) elements.set(id, {
      value:({home:'Playlists', density:'2', level:'78', behavior:'play'})[id],
      style:{setProperty:noop}, classList:{add:noop, remove:noop, toggle:noop, contains:()=>false},
      querySelector:element, insertAdjacentHTML:noop, addEventListener:noop, blur:noop
    })
    return elements.get(id)
  }
  const context = vm.createContext({
    document:{getElementById:element, querySelectorAll:()=>[], addEventListener:noop},
    Audio:class {
      currentTime=0
      calls=0
      play(){ this.calls++; return Promise.resolve() }
      pause(){}
    },
    window:{}, performance:{now:()=>0}, matchMedia:()=>({matches:true}),
    setInterval:noop, setTimeout:(fn,ms)=>({fn,ms}), clearTimeout:timer=>{if(timer)timer.fn=null}
  })
  const run = code => vm.runInContext(code, context)
  run(script.replace('/*LIBRARY*/[]', JSON.stringify(library)))
  function cycle() {
    run("beginPower('P')")
    assert.equal(run('powerTimer.ms'),5000)
    run('powerTimer.fn()')
    assert.ok(run('off && paused'))
    run("beginPower('P')")
    assert.ok(run("!off && view==='grid'"))
  }
  cycle()
  assert.ok(run('paused && !track()'))
  run("act('ok'); seconds=audio.currentTime=30; beginPower('P'); cancelPower()")
  assert.ok(run('!paused && !off && !powerTimer.fn'))
  cycle()
  assert.ok(run('!paused && seconds===30 && track()===songs[0]'))
  assert.equal(run('audio.calls'),sound ? 2 : 0)
  run("act('note'); act('ok')")
  assert.ok(run('paused'))
  cycle()
  assert.ok(run('paused && seconds===30 && track()===songs[0]'))
  assert.equal(run('audio.calls'),sound ? 2 : 0)
  run("act('note'); act('ok'); beginPower('P'); powerTimer.fn(); $('reset').onclick()")
  cycle()
  assert.ok(run('paused && seconds===0 && !track()'))
  console.log('Power-cycle checks passed for', sound ? 'simulated local audio' : 'silent demo')
}
