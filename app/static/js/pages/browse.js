/**
 * The recipe list: search, filters, what's coming up, and picking several recipes at once.
 *
 * All filters live in the address ("/?with=cilantro&max_min=30"), so a search can be bookmarked, shared and
 * reached again with the Back button.
 */
import {
  addToCollection,
  askWhatIsThere,
  changeVisibility,
  deleteRecipes,
  favoriteButton,
  planRecipes,
  selectedRecipes,
  shopFor,
  tagRecipes,
} from '../actions.js'
import { api, state } from '../api.js'
import { append, fill, h, icon } from '../dom.js'
import { addDays, plural, relativeDay, showMinutes, today } from '../format.js'
import {
  checkbox,
  chip,
  dialog,
  guard,
  iconButton,
  menu,
  menuItem,
  picture,
  popover,
  rating,
  select,
  suggestBox,
} from '../widgets.js'

/** Kinds of tag that get their own filter, in the order shown. The rest are under "More". */
const MAIN_KINDS = [
  ['course', 'Course'],
  ['cuisine', 'Cuisine'],
  ['diet', 'Diet'],
]
const MORE_KINDS = [
  ['method', 'How it’s cooked'],
  ['occasion', 'Occasion'],
  ['other', 'Other'],
]
const TIMES = [
  ['', 'Any length'],
  ['15', '15 minutes or less'],
  ['30', '30 minutes or less'],
  ['45', '45 minutes or less'],
  ['60', '1 hour or less'],
  ['120', '2 hours or less'],
]
const SORTS = [
  ['', 'Newest'],
  ['title', 'A to Z'],
  ['rating', 'Best rated'],
  ['quickest', 'Quickest'],
  ['random', 'Surprise me'],
]
const MEMBER_SORTS = [
  ['most_made', 'Made most often'],
  ['longest_ago', 'Not made in a while'],
]

/** Filters that hold several values, and those that hold one. These are also the names used in the address. */
const LISTS = ['with', 'without', 'tag', 'have']
const SINGLES = ['q', 'max_min', 'sort', 'favorites', 'mine', 'never_made', 'pantry']

/* ------------------------------------------------------------------- cards */

/**
 * One recipe in a grid.
 * @param {object} recipe As returned by /api/recipes.
 * @param {() => void} onselect Called after it is selected or unselected.
 */
export function recipeCard(recipe, onselect) {
  const isSelected = () => state.selected.has(recipe.id)
  const card = h('article.card', { class: isSelected() ? 'selected' : '' })
  const photo = picture(recipe)
  if (recipe.visibility !== 'public') {
    const [iconName, label] = recipe.visibility === 'private' ? ['lock', 'Only you'] : ['people', 'Members']
    photo.append(h('span.badge', icon(iconName), label))
  }

  const select = (on) => {
    if (on) state.selected.set(recipe.id, recipe)
    else state.selected.delete(recipe.id)
    card.classList.toggle('selected', on)
    onselect()
  }
  const tick = h('input', {
    type: 'checkbox',
    checked: isSelected(),
    'aria-label': `Select ${recipe.title}`,
    onchange: (event) => select(event.target.checked),
  })
  // While choosing recipes, a press anywhere on the card selects it instead of opening it.
  const onclick = (event) => {
    if (!document.body.classList.contains('selecting') || event.target.closest('label, button')) return
    event.preventDefault()
    event.stopPropagation()
    tick.checked = !tick.checked
    select(tick.checked)
  }
  card.addEventListener('click', onclick)

  return append(card, [
    photo,
    state.user && [
      h('label.tick', { title: 'Select' }, tick),
      favoriteButton(recipe, `heart${recipe.favorite ? ' is-on' : ''}`),
    ],
    h('h3', h('a', { href: `/recipe/${recipe.id}` }, recipe.title)),
    h(
      'p.facts',
      recipe.total_min && h('span', showMinutes(recipe.total_min)),
      recipe.rating && rating(recipe.rating),
      recipe.last_made && h('span', `Made ${relativeDay(recipe.last_made)}`),
    ),
    recipe.missing && missingLine(recipe.missing),
  ])
}

/** For "what can I make?": what else would have to be bought. */
function missingLine(missing) {
  if (!missing.length) return h('p.have-all', icon('check'), 'You have everything')
  const others = missing.length > 3 ? ` and ${missing.length - 3} more` : ''
  return h('p.facts', `Needs ${missing.slice(0, 3).join(', ')}${others}`)
}

/**
 * The bar at the bottom while recipes are selected.
 * @param {() => void} redraw Called after an action, when the selection has been used up.
 */
export function drawSelectionBar(redraw) {
  const place = document.getElementById('selection')
  const count = state.selected.size
  if (!count || !state.user) return fill(place)

  const ids = () => [...state.selected.keys()]
  const clear = () => {
    state.selected.clear()
    document.body.classList.remove('selecting')
    redraw()
  }
  /** Runs an action, and clears the selection only if it was carried out. */
  const use = (action) => guard(async () => (await action()) && clear())

  return fill(
    place,
    h(
      'div.selection',
      { role: 'region', 'aria-label': 'Selected recipes' },
      h('b', String(count), h('span.roomy', ' selected')),
      h(
        'button.btn',
        { type: 'button', onclick: use(() => shopFor(selectedRecipes())) },
        icon('basket'),
        'Shopping list',
      ),
      h('button.btn', { type: 'button', onclick: use(() => planRecipes(selectedRecipes())) }, icon('calendar'), 'Plan'),
      menu(() => [
        menuItem(
          'book',
          'Add to a collection',
          use(() => addToCollection(ids())),
        ),
        menuItem(
          'plus',
          'Add a tag',
          use(() => tagRecipes(ids())),
        ),
        menuItem(
          'lock',
          'Change who can see them',
          use(() => changeVisibility(ids())),
        ),
        menuItem(
          'trash',
          'Delete',
          use(() => deleteRecipes(ids())),
          true,
        ),
      ]),
      iconButton('x', 'Clear selection', clear),
    ),
  )
}

/**
 * "Select" on phones and tablets, where cards have no hover to bring the tick boxes out.
 * @param {() => void} redraw Called when choosing stops, because that also clears the selection.
 */
export function selectButton(redraw) {
  const button = h('button.btn.quiet.slim', { type: 'button' }, 'Select')
  button.addEventListener('click', () => {
    const on = document.body.classList.toggle('selecting')
    fill(button, on ? 'Done' : 'Select')
    if (on || !state.selected.size) return
    state.selected.clear()
    redraw()
  })
  return button
}

/* -------------------------------------------------------------------- page */

/**
 * / : the recipe list.
 *
 * `filters` holds everything that narrows the list. Any change goes the same way: set it, then call load(), which asks
 * the server, puts the filters in the address, and draws. Nothing else changes what is on screen.
 */
export default async function browsePage(root, params) {
  const member = state.user
  const filters = {}
  for (const name of LISTS) filters[name] = params.getAll(name)
  for (const name of SINGLES) filters[name] = params.get(name) || ''
  const { tags } = await api('/api/tags')

  let before = { ...params.place } // what was on screen when the person left, if they came back with the Back button
  let shown = [] // recipes on screen
  let total = 0
  let request = 0
  let seed = 1
  let marks = [] // functions that color the filter buttons in use

  const results = h('div')
  const count = h('p.soft', { role: 'status' })
  const chips = h('div.chips')
  const bar = h('div.filter-bar')
  const comingUp = h('div')
  const isFiltered = () => Object.entries(filters).some(([name, value]) => name !== 'sort' && value.length > 0)

  /* loading */

  /** Fetches recipes for the current filters. With `more` it adds the next ones to the end. */
  const load = guard(async ({ more = false } = {}) => {
    const mine = ++request
    const query = new URLSearchParams()
    for (const [name, value] of Object.entries(filters)) {
      for (const item of [value].flat()) if (item) query.append(name, item)
    }
    // Typing may still be settling when another page is opened. Don't write our address over that page's.
    if (!params.isOpen()) return
    history.replaceState(history.state, '', query.size ? `/?${query}` : '/')

    query.set('offset', more ? shown.length : 0)
    // Coming back from a recipe: show as many as before, so the page is long enough to return to the same place.
    const { count, seed: lastSeed } = before
    if (!more && count) query.set('limit', Math.min(200, count))
    before = {} // only for the first load
    // "Surprise me" shuffles by a seed, so "Show more" continues the same shuffle instead of repeating recipes.
    if (!more) seed = lastSeed || 1 + Math.floor(Math.random() * 100_000)
    if (filters.sort === 'random') query.set('seed', seed)
    const answer = await api(`/api/recipes?${query}`)
    if (mine !== request || !params.isOpen()) return
    shown = more ? [...shown, ...answer.recipes] : answer.recipes
    total = answer.total
    Object.assign(params.place, { count: shown.length, seed })
    // The server answers with standard names, so "coriander leaves" turns into "cilantro" on the chip.
    filters.with = answer.resolved.with
    filters.without = answer.resolved.without
    draw()
  })

  function clearFilters() {
    for (const name of LISTS) filters[name] = []
    for (const name of SINGLES) if (name !== 'sort') filters[name] = ''
    search.value = ''
    load()
  }

  /* drawing */

  function draw() {
    count.textContent = total ? plural(total, 'recipe') : ''
    drawChips()
    drawBar()
    comingUp.hidden = isFiltered()
    const redraw = () => load()
    drawSelectionBar(redraw)
    if (!shown.length) return fill(results, emptyMessage())
    const cards = shown.map((recipe) => recipeCard(recipe, () => drawSelectionBar(redraw)))
    const moreButton = h('button.btn', { type: 'button', onclick: () => load({ more: true }) }, 'Show more')
    return fill(results, h('div.grid', cards), total > shown.length && h('p.center', moreButton))
  }

  function emptyMessage() {
    if (isFiltered()) {
      return h(
        'div.empty',
        h('h2', 'No recipes match'),
        h('p', 'Take off a filter, or search for something else.'),
        h('button.btn', { type: 'button', onclick: clearFilters }, 'Clear search and filters'),
      )
    }
    if (!member)
      return h('div.empty', h('h2', 'Nothing here yet'), h('p', 'Recipes will show up here as people add them.'))
    return h(
      'div.empty',
      icon('ladle'),
      h('h2', 'Add your first recipe'),
      h('p', 'Paste a link and the ingredients, method and picture are copied here for you.'),
      h(
        'div.row',
        h('a.btn.main', { href: '/import' }, icon('link'), 'Add from a link'),
        h('a.btn', { href: '/new' }, 'Type one in'),
      ),
    )
  }

  function drawChips() {
    const dropFrom = (name, value) => () => ((filters[name] = filters[name].filter((other) => other !== value)), load())
    const clear = (name) => () => ((filters[name] = ''), load())
    const single = {
      max_min: showMinutes(Number(filters.max_min)) + ' or less',
      favorites: 'Favorites',
      mine: 'Added by me',
      never_made: 'Not made yet',
    }
    fill(
      chips,
      filters.with.map((name) => chip(`With ${name}`, { onremove: dropFrom('with', name) })),
      filters.without.map((name) => chip(`No ${name}`, { onremove: dropFrom('without', name), kind: 'no' })),
      filters.tag.map((name) => chip(name, { onremove: dropFrom('tag', name) })),
      Object.keys(single).map((name) => filters[name] && chip(single[name], { onremove: clear(name) })),
      (filters.have.length > 0 || filters.pantry) &&
        chip('What I can make', { onremove: () => ((filters.have = []), (filters.pantry = ''), load()) }),
      isFiltered() && h('button.link', { type: 'button', onclick: clearFilters }, 'Clear all'),
    )
  }

  /* filters */

  const ingredientFilter = (name, label) =>
    suggestBox({
      placeholder: label,
      kind: 'ingredient',
      onpick: (value) => {
        if (!filters[name].includes(value)) filters[name].push(value)
        load()
      },
    })
  const ingredientFilters = () =>
    h(
      'div.stack',
      h('h3', 'Ingredients'),
      ingredientFilter('with', 'Must have'),
      ingredientFilter('without', 'Must not have'),
    )

  const timeFilter = () =>
    h(
      'div.menu',
      TIMES.map(([value, label]) =>
        h(
          'button',
          {
            type: 'button',
            'aria-pressed': String(filters.max_min === value),
            onclick: () => ((filters.max_min = value), load()),
          },
          label,
        ),
      ),
    )

  const tagsOf = (kind) => tags.filter((tag) => tag.kind === kind)
  const tagFilter = (kind, title) => {
    const press = (tag) => (event) => {
      const on = !filters.tag.includes(tag.name)
      filters.tag = on ? [...filters.tag, tag.name] : filters.tag.filter((name) => name !== tag.name)
      event.currentTarget.setAttribute('aria-pressed', String(on))
      load()
    }
    const pill = (tag) =>
      h(
        'button.chip',
        { type: 'button', 'aria-pressed': String(filters.tag.includes(tag.name)), onclick: press(tag) },
        tag.name,
      )
    return tagsOf(kind).length > 0 && h('div.stack.tight', h('h3', title), h('div.chips', tagsOf(kind).map(pill)))
  }

  const memberFilter = () => {
    const option = (name, label) =>
      checkbox(label, Boolean(filters[name]), (on) => ((filters[name] = on ? '1' : ''), load()))
    return (
      member &&
      h(
        'div.stack.tight',
        h('h3', 'Show only'),
        option('favorites', 'My favorites'),
        option('mine', 'Recipes I added'),
        option('never_made', 'Not made yet'),
      )
    )
  }
  const canMakeButton = () =>
    member &&
    h(
      'button.btn',
      {
        type: 'button',
        onclick: guard(async () => {
          const answer = await askWhatIsThere(filters.have)
          if (!answer) return
          filters.have = answer.have
          filters.pantry = answer.pantry ? '1' : ''
          load()
        }),
      },
      icon('pot'),
      'What can I make?',
    )
  const more = () =>
    h(
      'div.stack',
      memberFilter(),
      MORE_KINDS.map(([kind, title]) => tagFilter(kind, title)),
    )

  /** On a wide screen each filter is a drop-down. On a small one they share a single sheet. */
  function drawBar() {
    for (const mark of marks) mark()
    if (bar.contains(document.activeElement)) return // redrawing now would close the panel being used
    marks = []
    /** @param {() => any} isOn Whether this filter is in use, which gives its button a color. */
    const dropDown = (label, build, isOn) => {
      const box = popover([label, icon('chevron')], build, { class: 'slim' })
      const mark = () => box.button.classList.toggle('on', Boolean(isOn()))
      marks.push(mark)
      mark()
      return box
    }
    const kindIsOn = (kind) => tagsOf(kind).some((tag) => filters.tag.includes(tag.name))
    const everything = () =>
      h(
        'div.stack',
        ingredientFilters(),
        h(
          'div.stack.tight',
          h('h3', 'Time'),
          select(TIMES, filters.max_min, (value) => ((filters.max_min = value), load()), {
            'aria-label': 'Longest total time',
          }),
        ),
        memberFilter(),
        [...MAIN_KINDS, ...MORE_KINDS].map(([kind, title]) => tagFilter(kind, title)),
      )
    const openSheet = () =>
      dialog('Filters', everything, (close) =>
        h('button.btn.main', { type: 'button', onclick: () => close() }, 'Show recipes'),
      )
    const hasMore = member || MORE_KINDS.some(([kind]) => tagsOf(kind).length)

    fill(
      bar,
      h(
        'div.row.wide-only',
        dropDown('Ingredients', ingredientFilters, () => filters.with.length + filters.without.length),
        dropDown('Time', timeFilter, () => filters.max_min),
        MAIN_KINDS.map(
          ([kind, title]) =>
            tagsOf(kind).length > 0 &&
            dropDown(
              title,
              () => tagFilter(kind, title),
              () => kindIsOn(kind),
            ),
        ),
        hasMore &&
          dropDown(
            'More',
            more,
            () =>
              filters.favorites || filters.mine || filters.never_made || MORE_KINDS.some(([kind]) => kindIsOn(kind)),
          ),
      ),
      h('button.btn.slim.small-only', { type: 'button', onclick: openSheet }, icon('filter'), 'Filters'),
      canMakeButton(),
    )
  }

  /* toolbar */

  let typing
  const search = h('input', {
    type: 'search',
    value: filters.q,
    placeholder: 'Search recipes or ingredients',
    'aria-label': 'Search recipes',
    oninput: () => {
      filters.q = search.value.trim()
      clearTimeout(typing)
      typing = setTimeout(load, 220)
    },
  })
  const sorts = member ? [...SORTS, ...MEMBER_SORTS] : SORTS
  fill(
    root,
    h('h1.sr-only', 'Recipes'),
    h('div.search', icon('search'), search),
    bar,
    chips,
    comingUp,
    h(
      'div.list-head',
      count,
      h(
        'div.row',
        select(sorts, filters.sort, (value) => ((filters.sort = value), load()), {
          'aria-label': 'Sort by',
          class: 'slim',
        }),
        member && selectButton(() => draw()),
      ),
    ),
    results,
  )
  await Promise.all([load(), member && drawComingUp(comingUp)])
  return () => {
    clearTimeout(typing)
    document.body.classList.remove('selecting')
    fill(document.getElementById('selection'))
  }
}

/** The next few planned meals, above the list. Left out quietly if there are none or the request fails. */
async function drawComingUp(place) {
  const { entries } = await api(`/api/plan?from=${today()}&to=${addDays(today(), 6)}`).catch(() => ({ entries: [] }))
  const next = entries.filter((entry) => !entry.made).slice(0, 4)
  if (!next.length) return
  const item = (entry) =>
    h(
      'a.up-next',
      { href: entry.recipe_id ? `/recipe/${entry.recipe_id}` : `/calendar?day=${entry.day}` },
      picture(entry),
      h('span', h('span.soft', relativeDay(entry.day)), h('b', entry.title)),
    )
  fill(place, h('section.coming-up', { 'aria-label': 'Coming up' }, next.map(item)))
}
