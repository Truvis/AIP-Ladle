/**
 * The Nutrition Facts label, laid out and rounded like the one on food packages in the US.
 *
 * The daily values and the rounding are those of the FDA, for 2,000 calories a day.
 */
import { h } from './dom.js'

/** What 100% of a day is, in the unit of the label. */
const DAILY = {
  fat: 78,
  saturated_fat: 20,
  cholesterol: 300,
  sodium: 2300,
  carbs: 275,
  fiber: 28,
  added_sugar: 50,
}
/** The lines between Calories and Protein: name, text, unit, and how far it is moved in. */
const LINES = [
  ['fat', 'Total Fat', 'g', 0],
  ['saturated_fat', 'Saturated Fat', 'g', 1],
  ['trans_fat', 'Trans Fat', 'g', 1],
  ['cholesterol', 'Cholesterol', 'mg', 0],
  ['sodium', 'Sodium', 'mg', 0],
  ['carbs', 'Total Carbohydrate', 'g', 0],
  ['fiber', 'Dietary Fiber', 'g', 1],
  ['sugar', 'Total Sugars', 'g', 1],
  ['added_sugar', 'Includes added sugars', 'g', 2],
  ['protein', 'Protein', 'g', 0],
]

/** Every fact with its name and unit, for forms and filters. */
export const FACTS = [['calories', 'Calories', ''], ...LINES.map(([name, text, unit]) => [name, text, unit])]

/** Rounds to a multiple of `step`. */
const nearest = (value, step) => Math.round(value / step) * step

/** A number the way the label rounds it. */
export function rounded(name, value) {
  if (name === 'calories') return value < 5 ? 0 : value <= 50 ? nearest(value, 5) : nearest(value, 10)
  if (name === 'sodium') return value < 5 ? 0 : value <= 140 ? nearest(value, 5) : nearest(value, 10)
  if (name === 'cholesterol') return value < 2 ? 0 : nearest(value, 5)
  if (name.endsWith('fat')) return value < 0.5 ? 0 : value < 5 ? nearest(value, 0.5) : Math.round(value)
  return value < 0.5 ? 0 : Math.round(value)
}

/**
 * @param {{facts: Record<string, number>, source: string, share: number, left_out: string[]}} nutrition From the server.
 * @param {{servings?: number, whole?: boolean}} recipe whole: the numbers are for all of it, without a serving to compare
 */
export function nutritionLabel({ facts }, recipe) {
  const line = ([name, text, unit, level]) => {
    if (facts[name] === undefined) return null
    const value = rounded(name, facts[name])
    const daily = DAILY[name] && Math.round((100 * facts[name]) / DAILY[name])
    return h(
      'tr',
      { class: `level-${level}` },
      h('th', { scope: 'row' }, level ? text : h('b', text), ` ${value} ${unit}`),
      h('td', DAILY[name] && !recipe.whole ? h('b', `${daily}%`) : ''),
    )
  }
  const count = recipe.servings && `${Math.round(recipe.servings * 10) / 10} servings per recipe`
  return h(
    'section.facts-label',
    { 'aria-label': 'Nutrition Facts' },
    h('h3', 'Nutrition Facts'),
    count && h('p', count),
    h(
      'p.serving',
      h('b', recipe.whole ? 'Numbers for' : 'Serving size'),
      h(
        'b',
        recipe.whole
          ? 'The whole recipe'
          : recipe.servings
            ? `1/${Math.round(recipe.servings * 10) / 10} of the recipe`
            : '1 serving',
      ),
    ),
    h('p.amount', h('b', recipe.whole ? 'Amount in all of it' : 'Amount per serving')),
    facts.calories !== undefined &&
      h('p.calories', h('span', 'Calories'), h('span', String(rounded('calories', facts.calories)))),
    h(
      'table',
      h('thead', h('tr', h('th', { class: 'sr-only' }, 'Nutrient'), !recipe.whole && h('th', '% Daily Value*'))),
      h('tbody', LINES.map(line)),
    ),
    !recipe.whole &&
      h(
        'p.daily',
        '* The % Daily Value tells you how much a nutrient in a serving contributes to a daily diet. 2,000 calories a day is used for general nutrition advice.',
      ),
  )
}
