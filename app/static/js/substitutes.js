/**
 * Substitutes on a recipe: which ones there are, which were picked, and what they do to the nutrition.
 *
 * Nothing here changes the recipe. What somebody picks is kept in this browser, and shows on the recipe page and in the
 * cooking view only: never in the tags, the search, a shopping list or anybody else's page.
 */
import { api, saved, sharedAddress } from './api.js'
import { h, icon } from './dom.js'
import { rounded } from './label.js'
import { showIngredient, showNote, showPart, splitPart } from './units.js'

/** The facts in the tables on the page: name, heading, unit. */
const SHOWN = [
  ['calories', 'Calories', ''],
  ['fat', 'Fat', ' g'],
  ['carbs', 'Carbs', ' g'],
  ['fiber', 'Fiber', ' g'],
  ['protein', 'Protein', ' g'],
]

/**
 * The substitutes and the nutrition of every ingredient of a recipe. They are fetched the first time they are needed.
 * @param {object} recipe
 * @param {string} [token] For somebody who followed a share link.
 */
export function substitutesOf(recipe, token) {
  const key = `swaps-recipe-${recipe.id}`
  // {place in the recipe: {id of the substitute, line it replaces}}. The line is there in case the recipe was edited since.
  const picked = Object.fromEntries(
    Object.entries(saved.get(key, {})).filter(([place, pick]) => recipe.ingredients[place]?.original === pick.was),
  )
  const servings = recipe.servings || 1
  let lines = null
  let loading = null
  const save = () => saved.set(key, picked)

  const swaps = {
    /** Fetches them. Fine to call more than once. */
    load() {
      loading ||= api(token ? `${sharedAddress(token)}/ingredients` : `/api/recipes/${recipe.id}/ingredients`).then(
        (answer) => {
          lines = answer.lines
          for (const [place, pick] of Object.entries(picked)) {
            if (!lines[place]?.subs.some((sub) => sub.id === pick.id)) delete picked[place] // taken off the list
          }
        },
        (problem) => {
          loading = null // so that it can be tried again
          throw problem
        },
      )
      return loading
    },
    /** How many ingredients are replaced. */
    count: () => Object.keys(picked).length,
    /** The substitutes for the ingredient at a place. */
    options: (place) => lines?.[place]?.subs || [],
    /** The substitute that was picked for a place, if any. */
    at: (place) => picked[place] && lines?.[place]?.subs.find((sub) => sub.id === picked[place].id),
    /** Uses a substitute, or the ingredient itself again when `id` is null. */
    pick(place, id) {
      if (id === null) delete picked[place]
      else picked[place] = { id, was: recipe.ingredients[place].original }
      save()
    },
    /** Goes back to the recipe as it is written. */
    clear() {
      for (const place of Object.keys(picked)) delete picked[place]
      save()
    },
    /** The facts of the ingredient at a place in one serving, or of what it is replaced with. null if unknown. */
    facts(place, sub = swaps.at(place)) {
      const facts = sub ? sub.facts : lines?.[place]?.facts
      return facts && Object.fromEntries(Object.entries(facts).map(([name, value]) => [name, value / servings]))
    },
    /**
     * A recipe's facts for one serving with what was picked: the difference that each substitute makes is added to them, so
     * that this works for the numbers of a site too.
     * @returns {{facts: object, unknown: number[]}} "unknown" has the places whose substitute can't be counted.
     */
    apply(facts) {
      const now = { ...facts }
      const unknown = []
      for (const place of Object.keys(picked).map(Number)) {
        const before = swaps.facts(place, null)
        const after = swaps.facts(place)
        if (!before || !after) {
          unknown.push(place)
          continue
        }
        for (const name of Object.keys(after))
          if (now[name] !== undefined) now[name] = Math.max(0, now[name] + after[name] - before[name])
      }
      if (swaps.count() > unknown.length) {
        delete now.trans_fat // not known for substitutes
        delete now.added_sugar
      }
      return { facts: now, unknown }
    },
  }
  return swaps
}

/** What a substitute is, with its amounts: "½ cup + 1 tbsp honey". */
export const substituteText = (sub, factor, system) =>
  sub.parts.map((part) => showPart(part, sub.for ? 1 : factor, system)).join(' + ')

/** The same for a line of the list, where the amount has a column of its own: [amount, what it is]. */
export function substituteLine(sub, factor, system) {
  const [first, ...others] = sub.parts
  const [amount, name] = splitPart(first, sub.for ? 1 : factor, system)
  return [amount, others.length ? `${name} + ${substituteText({ ...sub, parts: others }, factor, system)}` : name]
}

/** A number for the tables: finer than on the label, where a clove of garlic would be nothing. */
const fine = (name, value) => (name === 'calories' || value >= 9.95 ? Math.round(value) : Math.round(value * 10) / 10)

/** One cell for each fact that the tables show. */
const cells = (facts, round = fine) =>
  SHOWN.map(([name, , unit]) => h('td', { class: name }, facts ? `${round(name, facts[name])}${unit}` : '–'))

/** The top row of a table with facts. */
const headings = (first) =>
  h(
    'thead',
    h(
      'tr',
      h('th', first),
      SHOWN.map(([name, label]) => h('th', { class: name }, label)),
    ),
  )

/**
 * The choices for one ingredient, under its line in the list.
 * @param {(id: number|null) => void} onpick
 */
export function substitutePanel(swaps, place, ingredient, factor, system, onpick) {
  const current = swaps.at(place)
  const choice = (id, name, note, facts) =>
    h(
      'tr',
      h(
        'th',
        { scope: 'row' },
        h(
          'label',
          h('input', {
            type: 'radio',
            name: `sub-${place}`,
            checked: (current?.id ?? null) === id,
            onchange: () => onpick(id),
          }),
          h('span', name, note && h('span.help', note)),
        ),
      ),
      cells(facts),
    )
  const { amount, text } = showIngredient(ingredient, factor, system)
  return h(
    'div.subs',
    { role: 'group', 'aria-label': `Instead of ${ingredient.food || ingredient.name}` },
    h(
      'table',
      headings('In each serving'),
      h(
        'tbody',
        choice(null, `${amount} ${text}`.trim(), 'As written', swaps.facts(place, null)),
        swaps
          .options(place)
          .map((sub) =>
            choice(
              sub.id,
              substituteText(sub, factor, system),
              [sub.for && `Instead of ${sub.for}.`, sub.note && showNote(sub.note, (sub.scale || 1) * factor)]
                .filter(Boolean)
                .join(' '),
              swaps.facts(place, sub),
            ),
          ),
      ),
    ),
  )
}

/** Every ingredient with what it adds to one serving, for under the label. Picked substitutes take their place. */
export function ingredientFacts(swaps, recipe, factor, system) {
  const total = {}
  let counted = false
  const row = (ingredient, place) => {
    const sub = swaps.at(place)
    const facts = swaps.facts(place)
    if (facts) counted = true
    for (const [name] of SHOWN) total[name] = (total[name] || 0) + (facts?.[name] || 0)
    const { amount, text } = showIngredient(ingredient, factor, system)
    const written = `${amount} ${text}`.trim()
    return h(
      'tr',
      h(
        'th',
        { scope: 'row' },
        sub ? [substituteText(sub, factor, system), h('span.help', `Instead of ${written}`)] : written,
      ),
      cells(facts),
    )
  }
  const rows = recipe.ingredients.map(row)
  if (!counted) return null
  return h(
    'div.table.amounts',
    h(
      'table',
      headings(recipe.servings ? 'In each serving' : 'In the whole recipe'),
      h('tbody', rows),
      h('tfoot', h('tr', h('th', { scope: 'row' }, 'Together'), cells(total, rounded))),
    ),
  )
}

/** The button at the end of an ingredient that opens its choices. */
export const swapButton = (ingredient, isOpen, onclick) =>
  h(
    'button.swap',
    {
      type: 'button',
      'aria-expanded': String(isOpen),
      'aria-label': `Substitutes for ${ingredient.food || ingredient.name}`,
      title: 'Substitutes',
      onclick,
    },
    icon('swap'),
  )
