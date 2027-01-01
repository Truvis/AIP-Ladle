/** /settings/tools/why/:gap: why recipes miss something, by cause, each with what fixes it. See app/gaps.py. */
import { api, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { plural, showMinutes } from '../format.js'
import { openRemote } from '../remote.js'
import { go, reload } from '../router.js'
import { guard, iconButton, toast } from '../widgets.js'
import { layout } from './settings.js'

const TITLES = {
  no_notes: 'Pages that haven’t been read for notes',
  unclear: 'Steps that leave the cook guessing',
  no_nutrition: 'No nutrition',
  no_servings: 'No servings',
  no_time: 'No time',
  no_picture: 'No picture',
  no_steps: 'No steps',
  odd_servings: 'Servings that are probably wrong',
  estimated: 'Nutrition that is an estimate',
}
// What the number is, for the gaps that somebody can fill in with one
const NUMBERS = { no_servings: 'Serves', odd_servings: 'Serves', no_time: 'Minutes' }
const SHOWN = 30 // recipes of each cause at first

/** Draws the page: a section for each cause, with its recipes and with what fixes it. */
export default async function gapsPage(root, params, gap) {
  const answer = await api(`/api/tools/gaps/${gap}`)
  const title = TITLES[gap] || 'What is missing'
  document.title = title
  const inputs = new Map() // recipe -> its box for a number
  const hasRoom = Boolean(NUMBERS[gap])

  const startJob = (kind, options) =>
    guard(async () => {
      await api('/api/tools/jobs', 'POST', { kind, gap, ...options })
      toast('Started')
      go('/settings/tools')
    })

  /** Saves what was filled in, for one recipe or for all that have a number. */
  const save = (ids) =>
    guard(async () => {
      const values = ids
        .map((id) => ({ id, value: inputs.get(id)?.value.trim().replace(',', '.') }))
        .filter((one) => one.value)
      if (!values.length) throw new Error('Fill in a number first.')
      const { changed } = await api(`/api/tools/gaps/${gap}`, 'POST', { values })
      toast(`${plural(changed, 'recipe')} filled in`)
      reload()
    })

  const numberBox = (recipe) => {
    const input = h('input.number', {
      inputmode: 'decimal',
      'aria-label': `${NUMBERS[gap]}: ${recipe.title}`,
      placeholder: NUMBERS[gap],
    })
    inputs.set(recipe.id, input)
    return h(
      'form.row.tight',
      { onsubmit: (event) => (event.preventDefault(), save([recipe.id])(event)) },
      input,
      iconButton('check', `Save for ${recipe.title}`, save([recipe.id])),
    )
  }

  const guessOf = (recipe) =>
    recipe.suggest &&
    h(
      'button.link',
      { type: 'button', onclick: () => (inputs.get(recipe.id).value = String(recipe.suggest)) },
      `About ${gap === 'no_time' ? showMinutes(recipe.suggest) : recipe.suggest}?`,
    )

  const openHere = (recipe) =>
    h(
      'button.link',
      {
        type: 'button',
        onclick: guard(async () => {
          const page = await openRemote(recipe.source_url)
          if (!page) return
          const { changed } = await api(`/api/recipes/${recipe.id}/fill`, 'POST', { html: page.html })
          toast(changed ? 'Filled in' : 'The page has nothing more')
          reload()
        }),
      },
      'Open here',
    )

  const row = (fix) => (recipe) =>
    h(
      'div.line.gap-line',
      h(
        'span.grow.wrap',
        h('a', { href: `/recipe/${recipe.id}` }, recipe.title),
        h(
          'span.help',
          [recipe.source_name, recipe.detail, recipe.from && `${recipe.from[0].toUpperCase()}${recipe.from.slice(1)}`]
            .filter(Boolean)
            .join('. '),
        ),
      ),
      recipe.suggest && hasRoom && guessOf(recipe),
      hasRoom && numberBox(recipe),
      fix === 'open' && state.site.browser && openHere(recipe),
      !hasRoom && fix !== 'none' && h('a', { href: `/recipe/${recipe.id}/edit` }, 'Edit'),
      recipe.source_url &&
        h('a', { href: recipe.source_url, target: '_blank', rel: 'noopener noreferrer' }, 'Its page'),
    )

  /** The button that deals with all recipes of a cause at once, if there is one. */
  const remedy = ({ fix, count }, recipes) => {
    const button = (label, onclick, name) =>
      h('div', h('button.btn.main', { type: 'button', onclick }, name && icon(name), label))
    const link = (label, href) => h('div', h('a.btn', { href }, label))
    if (fix === 'read' && !state.site.offline)
      return button(`Read ${plural(count, 'page')} again`, startJob('refetch', { again: gap === 'unclear' }))
    if (fix === 'ai' && state.site.ai) return button('Let AI write them out', startJob('ai'), 'spark')
    if (fix === 'ai') return h('p.help', 'AI is off. It can be turned on under Site and AI.')
    if (fix === 'servings') return link('Fill in the servings', '/settings/tools/why/no_servings')
    if (fix === 'foods') return link('Fill in what these foods contain', '/settings/nutrition')
    if (fix === 'names') return link('Say what the words are', '/settings/names?show=check')
    const guessed = recipes.filter((recipe) => recipe.suggest)
    if (fix !== 'fill' || !hasRoom) {
      const canAsk = state.site.ai && ['no_servings', 'no_time', 'no_nutrition'].includes(gap) && fix === 'fill'
      return canAsk && button('Let AI fill them in', startJob('ai'), 'spark')
    }
    return h(
      'div.stack.tight',
      h(
        'div.row',
        guessed.length > 0 &&
          h(
            'button.btn',
            {
              type: 'button',
              onclick: () => {
                for (const recipe of guessed) inputs.get(recipe.id).value ||= String(recipe.suggest)
                toast('Look them over, then save')
              },
            },
            `Put in all ${guessed.length} suggestions`,
          ),
        h(
          'button.btn.main',
          { type: 'button', onclick: save(recipes.map((recipe) => recipe.id)) },
          'Save what is filled in',
        ),
      ),
      guessed.length > 0 &&
        h(
          'p.help',
          gap === 'no_time'
            ? 'The suggestions add up the times in the steps, with some for preparing. They are a guess, so look them over.'
            : 'The suggestions go by how much food it is, compared with what a serving usually has. They are a guess, so look them over.',
        ),
    )
  }

  const causeSection = (cause) => {
    const recipes = answer.recipes.filter((recipe) => recipe.cause === cause.code)
    const list = h('div')
    const rows = recipes.map(row(cause.fix))
    const more = () => fill(list, rows)
    fill(
      list,
      rows.slice(0, SHOWN),
      rows.length > SHOWN &&
        h('button.btn', { type: 'button', onclick: more }, `Show all ${rows.length.toLocaleString()}`),
    )
    return h(
      'section.stack.cause',
      h(
        'h2',
        `${cause.count.toLocaleString()} ${cause.count === 1 ? 'recipe' : 'recipes'}: ${cause.title[0].toLowerCase()}${cause.title.slice(1)}`,
      ),
      h('p', cause.text),
      cause.code === 'no_values' &&
        answer.foods.length > 0 &&
        h('p.help', `Needed most: ${answer.foods.map((food) => `${food.name} (${food.recipes})`).join(', ')}.`),
      remedy(cause, recipes),
      cause.fix === 'none' || cause.fix === 'read' ? h('details', h('summary', 'Which ones'), list) : list,
      cause.count > recipes.length &&
        h('p.help', `The first ${answer.recipes.length} are listed. The rest follow once these are done.`),
    )
  }

  layout(
    root,
    '/settings/tools',
    h(
      'div.stack',
      h('p', h('a.back', { href: '/settings/tools' }, icon('left'), 'Tools')),
      h(
        'div.row.between',
        h('h2.gap-title', title),
        h('a.btn', { href: `/?gap=${gap}` }, icon('recipes'), 'See them as a list'),
      ),
      !answer.total && h('p', 'None left. Nothing needs to be done here.'),
    ),
    answer.causes.map(causeSection),
  )
}
