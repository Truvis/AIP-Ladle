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
import { addDays, plural, relativeDay, showDay, showMinutes, today } from '../format.js'
import { go } from '../router.js'
import { download, emailRecipes } from '../share.js'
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
  ['protein', 'Most protein'],
  ['fiber', 'Most fiber'],
  ['calories', 'Fewest calories'],
  ['carbs', 'Fewest carbs'],
  ['sodium', 'Least sodium'],
]
const MEMBER_SORTS = [
  ['most_made', 'Made most often'],
  ['longest_ago', 'Not made in a while'],
]

/** Filters that hold several values, and those that hold one. These are also the names used in the address. */
const LISTS = ['with', 'without', 'tag', 'have']
const SINGLES = [
  'q',
  'max_min',
  'sort',
  'favorites',
  'mine',
  'never_made',
  'pantry',
  'subs',
  'household',
  'gap',
  'since',
]

/** What recipes can miss: the names of GAPS in app/recipes.py, in words. Settings, Tools leads here with one of them. */
export const GAP_NAMES = {
  unclear: 'With unclear steps',
  no_nutrition: 'Without nutrition',
  estimated: 'With estimated nutrition',
  no_picture: 'Without a picture',
  no_time: 'Without a time',
  no_servings: 'Without servings',
  odd_servings: 'With servings that look wrong',
  odd_nutrition: 'With nutrition from the site that looks wrong',
  no_steps: 'Without steps',
  no_notes: 'Website not opened for notes',
  unread: 'With an unknown food',
}

/**
 * What a serving should have, as [name in the address, label, unit, usual limits]. "min_" asks for at least that much
 * and "max_" for no more than that.
 */
const NUTRITION = [
  ['min_protein', 'Protein, at least', 'g', [15, 25, 35]],
  ['min_fiber', 'Fiber, at least', 'g', [5, 8, 12]],
  ['max_calories', 'Calories, up to', '', [300, 500, 700]],
  ['max_carbs', 'Carbs, up to', 'g', [20, 40, 60]],
  ['max_sugar', 'Sugar, up to', 'g', [5, 10, 20]],
  ['max_fat', 'Fat, up to', 'g', [10, 20, 30]],
  ['max_saturated_fat', 'Saturated fat, up to', 'g', [3, 6, 10]],
  ['max_sodium', 'Sodium, up to', 'mg', [400, 600, 900]],
]
SINGLES.push(...NUTRITION.map(([name]) => name))
/** What a card shows of the nutrition, when the list is filtered or sorted by it. */
const ON_CARD = {
  protein: 'g protein',
  fiber: 'g fiber',
  calories: ' calories',
  carbs: 'g carbs',
  sodium: ' mg sodium',
}

/* ------------------------------------------------------------------- cards */

/**
 * One recipe in a grid.
 * @param {object} recipe As returned by /api/recipes.
 * @param {() => void} onselect Called after it is selected or unselected.
 * @param {string[]} [facts] Names of nutrition facts to show (keys of ON_CARD).
 */
export function recipeCard(recipe, onselect, facts = []) {
  const isSelected = () => state.selected.has(recipe.id)
  const card = h('article.card', { class: isSelected() ? 'selected' : '' })
  const photo = picture(recipe)
  if (recipe.visibility !== 'public') {
    const names = {
      private: ['lock', 'Only you'],
      household: ['people', recipe.household || 'A household'],
      shared: ['people', 'Shared with you'],
    }
    const [iconName, label] = names[recipe.visibility] || ['people', 'Members']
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
      facts.map(
        (name) =>
          recipe[name] !== null &&
          recipe[name] !== undefined &&
          h(
            'span',
            { title: recipe.nutrition_source === 'site' ? '' : 'An estimate' },
            Math.round(recipe[name]) + ON_CARD[name],
          ),
      ),
    ),
    recipe.missing && missingLine(recipe.missing),
    recipe.instead && insteadLine(recipe.instead),
  ])
}

/** For a search with substitutes: what the ingredient would replace in this recipe. */
const insteadLine = (swaps) =>
  h(
    'p.instead',
    icon('swap'),
    swaps.map(({ use, for: food }) => `${use[0].toUpperCase()}${use.slice(1)} instead of ${food}`).join(', '),
  )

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
      h('button.btn', { type: 'button', onclick: use(() => addToCollection(ids())) }, icon('book'), 'Collection'),
      menu(() => [
        menuItem(
          'plus',
          'Add a tag',
          use(() => tagRecipes(ids())),
        ),
        menuItem(
          'download',
          'Download',
          guard(() => download('Download as one file', { ids: ids(), title: 'Our recipes' })),
        ),
        (state.site.mail || state.user.admin) &&
          menuItem(
            'mail',
            'Email',
            guard(() => emailRecipes(ids())),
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
  let withSubs = 0 // how many more there would be if substitutes counted
  let request = 0
  let seed = 1
  let marks = [] // functions that color the filter buttons in use

  const results = h('div')
  const count = h('p.soft', { role: 'status' })
  const chips = h('div.chips')
  const bar = h('div.filter-bar')
  const comingUp = h('div')
  const isFiltered = () =>
    Object.entries(filters).some(([name, value]) => name !== 'sort' && name !== 'subs' && value.length > 0)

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
    if (!more) withSubs = answer.with_subs
    Object.assign(params.place, { count: shown.length, seed })
    // The server answers with standard names, so "coriander leaves" turns into "cilantro" on the chip.
    filters.with = answer.resolved.with
    filters.without = answer.resolved.without
    draw()
  })

  /** Takes all filters off. The order stays. */
  function clearFilters() {
    for (const name of LISTS) filters[name] = []
    for (const name of SINGLES) if (name !== 'sort') filters[name] = ''
    search.value = ''
    load()
  }

  /* drawing */

  /** Shows the recipes that were loaded, and the button for more of them. */
  function draw() {
    count.textContent = total ? plural(total, 'recipe') : ''
    drawChips()
    drawBar()
    comingUp.hidden = isFiltered()
    if (backupLink) {
      // "What can I make?" isn't a filter that a backup knows
      backupLink.hidden = !isFiltered() || !total || filters.have.length > 0 || Boolean(filters.pantry)
      backupLink.href = `/settings/backup${location.search}`
    }
    const redraw = () => load()
    drawSelectionBar(redraw)
    if (!shown.length) return fill(results, withSubs ? offerSubs() : emptyMessage())
    const facts = Object.keys(ON_CARD).filter(
      (name) => filters.sort === name || filters[`min_${name}`] || filters[`max_${name}`],
    )
    const cards = shown.map((recipe) => recipeCard(recipe, () => drawSelectionBar(redraw), facts))
    const moreButton = h('button.btn', { type: 'button', onclick: () => load({ more: true }) }, 'Show more')
    return fill(
      results,
      withSubs > 0 && offerSubs(),
      h('div.grid', cards),
      total > shown.length && h('p.center', moreButton),
    )
  }

  /** Says how many recipes the ingredient would fit in as a substitute, with a button to see those too. */
  function offerSubs() {
    const what = filters.with.length ? filters.with.join(' and ') : filters.q
    const them = shown.length ? `${plural(withSubs, 'more recipe')}` : plural(withSubs, 'recipe')
    return h(
      shown.length ? 'div.offer-subs' : 'div.empty',
      !shown.length && h('h2', `No recipes with ${what}`),
      h('p', `${them} where ${what} can replace something else.`),
      h('button.btn', { type: 'button', onclick: () => ((filters.subs = '1'), load()) }, icon('swap'), 'Show them'),
    )
  }

  /** What to say when there is nothing to show: nothing fits the filters, or there are no recipes yet. */
  function emptyMessage() {
    if (isFiltered()) {
      return h(
        'div.empty',
        h('h2', 'No recipes match'),
        h('p', 'Remove a filter, or search for something else.'),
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
        h(
          'a.btn.main',
          { href: '/import' },
          icon(state.site.offline ? 'camera' : 'link'),
          state.site.offline ? 'Add from a file' : 'Add from a link',
        ),
        h('a.btn', { href: '/new' }, 'Type one in'),
      ),
    )
  }

  /** Shows each filter that is on as a chip with an x to take it off. */
  function drawChips() {
    const dropFrom = (name, value) => () => ((filters[name] = filters[name].filter((other) => other !== value)), load())
    const clear = (name) => () => ((filters[name] = ''), load())
    const single = {
      max_min: showMinutes(Number(filters.max_min)) + ' or less',
      favorites: 'Favorites',
      mine: 'Added by me',
      never_made: 'Not made yet',
      household: filters.household === 'public' ? 'Public recipes' : `From ${householdName()}`,
      gap: GAP_NAMES[filters.gap],
      since: filters.since && `Added since ${showDay(filters.since)}`,
      subs: (filters.with.length > 0 || filters.q) && 'Substitutes too',
    }
    fill(
      chips,
      filters.with.map((name) => chip(`With ${name}`, { onremove: dropFrom('with', name) })),
      filters.without.map((name) => chip(`No ${name}`, { onremove: dropFrom('without', name), kind: 'no' })),
      filters.tag.map((name) => chip(name, { onremove: dropFrom('tag', name) })),
      Object.keys(single).map((name) => filters[name] && single[name] && chip(single[name], { onremove: clear(name) })),
      NUTRITION.map(
        ([name, label, unit]) =>
          filters[name] && chip(`${label.replace(',', '')} ${filters[name]} ${unit}`.trim(), { onremove: clear(name) }),
      ),
      (filters.have.length > 0 || filters.pantry) &&
        chip('What I can make', { onremove: () => ((filters.have = []), (filters.pantry = ''), load()) }),
      isFiltered() && h('button.link', { type: 'button', onclick: clearFilters }, 'Clear all'),
    )
  }

  /* filters */

  const homes = member ? state.site.households || [] : []
  const householdName = () => homes.find((home) => String(home.id) === filters.household)?.name || 'another household'
  const households = () => [
    ['', 'All that I can see'],
    ...homes.map((home) => [String(home.id), home.name]),
    ['public', 'Public recipes'],
  ]
  /** Recipes that were added in one of your households, or those that everyone can see. */
  const householdFilter = () => choices(households(), 'household')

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
      checkbox(
        'Also where it works as a substitute',
        Boolean(filters.subs),
        (on) => ((filters.subs = on ? '1' : ''), load()),
      ),
      ingredientFilter('without', 'Must not have'),
    )

  /** A menu to choose one value for a filter. */
  const choices = (options, name) =>
    h(
      'div.menu',
      options.map(([value, label]) =>
        h(
          'button',
          {
            type: 'button',
            'aria-pressed': String(filters[name] === value),
            onclick: () => ((filters[name] = value), load()),
          },
          label,
        ),
      ),
    )

  const timeFilter = () => choices(TIMES, 'max_min')

  /** Limits for what a serving contains: three usual ones to press, or any number typed. */
  const nutritionFilter = () => {
    const row = ([name, label, unit, usual]) => {
      const input = h('input', {
        inputmode: 'decimal',
        value: filters[name],
        'aria-label': `${label} (${unit || 'kcal'})`,
        placeholder: unit || 'kcal',
        onchange: () => set(input.value.replace(',', '.')),
      })
      const buttons = usual.map((limit) =>
        h(
          'button.chip',
          { type: 'button', onclick: () => set(filters[name] === String(limit) ? '' : String(limit)) },
          String(limit),
        ),
      )
      const mark = () => {
        input.value = filters[name]
        for (const button of buttons) button.setAttribute('aria-pressed', String(button.textContent === filters[name]))
      }
      const set = (value) => {
        filters[name] = parseFloat(value) >= 0 ? String(parseFloat(value)) : ''
        mark()
        load()
      }
      mark()
      return h('div.limit', h('span', label), h('div.row', buttons, input))
    }
    return h(
      'div.stack',
      h('h3', 'In one serving'),
      h('div', NUTRITION.map(row)),
      h('p.help', 'Many numbers are estimated from the ingredients. Recipes without any are left out.'),
    )
  }
  const nutritionIsOn = () => NUTRITION.some(([name]) => filters[name])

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
        member &&
          h(
            'div.stack.tight',
            h('h3', 'Household'),
            select(households(), filters.household, (value) => ((filters.household = value), load()), {
              'aria-label': 'Household',
            }),
          ),
        nutritionFilter(),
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
        dropDown('Nutrition', nutritionFilter, nutritionIsOn),
        MAIN_KINDS.map(
          ([kind, title]) =>
            tagsOf(kind).length > 0 &&
            dropDown(
              title,
              () => tagFilter(kind, title),
              () => kindIsOn(kind),
            ),
        ),
        member && dropDown('Household', householdFilter, () => filters.household),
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
  const searchBox = withSuggestions(search, {
    recipe: (recipe) => go(`/recipe/${recipe.id}`),
    ingredient: (name) => takeFilter('with', name),
    tag: (name) => takeFilter('tag', name),
  })
  /** Turns a suggestion into a filter, and empties the box it came from. */
  function takeFilter(list, name) {
    if (!filters[list].includes(name)) filters[list].push(name)
    clearTimeout(typing)
    filters.q = search.value = ''
    load()
  }
  const backupLink = state.user?.admin && h('a.btn.quiet.slim.wide-only', { hidden: true }, 'Back up these')
  const sorts = member ? [...SORTS, ...MEMBER_SORTS] : SORTS
  fill(
    root,
    h('h1.sr-only', 'Recipes'),
    h('div.search', icon('search'), searchBox),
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
        backupLink,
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

/**
 * Adds suggestions to the big search box: recipes to open, and ingredients and tags to filter by. Typing on and pressing
 * Enter searches as before.
 * @param {HTMLInputElement} input
 * @param {Record<'recipe'|'ingredient'|'tag', Function>} pick What to do with each kind.
 */
function withSuggestions(input, pick) {
  const list = h('ul', { hidden: true, role: 'listbox' })
  let request = 0
  let rows = []
  let highlighted = -1
  const close = () => {
    request++
    list.hidden = true
    rows = []
    highlighted = -1
  }
  const look = async () => {
    const mine = ++request
    const text = input.value.trim()
    if (text.length < 2) return close()
    await new Promise((resolve) => setTimeout(resolve, 150))
    if (mine !== request) return
    const found = await api(`/api/suggest?for=search&q=${encodeURIComponent(text)}`).catch(() => null)
    if (mine !== request || document.activeElement !== input) return
    if (!found?.recipes) return close()
    const row = (kind, value, ...content) => {
      const run = () => (close(), pick[kind](value))
      const element = h('li', { role: 'option', onmousedown: (event) => (event.preventDefault(), run()) }, content)
      rows.push({ element, run })
      return element
    }
    rows = []
    highlighted = -1
    fill(
      list,
      found.recipes.map((recipe) => row('recipe', recipe, picture(recipe), h('span.grow', recipe.title))),
      found.ingredients.map((name) =>
        row('ingredient', name, icon('leaf'), h('span.grow', name), h('span.soft', 'Ingredient')),
      ),
      found.tags.map((name) => row('tag', name, icon('filter'), h('span.grow', name), h('span.soft', 'Tag'))),
    )
    list.hidden = !rows.length
  }
  input.addEventListener('input', look)
  input.addEventListener('blur', () => setTimeout(close, 180))
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') return highlighted >= 0 ? (event.preventDefault(), rows[highlighted].run()) : close()
    if (list.hidden) return undefined
    if (event.key === 'Escape') return (event.preventDefault(), close())
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return undefined
    event.preventDefault()
    highlighted = Math.max(-1, Math.min(rows.length - 1, highlighted + (event.key === 'ArrowDown' ? 1 : -1)))
    for (const [index, { element }] of rows.entries())
      element.setAttribute('aria-selected', String(index === highlighted))
    return rows[highlighted]?.element.scrollIntoView({ block: 'nearest' })
  })
  return h('div.suggest.grow', input, list)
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
