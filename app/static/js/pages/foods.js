/** The two lists behind the nutrition and the substitutes of a recipe, where an admin can look things up and change them. */
import { api } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { capital, plural } from '../format.js'
import { editFoodFacts, originText } from '../nutrition.js'
import { reload } from '../router.js'
import { completing, confirmAction, dialog, field, guard, lineSource, segmented, toast } from '../widgets.js'
import { layout, table } from './settings.js'

const MOST_FOODS = 120 // more than this is slow to draw, and nobody scrolls that far without searching

/** What was searched for on each page. Kept outside them, so that saving one food doesn't lose the place. */
const kept = { nutrition: { search: '', show: 'all' }, substitutes: { search: '', show: 'all' } }

/** The search box and the choice above a list. `draw` is called after each change. */
function tools(view, choices, placeholder, draw, button) {
  const type = (event) => ((view.search = event.target.value), draw())
  return [
    h(
      'div.row.between',
      segmented(choices, view.show, (value) => ((view.show = value), draw()), 'Show'),
      button,
    ),
    h('input', { type: 'search', placeholder, 'aria-label': placeholder, value: view.search, oninput: type }),
  ]
}

/** Said under a list that was cut off, so nobody thinks the rest is missing. */
const cutOff = (count) =>
  count > MOST_FOODS && h('p.soft', `The first ${MOST_FOODS} of ${count} foods. Search to find the others.`)

/** Foods whose name has all the words, those that start with them first. */
function search(foods, text) {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean)
  const found = foods.filter((food) => words.every((word) => food.name.toLowerCase().includes(word)))
  if (!words.length) return found
  const isFirst = (food) => food.name.toLowerCase().startsWith(words[0])
  return [...found.filter(isFirst), ...found.filter((food) => !isFirst(food))]
}

/* --------------------------------------------------------------- nutrition */

/** /settings/nutrition: what 100 g of every food contains. */
export async function foodFactsPage(root) {
  const { foods } = await api('/api/nutrition')
  const view = kept.nutrition
  const list = h('div.stack')
  const change = (food, kind) => guard(async () => (await editFoodFacts({ ...food, kind })) && reload())

  const from = (item) =>
    ({
      person: item.from ? `Chosen here. ${originText(item.from)}` : 'Your values',
      ai: 'From AI',
      table: item.as ? `Counted as ${item.as}` : originText(item.from),
      '': 'Nothing known',
    })[item.source]
  const number = (value, unit) => h('td.number', value === undefined ? '–' : `${Math.round(value * 10) / 10}${unit}`)
  const row = (food, item, name, kind) =>
    h(
      'tr',
      { class: kind ? 'kind' : '' },
      h('td', kind ? name : h('b', name), h('div.help', from(item))),
      number(item.values?.calories, ''),
      number(item.values?.fat, ' g'),
      number(item.values?.carbs, ' g'),
      number(item.values?.protein, ' g'),
      h(
        'td.number',
        h(
          'button.link',
          {
            type: 'button',
            'aria-label': `Change ${food.name}${kind ? `, ${kind}` : ''}`,
            onclick: change(food, kind),
          },
          'Change',
        ),
      ),
    )
  const isChanged = (item) => item.source === 'person' || item.source === 'ai'
  const shown = {
    all: () => true,
    used: (food) => food.uses > 0,
    changed: (food) => isChanged(food) || food.kinds.some(isChanged),
    unknown: (food) => !food.source,
  }

  /** Shows the foods that fit what was typed and chosen above the table. */
  function draw() {
    const found = search(foods.filter(shown[view.show]), view.search)
    const rows = found
      .slice(0, MOST_FOODS)
      .flatMap((food) => [
        row(food, food, food.name),
        ...food.kinds.map((kind) => row(food, kind, `${food.name}: ${kind.words}`, kind.words)),
      ])
    fill(
      list,
      rows.length
        ? h('div.food-facts', table(['Food', 'Calories', 'Fat', 'Carbs', 'Protein', ''], rows))
        : h('p.soft', view.search ? 'No food with that name.' : 'Nothing here.'),
      cutOff(found.length),
    )
  }
  draw()

  layout(
    root,
    '/settings/nutrition',
    h(
      'section.stack',
      h(
        'p.soft.measure',
        'What 100 g of every food contains. A recipe without numbers of its own is added up from these, by what is in it and how much. They are from the official tables of seven countries, and all of them can be changed. ',
        h('a', { href: '/settings/databases' }, 'Sources and updates'),
      ),
      tools(
        view,
        [
          ['all', `All (${foods.length})`],
          ['used', 'In recipes'],
          ['changed', 'Changed'],
          ['unknown', 'Nothing known'],
        ],
        'Find a food',
        draw,
        h('a.btn', { href: '/settings/names' }, 'Add a food'),
      ),
      list,
    ),
  )
}

/* ------------------------------------------------------------- substitutes */

/** Suggestions for the part that is being typed in "7/8 cup oil + 1/2 tsp sa". */
const partSource = (line) => lineSource(line.slice(line.lastIndexOf('+') + 1))

/** Adds a substitute, or changes one. Resolves to what to say when something was done. */
async function editSubstitute(sub = {}, foodName = '') {
  const food = h('input', { value: foodName })
  const amount = h('input', { value: sub.amount || '', placeholder: '1 cup' })
  const instead = h('input', { value: sub.instead || '', placeholder: '7/8 cup vegetable oil + 1/2 tsp salt' })
  const note = h('input', { value: sub.note || '' })
  const words = h('input', { value: sub.words || '' })
  return dialog(
    sub.id ? `Instead of ${foodName}` : 'Add a substitute',
    () => [
      h(
        'div.fields',
        field('Amount', amount),
        h('label.field', h('span.label', 'Instead of'), completing(food, lineSource)),
      ),
      h(
        'label.field',
        h('span.label', 'Use'),
        completing(instead, partSource),
        h('span.help', 'More than one thing goes together with a +.'),
      ),
      field('Good to know', note, 'An amount between { } is adjusted to the recipe: Leave out {3 tbsp} of the liquid.'),
      field('Only for lines with one of these words', words, 'Such as: melted, browned. Empty means always.'),
    ],
    (close) => {
      const save = guard(async () => {
        await api('/api/substitutes', 'POST', {
          id: sub.id,
          food: food.value,
          amount: amount.value,
          instead: instead.value,
          note: note.value,
          words: words.value,
        })
        close('Saved')
      })
      const remove = guard(async () => {
        const text = `“${sub.instead}” won’t be offered instead of ${foodName} any more.`
        if (!(await confirmAction('Remove this substitute?', text, 'Remove'))) return
        await api(`/api/substitutes/${sub.id}`, 'DELETE')
        close('Removed')
      })
      return [
        sub.id && h('button.btn.danger', { type: 'button', onclick: remove }, 'Remove'),
        h('button.btn.main', { type: 'button', onclick: save }, 'Save'),
      ]
    },
  )
}

/** /settings/substitutes: what a recipe page offers instead of an ingredient. */
export async function substitutesPage(root) {
  const { foods, sources } = await api('/api/substitutes')
  const view = kept.substitutes
  const list = h('div.stack')
  const count = foods.reduce((sum, food) => sum + food.subs.length, 0)

  const done = (message) => message && (toast(message), reload())
  const change = (sub, food) => guard(async () => done(await editSubstitute(sub, food.name)))
  const add = guard(async (food) => done(await editSubstitute({ amount: food?.subs[0]?.amount }, food?.name)))
  const putBack = (sub) =>
    guard(async () => (await api(`/api/substitutes/${sub.id}/reset`, 'POST'), done('Back to the built-in one')))

  /** Who says so: the charts that have this substitute, and the recipes that offer the two as alternatives. */
  function backing({ backed }) {
    if (!backed) return null
    const { charts, recipes, alike, mix } = backed
    const said = [
      charts.length > 0 && charts.map((key) => sources[key]?.publisher.split(',')[0] || key).join(', '),
      recipes > 0 &&
        (alike
          ? `${recipes.toLocaleString()} published recipes, for foods of the same kinds`
          : `${plural(recipes, 'published recipe')}`),
    ].filter(Boolean)
    const none = mix ? 'Mixed from what it is made of' : 'Usual practice, without a published source'
    return h('div.help.source', said.length ? `Source: ${said.join('; ')}` : none)
  }

  const row = (food) => (sub) =>
    h(
      'tr',
      { class: sub.state === 'removed' ? 'soft' : '' },
      h('td', `${sub.amount}`, sub.words && h('div.help', sub.words)),
      h(
        'td',
        sub.state === 'removed' ? h('s', sub.instead) : sub.instead,
        ' ',
        sub.state && h('span.chip', { own: 'Yours', changed: 'Changed', removed: 'Removed' }[sub.state]),
        sub.note && h('div.help', sub.note),
        backing(sub),
      ),
      h(
        'td.number',
        (sub.state === 'changed' || sub.state === 'removed') &&
          h('button.link', { type: 'button', onclick: putBack(sub) }, 'Restore the built-in one'),
        sub.state !== 'removed' && [
          ' ',
          h(
            'button.link',
            {
              type: 'button',
              'aria-label': `Change ${sub.instead} for ${food.name}`,
              onclick: change(sub, food),
            },
            'Change',
          ),
        ],
      ),
    )

  /** Shows the foods with their substitutes, as chosen above the list. */
  function draw() {
    const wanted = view.show === 'changed' ? (sub) => sub.state : () => true
    const found = search(
      foods.map((food) => ({ ...food, subs: food.subs.filter(wanted) })).filter((food) => food.subs.length),
      view.search,
    )
    fill(
      list,
      found.slice(0, MOST_FOODS).map((food) =>
        h(
          'section.substitutes',
          h(
            'div.row.between',
            h('h3', capital(food.name)),
            h(
              'button.btn.square.ghost',
              {
                type: 'button',
                'aria-label': `Add one for ${food.name}`,
                title: 'Add one',
                onclick: () => add(food),
              },
              icon('plus'),
            ),
          ),
          table(['Instead of', 'Use', ''], food.subs.map(row(food))),
        ),
      ),
      !found.length && h('p.soft', view.search ? 'Nothing for a food with that name.' : 'Nothing was changed yet.'),
      cutOff(found.length),
    )
  }
  draw()

  layout(
    root,
    '/settings/substitutes',
    h(
      'section.stack',
      h(
        'p.soft.measure',
        `${plural(count, 'substitute')} for ${foods.length} foods, each with where it is from: charts of universities and test kitchens, and how often published recipes offer the two as alternatives. A recipe shows them behind the button at the end of an ingredient, in the amount it needs. They are never used for tags or shopping lists. `,
        h('a', { href: '/settings/databases' }, 'All sources'),
      ),
      tools(
        view,
        [
          ['all', 'All'],
          ['changed', 'Changed here'],
        ],
        'Find a food',
        draw,
        h('button.btn', { type: 'button', onclick: () => add() }, 'Add a substitute'),
      ),
      list,
    ),
  )
}
