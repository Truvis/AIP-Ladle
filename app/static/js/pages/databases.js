/** /settings/databases: what Ladle knows about foods, where that is from, and loading newer versions. See app/databases.py. */
import { api } from '../api.js'
import { fill, h } from '../dom.js'
import { plural, showDay } from '../format.js'
import { reload } from '../router.js'
import { confirmAction, guard, toast } from '../widgets.js'
import { sendFile } from './import.js'
import { layout, section, table } from './settings.js'

const USED_FOR = { nutrition: 'Nutrition', substitutes: 'Substitutes', foods: 'Names of foods' }
/** A link to another site, which isn't told where somebody came from. */
const outside = (href, text) => h('a', { href, target: '_blank', rel: 'noopener noreferrer' }, text)
/** A part of a whole, as "42%". */
const percent = (part, whole) => `${Math.round((100 * part) / whole)}%`

/** The databases as [name, what is in it, page to look into it]. */
function contents({ foods, nutrition, substitutes, reference }) {
  const count = (number) => number.toLocaleString()
  return [
    [
      'Foods and their names',
      `${count(foods.foods)} foods with ${count(foods.names)} ways of writing them, each with one standard tag. Version ${foods.version}.`,
      '/settings/names',
    ],
    [
      'Nutrition',
      `${count(nutrition.foods)} foods and kinds of them. ${percent(nutrition.own, nutrition.foods)} have an official entry of their own. The rest are taken from the closest food, or worked out from what is in it.${nutrition.changed ? ` ${plural(nutrition.changed, 'food')} changed here.` : ''}`,
      '/settings/nutrition',
    ],
    [
      'Substitutes',
      `${count(substitutes.count)} for ${count(substitutes.foods)} foods. ${count(substitutes.charts)} are in the charts below, and published recipes offer ${count(substitutes.recipes)} of them as alternatives.${substitutes.yours ? ` ${substitutes.yours} are yours.` : ''}`,
      '/settings/substitutes',
    ],
    [
      'Official tables',
      `${count(reference)} foods in the tables of seven countries, to choose from when you change a food.`,
    ],
  ]
}

/** The official tables with what to know about each, and which one comes first. */
function chooseTable({ tables, nutrition }) {
  let chosen = tables.find((table) => table.chosen).key
  const count = (number) => number.toLocaleString()
  const about = (table) =>
    h(
      'span.grow',
      h('b', table.name),
      h('span.help', table.note),
      h(
        'span.help',
        table.key === 'all'
          ? `${count(table.entries)} foods in nine tables. Ladle has values for ${count(table.covers)}.`
          : `${count(table.entries)} foods, and ${count(table.covers)} of the ${count(tables[0].covers)} that Ladle knows. ${table.edition}.`,
      ),
    )
  const use = guard(async (event) => {
    const button = event.currentTarget
    button.disabled = true
    try {
      await api('/api/databases/table', 'PUT', { table: chosen })
      toast('The recipes are being worked out again.')
      reload()
    } finally {
      button.disabled = false
    }
  })
  const button = h('button.btn.main', { type: 'button', disabled: true, onclick: use }, 'Use this table')
  const now = chosen
  const choice = (table) =>
    h(
      'label.choice',
      h('input', {
        type: 'radio',
        name: 'table',
        value: table.key,
        checked: table.chosen,
        onchange: () => {
          chosen = table.key
          button.disabled = chosen === now
        },
      }),
      about(table),
    )
  return h(
    'div.stack',
    h(
      'div',
      { role: 'radiogroup', 'aria-label': 'Table that comes first' },
      tables.filter((t) => t.can_choose).map(choice),
    ),
    h(
      'p.help',
      `A food that the table hasn’t got keeps the value of “${tables[0].name}”, so nothing goes missing.${nutrition.changed ? ' Values that you changed yourself stay too.' : ''} Nutrition that a recipe site gives is never replaced.`,
    ),
    h('div', button),
    h(
      'details',
      h('summary', 'Tables that only fill gaps'),
      h(
        'div',
        tables.filter((t) => !t.can_choose).map((table) => h('div.line', about(table))),
      ),
    ),
  )
}

/** What an update would do, with the foods that change most. */
function preview({ title, kind, changes }) {
  const { foods, nutrition, substitutes, reference } = changes
  const lines = [
    foods && `${plural(foods.new, 'new food')}${foods.names.length ? `: ${foods.names.slice(0, 12).join(', ')}` : ''}`,
    `${plural(reference.changed, 'official entry', 'official entries')} changed, ${reference.new.toLocaleString()} new`,
    reference.skipped > 0 && `${reference.skipped.toLocaleString()} left out, because their numbers are incomplete`,
    substitutes && `${plural(substitutes.new, 'new substitute')}, ${substitutes.gone} no longer there`,
    `${plural(nutrition.count, 'food')} of yours with other numbers`,
  ].filter(Boolean)
  const amount = (value) => String(Math.round(value * 10) / 10)
  const cell = (row, name) => {
    const [before, after] = [amount(row.before[name]), amount(row.after[name])]
    return h('td.number', before === after ? after : [h('s.soft', before), ' ', h('b', after)])
  }
  return h(
    'div.stack',
    h('h3', title),
    h(
      'ul',
      lines.map((line) => h('li', line)),
    ),
    nutrition.much > 0 &&
      h('p', `${plural(nutrition.much, 'food')} would change by more than 40%. Look at the first ones below.`),
    nutrition.count > 0 &&
      h(
        'details',
        { open: kind === 'official' },
        h('summary', nutrition.count > nutrition.list.length ? 'The largest changes' : 'What changes'),
        h(
          'div.food-facts',
          table(
            ['Per 100 g', 'Calories', 'Fat', 'Carbs', 'Protein'],
            nutrition.list.map((row) =>
              h(
                'tr',
                h('td', row.food),
                ['calories', 'fat', 'carbs', 'protein'].map((name) => cell(row, name)),
              ),
            ),
          ),
        ),
      ),
  )
}

/** /settings/databases */
export default async function databasesPage(root) {
  const found = await api('/api/databases')
  const box = h('div.stack')
  const progress = h('p.help', { role: 'status' })

  const started = (message) => (toast(message), reload())
  const use = guard(async () => {
    await api('/api/databases/update', 'PUT')
    started('The new databases are in use. The recipes are being worked out again.')
  })
  const cancel = guard(async () => {
    await api('/api/databases/update', 'DELETE')
    draw(null)
  })
  const back = guard(async () => {
    const text = 'Every recipe is worked out again with the numbers from before. Foods that the update added stay.'
    if (!(await confirmAction('Go back to the databases from before?', text, 'Go back'))) return
    await api('/api/databases/back', 'POST')
    started('Back to the databases from before.')
  })

  const send = guard(async (event) => {
    const [file] = event.target.files
    if (!file) return
    event.target.value = ''
    event.target.disabled = true
    try {
      const sent = (bytes) =>
        fill(progress, bytes < file.size ? `Sending, ${percent(bytes, file.size)}` : 'Reading the file…')
      draw(await sendFile(file, {}, sent, '/api/databases/update'))
    } finally {
      event.target.disabled = false
      fill(progress)
    }
  })
  const accept = '.zip,.json,.csv,.txt,.xlsx'
  const chooser = h('input.sr-only', { type: 'file', accept, 'aria-label': 'Choose a file', onchange: send })

  /** Shows the update that waits for a yes, or the way to get one. */
  function draw(waiting) {
    fill(
      box,
      waiting
        ? [
            preview(waiting),
            h(
              'div.row',
              h('button.btn.main', { type: 'button', onclick: use }, 'Use this'),
              h('button.btn', { type: 'button', onclick: cancel }, 'Cancel'),
            ),
          ]
        : [
            h('div', h('label.btn.main.take-file', chooser, 'Choose a file')),
            progress,
            h('p.help', 'You see what would change first. Nothing is downloaded by Ladle itself.'),
          ],
    )
  }
  draw(found.waiting)

  const line = ([name, text, href]) =>
    h('div.line', h('span.grow', h('b', name), h('span.help', text)), href && h('a', { href }, 'Look'))
  const source = (one) =>
    h(
      'div.line',
      h(
        'span.grow',
        h('b', one.title),
        h('span.help', `${one.publisher}. ${one.edition}. ${one.terms}.`),
        outside(one.url, new URL(one.url).hostname.replace(/^www\./, '')),
      ),
      h('span.soft', one.used.map((use) => USED_FOR[use]).join(', ')),
    )

  layout(
    root,
    '/settings/databases',
    section(
      'What is in it',
      'Everything is on this server, so all of it works without internet.',
      h('div', contents(found).map(line)),
    ),
    section('Nutrition table', 'Which official table comes first for nutrition facts.', chooseTable(found)),
    section(
      'Update',
      'Load a newer official table, or the databases of another Ladle.',
      h(
        'div.stack',
        found.loaded &&
          h(
            'div.row.between',
            h('p', `In use since ${showDay(found.loaded.made)}: ${found.loaded.title}`),
            h('button.btn', { type: 'button', onclick: back }, 'Go back'),
          ),
        found.newer_app &&
          h(
            'p.help',
            'The update you loaded earlier is older than what this version of Ladle brought, so it isn’t used.',
          ),
        h(
          'ul',
          found.releases.map(({ name, url, which }) => h('li', outside(url, name), `: ${which}`)),
          h('li', 'ladle-databases.zip from another Ladle, or the download of a newer Ladle'),
        ),
        box,
        h(
          'div.row',
          h(
            'a.btn',
            { href: '/api/databases/file', download: 'ladle-databases.zip' },
            'Save these databases as a file',
          ),
        ),
      ),
    ),
    section('Sources', 'What the databases were made from.', h('div', found.sources.map(source))),
  )
}
