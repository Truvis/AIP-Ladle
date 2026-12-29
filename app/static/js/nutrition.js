/** Looking into the nutrition of a recipe, and changing it: for this recipe, or for a food in all recipes. */
import { api, state } from './api.js'
import { fill, h } from './dom.js'
import { FACTS, rounded } from './label.js'
import { dialog, field, guard, segmented, toast } from './widgets.js'

/** What can be filled in for a food: the facts of 100 g, without the two that the table doesn't have. */
const FOOD_FACTS = FACTS.filter(([name]) => name !== 'trans_fat' && name !== 'added_sugar')

/** A row of small number fields. `values` is changed as they are typed in. */
const numberFields = (facts, values) =>
  h(
    'div.fact-fields',
    facts.map(([name, label, unit]) => {
      const box = h('input', {
        inputmode: 'decimal',
        value: values[name] ?? '',
        oninput: () => (values[name] = box.value.trim()),
      })
      return field(unit ? `${label} (${unit})` : label, box)
    }),
  )

/** Where the values of an ingredient come from, in a few words. */
const ORIGIN = { person: 'Your values', ai: 'From AI', table: '', '': 'Nothing known' }

/**
 * Shows where a recipe's numbers come from, and lets somebody choose or change them.
 * @returns {Promise<boolean>} Whether anything was changed.
 */
export async function editNutrition(recipe) {
  let changed = false
  let found = await api(`/api/recipes/${recipe.id}/nutrition`)
  let use = found.source === 'ai' ? 'person' : found.source
  const own = { ...found.facts }
  const box = h('div.stack')

  const summary = (facts) =>
    h(
      'p',
      FACTS.filter(([name]) => facts[name] !== undefined && facts[name] !== null)
        .map(([name, label, unit]) => `${label} ${rounded(name, facts[name])}${unit ? ` ${unit}` : ''}`)
        .join(', '),
    )
  const ingredient = (line) =>
    h(
      'div.line',
      h('span.grow', line.text, ORIGIN[line.from] && h('span.help', ORIGIN[line.from])),
      h(
        'span.soft.nowrap',
        line.grams === null
          ? line.counts
            ? 'Not counted'
            : ''
          : `${Math.round(line.grams)} g, ${Math.round(line.facts.calories)} kcal`,
      ),
      state.user.admin &&
        line.food_id &&
        h(
          'button.link',
          {
            type: 'button',
            'aria-label': `Change ${line.food}`,
            onclick: guard(async () => {
              if (!(await editFoodFacts({ id: line.food_id, name: line.food }))) return
              changed = true
              found = await api(`/api/recipes/${recipe.id}/nutrition`)
              draw()
            }),
          },
          'Change',
        ),
    )

  function draw() {
    const kinds = [
      found.site && ['site', 'From the site'],
      ['ingredients', 'From the ingredients'],
      ['person', 'My own numbers'],
    ].filter(Boolean)
    fill(
      box,
      segmented(kinds, use, (value) => ((use = value), draw()), 'Where the numbers come from'),
      h('p.help', found.servings ? 'For one serving.' : 'Say how many servings this makes, and it can be worked out.'),
      use === 'site' && summary(found.site),
      use === 'person' && numberFields(FACTS, own),
      use === 'ingredients' && [
        found.ingredients
          ? summary(found.ingredients)
          : found.servings && h('p', 'Too many ingredients have no usable amount to add this up.'),
        h('h3', 'What each ingredient adds to the whole recipe'),
        h('div', found.lines.map(ingredient)),
      ],
    )
  }
  draw()

  const saved = await dialog(
    'Nutrition',
    () => box,
    (close) => [
      h('button.btn', { type: 'button', onclick: () => close() }, 'Cancel'),
      h(
        'button.btn.main',
        {
          type: 'button',
          onclick: guard(async () => {
            await api(`/api/recipes/${recipe.id}/nutrition`, 'PUT', { use, facts: own })
            close(true)
          }),
        },
        'Save',
      ),
    ],
    { wide: true },
  )
  if (saved) toast('Nutrition saved')
  return Boolean(saved) || changed
}

/** Where the values of a food are from, in words. The text is explained at the top of app/nutrition_seed.txt. */
export function originText(from) {
  const table = (code) => (code === 'c' ? 'CIQUAL' : 'USDA')
  const name = (entry) => entry.replace(/^[ucf]\d+ /, '').replace(/ x [\d.]+$/, '')
  if (!from) return ''
  if (from.startsWith('mix ')) {
    const parts = from.slice(4).split(/ \+ (?=[\d.]+% )/)
    const names = parts.map((part) => part.replace(/^[\d.]+% ([ucf]\d+ )?/, ''))
    return `Worked out from what is in it: ${names.join('; ')}`
  }
  const [first, ...others] = from.split(/ \/ (?=[ucf]\d+ )/)
  if (first.startsWith('~')) return `${table(first[1])}, the closest there is: ${name(first.slice(1))}`
  const also = [...new Set(others.map((other) => table(other[0])))].filter((one) => one !== table(first[0]))
  return `${table(first[0])}: ${name(first)}${also.length ? `. ${also.join(' and ')} agrees` : ''}`
}

/**
 * The box to look something up in the official tables.
 * @param {(entry: {code: string, name: string, values: object, portions: object}) => void} choose Called with the entry.
 */
function referenceBox(start, choose) {
  const list = h('div.reference')
  let asked = 0
  const find = guard(async (text) => {
    const now = ++asked
    const { foods } = await api(`/api/reference?${new URLSearchParams({ q: text })}`)
    if (now !== asked) return // a later answer is on its way
    fill(
      list,
      foods.map((entry) =>
        h(
          'button.pick',
          { type: 'button', onclick: () => choose(entry) },
          h('span.grow', entry.name, h('span.help', `${entry.code[0] === 'c' ? 'CIQUAL' : 'USDA'}, ${entry.group}`)),
          h('b', `${Math.round(entry.values.calories ?? 0)} cal`),
        ),
      ),
      text.trim() && !foods.length && h('p.soft', 'Nothing with all those words.'),
    )
  })
  let timer
  const type = (event) => {
    const text = event.target.value
    clearTimeout(timer)
    timer = setTimeout(() => find(text), 250)
  }
  find(start)
  return h(
    'details',
    h('summary', 'Take the values of an official entry'),
    h(
      'div.stack',
      h('input', { type: 'search', value: start, 'aria-label': 'Search the official tables', oninput: type }),
      list,
    ),
  )
}

/**
 * Changes what 100 g of a food contains, which every recipe with it is worked out with. For admins.
 * @param {{id: number, name: string, kind?: string}} food With `kind` it is about one kind, such as "80%, 80/20".
 * @returns {Promise<boolean|undefined>} Whether it was changed.
 */
export async function editFoodFacts(food) {
  const path = `/api/names/food/${food.id}/facts`
  const { kind = '' } = food
  const found = await api(`${path}?${new URLSearchParams({ kind })}`)
  const { source, built_in: builtIn } = found
  const now = { ...found.values }
  let chosen = null // the entry that was picked from an official table
  const box = h('div')
  const weights = [
    ['cup', '1 cup weighs', 'g'],
    ['each', 'One weighs', 'g'],
  ]
  const draw = () => fill(box, numberFields([...FOOD_FACTS, ...weights], now))
  draw()
  const said = {
    table: `These are the built-in values. ${originText(found.from)}.`,
    person: found.from ? `Somebody here chose these. ${originText(found.from)}.` : 'Somebody here filled these in.',
    ai: 'AI filled these in. Check them against a package if it matters.',
    '': 'Nothing is known about this food yet. The label on a package has the values for 100 g.',
  }[source]
  const picked = h('p.help', { role: 'status' })
  const choose = (entry) => {
    chosen = entry
    for (const [name] of FOOD_FACTS) now[name] = entry.values[name] ?? 0
    const cup = Object.entries(entry.portions).find(([what]) => /^1 cup\b/.test(what))
    if (cup) now.cup = cup[1]
    fill(picked, `Filled in from ${originText(`${entry.code} ${entry.name}`)}. Save to use it.`)
    draw()
  }
  const askAi = guard(async (event) => {
    const button = event.currentTarget
    button.disabled = true
    try {
      Object.assign(now, (await api(`${path}/ai`, 'POST')).values)
      draw()
    } finally {
      button.disabled = false
    }
  })
  const done = await dialog(
    `What 100 g of ${food.name} contains`,
    () => [
      kind && h('p', h('b', `Only for lines with: ${kind}`)),
      h('p.soft', said, ' Changes count for every recipe.'),
      picked,
      box,
      referenceBox(food.name, choose),
      state.site.ai && !kind && h('div', h('button.btn', { type: 'button', onclick: askAi }, 'Fill in with AI')),
    ],
    (close) => {
      const send = (body) =>
        guard(async () => (await api(path, 'PUT', { values: body, kind, code: chosen?.code }), close(true)))
      return [
        builtIn &&
          source !== 'table' &&
          h('button.btn', { type: 'button', onclick: send(null) }, 'Use the built-in values'),
        h('button.btn.main', { type: 'button', onclick: (event) => send(now)(event) }, 'Save'),
      ]
    },
    { wide: true },
  )
  if (done) toast('Saved. All recipes with it were updated.')
  return done
}
