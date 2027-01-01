/**
 * The cooking view: one step at a time in large type, with the amounts that step needs.
 * Move with the buttons, the arrow keys or a swipe. The screen stays on if the browser allows it.
 */
import { recordMade } from '../actions.js'
import { state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { progressOf } from '../progress.js'
import { go } from '../router.js'
import { substituteLine, substitutesOf } from '../substitutes.js'
import { convertTemperatures, showIngredient } from '../units.js'
import { dialog, guard, iconButton } from '../widgets.js'
import { loadRecipe, preferredUnits, wantedServings, stepAmounts, stepText } from './recipe.js'

const SWIPE = 70 // how far a finger has to move sideways, in pixels

/** /recipe/:id/cook, and /shared/:token/cook for someone who followed a share link. */
export default async function cookPage(root, params, id, token) {
  const recipe = await loadRecipe(id, token)
  const address = token ? `/shared/${token}` : `/recipe/${id}`
  const written = recipe.servings || 1
  const wanted = wantedServings(params, recipe)
  const factor = wanted / written
  const system = preferredUnits()
  const last = recipe.steps.length // one past the final step: the "all done" screen
  const canRecord = state.user && !token
  const progress = progressOf(recipe.id) // shared with the checklist on the recipe page
  const swaps = substitutesOf(recipe, token) // what was picked on the recipe page
  if (swaps.count()) await swaps.load().catch(() => {})
  let position = Math.min(Math.max(0, Math.trunc(Number(params.get('step'))) || 0), last)

  /* keep the screen on. The browser drops this whenever the page is hidden, so ask again on return. */
  let wakeLock = null
  const stayAwake = async () => {
    if (document.visibilityState !== 'visible') return
    try {
      wakeLock = await navigator.wakeLock?.request('screen')
    } catch {
      /* Needs https, and enough battery on some phones. */
    }
  }
  stayAwake()
  document.addEventListener('visibilitychange', stayAwake)

  /* drawing */

  const segments = recipe.steps.map(() => h('i'))
  const stage = h('div.stage')
  const back = h('button.btn', { type: 'button', onclick: () => move(-1) }, icon('left'), 'Back')
  const next = h('button.btn.main', { type: 'button', onclick: guard(() => move(1)) })

  /** Shows the step we are at, large, and how far along that is. */
  function draw() {
    for (const [index, segment] of segments.entries())
      segment.className = index < position ? 'done' : index === position ? 'now' : ''
    back.disabled = position === 0
    const step = recipe.steps[position]
    if (!step) {
      fill(next, canRecord ? [icon('check'), 'I made this'] : 'Close')
      fill(stage, h('p.instruction', 'All done. Enjoy your meal.'), recipe.notes && h('p.pre.soft', recipe.notes))
      return
    }
    fill(next, position === last - 1 ? 'Finish' : 'Next', icon('right'))
    fill(
      stage,
      h('p.soft', `Step ${position + 1} of ${last}${step.section ? `, ${step.section}` : ''}`),
      h('p.instruction', stepText(convertTemperatures(step.text, system))),
      stepAmounts(step, recipe, factor, system, swaps),
    )
  }

  /** Goes forwards or backwards. Going past the end records the meal and closes. */
  async function move(by) {
    if (position + by > last) {
      if (canRecord && !(await recordMade({ ...recipe, servings: wanted }))) return
      progress.clear() // cooked, so the next time starts with a clean list
      go(address)
      return
    }
    if (by > 0 && position < last) progress.set('steps', position, true) // moving on means this step is done
    position = Math.max(0, position + by)
    draw()
    stage.scrollTop = 0
  }

  const showIngredients = () =>
    dialog('Ingredients', () =>
      h(
        'div',
        recipe.ingredients.map((ingredient, index) => {
          const { amount, text } = showIngredient(ingredient, factor, system)
          const sub = swaps.at(index)
          const [quantity, name] = sub ? substituteLine(sub, factor, system) : [amount, text]
          const check = (event) => progress.set('ingredients', index, event.target.checked)
          const box = h('input.round', {
            type: 'checkbox',
            checked: progress.has('ingredients', index),
            onchange: check,
          })
          return h('label.ingredient', box, h('b.amount', quantity), ' ', h('span', name))
        }),
      ),
    )

  /* keys and swipes */

  const onKey = guard(async (event) => {
    if (document.querySelector('dialog[open]')) return
    if (event.key === 'ArrowRight') await move(1)
    else if (event.key === 'ArrowLeft') await move(-1)
    else if (event.key === 'Escape') go(address)
  })
  document.addEventListener('keydown', onKey)

  let touch = null
  stage.addEventListener('touchstart', (event) => (touch = event.touches[0]), { passive: true })
  stage.addEventListener(
    'touchend',
    (event) => {
      if (!touch) return
      const across = event.changedTouches[0].clientX - touch.clientX
      const down = event.changedTouches[0].clientY - touch.clientY
      touch = null
      const isSwipe = Math.abs(across) > SWIPE && Math.abs(across) > Math.abs(down) * 2
      if (!isSwipe) return
      const by = across < 0 ? 1 : -1
      if (position + by <= last) move(by) // finishing takes a press, so a stray swipe can't do it
    },
    { passive: true },
  )

  draw()
  fill(
    root,
    h(
      'div.cook',
      h(
        'header',
        iconButton('x', 'Stop cooking', () => go(address)),
        h('h2.grow', recipe.title),
        h('button.btn', { type: 'button', onclick: showIngredients }, 'Ingredients'),
      ),
      h('div.segments', { 'aria-hidden': 'true' }, segments),
      stage,
      h('footer', back, next),
    ),
  )
  return () => {
    wakeLock?.release?.().catch(() => {})
    document.removeEventListener('visibilitychange', stayAwake)
    document.removeEventListener('keydown', onKey)
  }
}
