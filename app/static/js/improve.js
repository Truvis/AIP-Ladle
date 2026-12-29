/**
 * What AI would change about a recipe, next to how it is now, and the earlier versions of a recipe.
 * Used on the recipe page and on the page with the tools for the whole library.
 */
import { api } from './api.js'
import { fill, h } from './dom.js'
import { dayOf, plural, showDay } from './format.js'
import { FACTS, rounded } from './label.js'
import { checkbox, confirmAction, dialog, guard, toast } from './widgets.js'

/** What each kind of change is called, and how its new value is shown. */
const CHANGES = {
  steps: [
    'Steps written out in full',
    (value) =>
      rows(
        value.map((step) => [step.section, step.text]),
        true,
      ),
  ],
  sections: [
    'Headings for the ingredients',
    (value, now) => rows(now.ingredients.map((line, index) => [value[index], line.text])),
  ],
  description: ['Description', (value) => h('p', value)],
  servings: ['Servings', (value) => h('p', String(value))],
  prep_min: ['Preparation time', (value) => h('p', `${value} minutes`)],
  cook_min: ['Cooking time', (value) => h('p', `${value} minutes`)],
  tags: ['Tags', (value) => h('p', value.join(', '))],
  nutrition: [
    'Nutrition for one serving (an estimate)',
    (value) =>
      h(
        'p',
        FACTS.filter(([name]) => value[name] !== undefined)
          .map(([name, text, unit]) => `${text} ${rounded(name, value[name])} ${unit}`.trim())
          .join(', '),
      ),
  ],
}

/** Rows of [heading, text] with each heading once. */
function rows(items, numbered = false) {
  let last = ''
  let number = 0
  return h(
    'div.rows',
    items.map(([heading, text]) => {
      const title = heading && heading !== last && h('h4', heading)
      last = heading
      return [title, h('p', numbered && h('b', `${++number}. `), text)]
    }),
  )
}

/**
 * One suggestion, with a tick box for each change.
 * @param {object} suggestion {title, changes, warnings, now} from the server.
 * @param {Set<string>} use Which changes are ticked. Changed in place.
 */
export function suggestionView({ changes, warnings, now }, use) {
  const names = Object.keys(CHANGES).filter((name) => name in changes)
  return h(
    'div.stack.suggestion',
    warnings.length > 0 &&
      h(
        'div.note.warn',
        warnings.map((warning) => h('p', warning)),
      ),
    !names.length && h('p.soft', 'The AI has nothing to change here.'),
    names.map((name) => {
      const [label, show] = CHANGES[name]
      const old = name === 'steps' && now.steps.length > 0
      return h(
        'section.stack.tight',
        checkbox(h('b', label), use.has(name), (on) => (on ? use.add(name) : use.delete(name))),
        h('div.new', show(changes[name], now)),
        old &&
          h(
            'details',
            h('summary', 'How it is now'),
            rows(
              now.steps.map((step) => [step.section, step.text]),
              true,
            ),
          ),
      )
    }),
  )
}

/** Asks AI about one recipe and lets somebody choose what to use. Calls `ondone` if the recipe was changed. */
export async function improve(id, ondone) {
  const box = h('div.busy', { role: 'status' }, h('i.spinner'), 'The AI is reading the recipe. This can take a minute.')
  const use = new Set()
  let suggestion = null
  const button = h('button.btn.main', { type: 'button', disabled: true }, 'Use what is ticked')
  const waiting = dialog(
    'Improve with AI',
    () => h('div', box),
    (close) => {
      button.addEventListener('click', () => close(true))
      return [h('button.btn', { type: 'button', onclick: () => close(false) }, 'Don’t change anything'), button]
    },
    { wide: true },
  )
  api(`/api/recipes/${id}/suggestion`, 'POST').then(
    (answer) => {
      suggestion = answer
      // Steps that failed a check aren't ticked, so using them takes a decision.
      for (const name of Object.keys(answer.changes)) if (name !== 'steps' || !answer.warnings.length) use.add(name)
      box.className = ''
      fill(box, suggestionView(answer, use))
      button.disabled = !Object.keys(answer.changes).length
    },
    (error) => {
      box.className = 'note bad'
      box.textContent = error.message
    },
  )
  const ok = await waiting
  if (!suggestion) return
  await guard(async () => {
    await api(`/api/recipes/${id}/suggestion`, 'PUT', { use: ok ? [...use] : [] })
    if (!ok || !use.size) return
    toast('Changed. How it was is kept under “Earlier versions”.')
    ondone()
  })()
}

/** Lists the earlier versions of a recipe, to look at and to bring back. */
export const showVersions = guard(async (id, ondone) => {
  const { versions } = await api(`/api/recipes/${id}/versions`)
  const back = await dialog(
    'Earlier versions',
    (close) => {
      if (!versions.length) return h('p.soft', 'This recipe hasn’t been changed since versions are kept.')
      const row = (version) => {
        const { data } = version
        const restore = guard(async () => {
          const text = 'The recipe goes back to how it was then. How it is now is kept in this list.'
          if (await confirmAction('Bring this version back?', text, 'Bring back', false)) close(version.id)
        })
        return h(
          'details.version',
          h(
            'summary',
            h('b', `Before: ${version.why}`),
            h('span.help', ` ${showDay(dayOf(version.created_at))}${version.name ? `, by ${version.name}` : ''}`),
          ),
          h(
            'div.stack',
            h(
              'p',
              h('b', data.title),
              `. ${plural(data.ingredients.length, 'ingredient')}, ${plural(data.steps.length, 'step')}.`,
            ),
            rows(data.ingredients.map((line) => [line.section, line.text])),
            rows(
              data.steps.map((step) => [step.section, step.text]),
              true,
            ),
            h('div', h('button.btn', { type: 'button', onclick: restore }, 'Bring this version back')),
          ),
        )
      }
      return h('div', versions.map(row))
    },
    null,
    { wide: true },
  )
  if (!back) return
  await api(`/api/recipes/${id}/versions/${back}`, 'POST')
  toast('Brought back')
  ondone()
})
