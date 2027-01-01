/**
 * Kitchen timers. They sit above every page, keep running while you move around the site, and come back
 * if the page is reloaded.
 */
import { saved } from './api.js'
import { h } from './dom.js'
import { iconButton } from './widgets.js'

const shelf = document.getElementById('timers')
const RING_FOR = 90 // seconds a finished timer keeps ringing

/** @type {Array<{label: string, end: number}>} Running timers. `end` is a clock time, so a sleeping phone doesn't slow them. */
let running = []
let audio = null

/** Browsers only allow sound after a press, so call this from a click before a timer needs to ring. */
export function allowSound() {
  try {
    audio ??= new AudioContext()
    audio.resume()
  } catch {
    /* No sound on this device. The timer still shows and vibrates. */
  }
}

/** Three short beeps, made here rather than played from a file. */
function beep() {
  if (audio?.state !== 'running') return
  for (let count = 0; count < 3; count++) {
    const start = audio.currentTime + count * 0.28
    const tone = audio.createOscillator()
    const volume = audio.createGain()
    tone.frequency.value = 880
    volume.gain.setValueAtTime(0.25, start)
    volume.gain.exponentialRampToValueAtTime(0.001, start + 0.24)
    tone.connect(volume).connect(audio.destination)
    tone.start(start)
    tone.stop(start + 0.25)
  }
}

/** 95 becomes "01:35". */
function clock(seconds) {
  const two = (value) => String(value).padStart(2, '0')
  const hours = Math.floor(seconds / 3600)
  return `${hours ? `${hours}:` : ''}${two(Math.floor(seconds / 60) % 60)}:${two(seconds % 60)}`
}

/** Starts a timer. @param {string} label Shown beside it, for example "25 minutes". */
export function startTimer(seconds, label) {
  allowSound()
  const timer = { label, end: Date.now() + seconds * 1000 }
  running.push(timer)
  saved.set('timers', running)
  show(timer)
}

/** Puts back timers that were running before a reload. Called once when the site opens. */
export function restoreTimers() {
  const stored = saved.get('timers', [])
  running = (Array.isArray(stored) ? stored : []).filter((timer) => timer.end > Date.now() - RING_FOR * 1000)
  running.forEach(show)
  // After a reload the browser wants a press again before it allows sound. Any press will do.
  if (running.length) addEventListener('pointerdown', allowSound, { once: true })
}

/** Puts a timer on the shelf and keeps it ticking until it is stopped. */
function show(timer) {
  const time = h('b')
  const row = h('div.timer', { role: 'timer' }, time, h('span', timer.label), iconButton('x', 'Stop timer', stop))
  let lastBeep = -10

  /** Takes the timer away. */
  function stop() {
    clearInterval(ticking)
    row.remove()
    running = running.filter((other) => other !== timer)
    saved.set('timers', running)
  }
  /** Runs every moment: counts down, and rings when the time is up. */
  function tick() {
    const left = Math.round((timer.end - Date.now()) / 1000)
    if (left > 0) {
      time.textContent = clock(left)
      return
    }
    time.textContent = 'Done'
    row.classList.add('done')
    if (-left < RING_FOR && -left - lastBeep >= 3) {
      lastBeep = -left
      beep()
      navigator.vibrate?.(300)
    }
  }
  const ticking = setInterval(tick, 500)
  tick()
  shelf.append(row)
}
