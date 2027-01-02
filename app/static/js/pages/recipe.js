/**
 * One recipe. The cooking comes first: picture, a checklist of ingredients that scales, and the method step by
 * step. Where it came from and what others thought are below that.
 */
import { addToCollection, favoriteButton, planRecipes, recordMade, shareRecipe, shopFor } from '../actions.js'
import { api, saved, sharedAddress, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { dayOf, plural, relativeDay, showDay, showMinutes } from '../format.js'
import { progressOf } from '../progress.js'
import { go, reload } from '../router.js'
import { allowSound, startTimer } from '../timers.js'
import { nutritionLabel, rounded } from '../label.js'
import { editNutrition } from '../nutrition.js'
import { download, emailRecipes } from '../share.js'
import { improve, showVersions } from '../improve.js'
import { openRemote } from '../remote.js'
import {
  ingredientFacts,
  substituteLine,
  substitutePanel,
  substitutesOf,
  substituteText,
  swapButton,
} from '../substitutes.js'
import { convertTemperatures, shortName, showIngredient, splitTimes } from '../units.js'
import {
  confirmAction,
  copyText,
  guard,
  menu,
  menuItem,
  menuLink,
  picture,
  rating,
  segmented,
  stepper,
  toast,
} from '../widgets.js'

/** Fetches a recipe by id, or by the secret part of a share link. */
export const loadRecipe = (id, token) => api(token ? sharedAddress(token) : `/api/recipes/${id}`)

/** The servings to show: what the address asks for ("?servings=6"), or else what the recipe is written for. */
export function wantedServings(params, recipe) {
  const asked = parseFloat(params.get('servings'))
  return asked > 0 ? Math.min(999, asked) : recipe.servings || 1
}

/** US, metric or as written: the person's own setting, or this browser's for visitors. */
export const preferredUnits = () => state.user?.prefs.units || saved.get('units', 'original')

/** The words of a step, with lengths of time turned into buttons that start a timer. */
export const stepText = (text) =>
  splitTimes(text).map((part) => {
    if (typeof part === 'string') return part
    const start = () => {
      startTimer(part.seconds, part.label)
      toast(`Timer started: ${part.label}`)
    }
    return h('button.time', { type: 'button', title: 'Start a timer', onclick: start }, part.label)
  })

/**
 * What a step is about, under its text: the amounts of the ingredients it uses, and the notes it points at. The server has
 * worked out which those are and how much of them (see app/steps.py), also for "mix the sauce ingredients", "half of the oil"
 * and "add the remaining spices". Each food stands there once, and not at all when there is nothing to add to the words.
 * @param {object} swaps From substitutesOf(). What was picked there is shown in place of the ingredient.
 */
export function stepAmounts(step, recipe, factor, system, swaps) {
  const { uses, own, notes } = step.about
  const row = (place) => {
    const ingredient = recipe.ingredients[place]
    const part = own[place] // how much of it goes into this step, when that isn't all
    const sub = swaps.at(place)
    if (sub) {
      const share = part ? part.share : 1
      const text = share ? substituteText(sub, factor * share, system) : sub.parts.map((one) => one.name).join(' + ')
      return [[text, `instead of ${shortName({ ...ingredient, qty: 0 })}`]]
    }
    if (part && 'said' in part) return part.said ? [] : [['', shortName(ingredient)]]
    // "juice of 1 lime" and "a small wedge of cabbage (about 2 cups)" have their amount inside the text
    const from = part || (ingredient.qty ? ingredient : { qty: ingredient.alt_qty, unit: ingredient.alt_unit })
    const amount = { ...ingredient, qty: from.qty, qty_max: from.qty_max || null, unit: from.unit }
    const name = shortName(amount, from.qty * factor)
    const { take } = ingredient // "1 tsp lemon zest", "2 lemons (zest)"
    const parts = [
      [showIngredient(amount, factor, system).amount, take ? `${name} ${from.unit ? take : `(${take})`}` : name],
    ]
    for (const other of ingredient.more || []) {
      if (other.part === '&' && !part) parts[0][1] += ` and ${shortName(other)}`
      if (other.part === '+' && !part) parts.push([showIngredient(other, factor, system).amount, shortName(other)])
    }
    return parts
  }
  const rows = uses.flatMap(row).map(([amount, name]) => h('li', amount && h('b', amount), amount && ' ', name))
  return [
    rows.length > 0 && h('ul.uses', rows),
    notes && h('p.uses.from-notes', h('b', 'From the notes: '), notes.length > 700 ? `${notes.slice(0, 700)}…` : notes),
  ]
}

/** Where a recipe came from, as a link when there is one. */
function sourceLink(recipe) {
  const address = recipe.source_url && URL.canParse(recipe.source_url) ? new URL(recipe.source_url) : null
  const site = recipe.source_name || address?.hostname.replace(/^www\./, '')
  if (!address) return site
  return h('a', { href: recipe.source_url, rel: 'noopener noreferrer', target: '_blank' }, site)
}

/** One quiet line under the buttons: the source, who can see it, and when it was made. */
function summaryLine(recipe, token) {
  const site = sourceLink(recipe)
  const names = {
    private: 'Only you can see this. ',
    members: 'Members only. ',
    shared: `Shared with you by ${recipe.owner}. `,
  }
  const home = recipe.household ? `Only ${recipe.household.name} can see this. ` : 'Only a household can see this. '
  const seenBy = recipe.visibility === 'household' ? home : names[recipe.visibility]
  return h(
    'p.soft.small',
    site && ['From ', site, '. '],
    !token && seenBy,
    recipe.made?.length > 0 && `Made ${plural(recipe.made.length, 'time')}, last ${relativeDay(recipe.made[0].day)}. `,
    recipe.planned?.length > 0 && `Planned for ${relativeDay(recipe.planned[0].day)}.`,
  )
}

/** The details that aren't needed for cooking, at the bottom of the page. */
function about(recipe) {
  const longDate = { year: 'numeric', month: 'long', day: 'numeric' }
  const date = (day) => day && showDay(day, longDate)
  const site = recipe.details || {}
  const list = (values) => values?.length > 0 && values.join(', ')
  const votes = site.rating_count ? ` out of 5, from ${plural(site.rating_count, 'rating')}` : ' out of 5'
  const video =
    site.video && h('a', { href: site.video, rel: 'noopener noreferrer', target: '_blank' }, 'Watch on their site')
  const foundOn =
    site.found_on &&
    h('a', { href: site.found_on, rel: 'noopener noreferrer', target: '_blank' }, new URL(site.found_on).hostname)
  const facts = [
    ['Source', sourceLink(recipe)],
    ['Author', recipe.author],
    ['Published', date(recipe.published)],
    ['Updated there', site.updated !== recipe.published && date(site.updated)],
    ['Rated there', site.rating && `${site.rating}${votes}`],
    ['Category', list(site.category)],
    ['Cuisine', list(site.cuisine)],
    ['Tags on their site', list([...(site.keywords || []), ...(site.diet || [])].slice(0, 15))],
    ['How it’s cooked', site.method],
    ['Equipment', list(site.equipment)],
    ['Cost', site.cost],
    ['Difficulty', site.difficulty],
    ['Imported from', site.from_app],
    ['Saved there on', date(/^\d{4}-\d\d-\d\d$/.test(site.added) && site.added)],
    ['Found on', foundOn],
    ['Video', video],
    ['Photo by', site.photo_credit],
    ['Added', `${date(dayOf(recipe.created_at))}${recipe.owner ? `, by ${recipe.owner}` : ''}`],
    ['Last changed', recipe.updated_at !== recipe.created_at && date(dayOf(recipe.updated_at))],
  ]
  const row = ([label, value]) => value && h('div', h('dt', label), h('dd', value))
  return h('dl.about', facts.map(row))
}

/**
 * A part of the page that is closed until somebody opens it. Which ones are open is remembered in this browser.
 * @param {string} name What it is remembered as.
 * @param {string} title
 * @param {any} hint A few words next to the title, to say what is inside.
 */
function fold(name, title, hint, ...content) {
  const open = saved.get('open-folds', [])
  // Saved at the click, not at the "toggle" event: that one comes later, and is lost when the page is left right away.
  const remember = () => {
    const others = saved.get('open-folds', []).filter((other) => other !== name)
    saved.set('open-folds', box.open ? others : [...others, name]) // it isn't open or closed yet
  }
  const box = h(
    'details.fold',
    { open: open.includes(name) },
    h('summary', { onclick: remember }, h('h2', title), hint && h('span.soft', hint), icon('chevron')),
    h('div.stack', content),
  )
  return box
}

/** The main picture, with small ones below for choosing another. */
function gallery(recipe) {
  const main = picture(recipe, 'full')
  if (recipe.images.length < 2) return h('div.gallery', main)
  const thumbnails = recipe.images.map((id, index) =>
    h(
      'button',
      {
        type: 'button',
        'aria-label': `Picture ${index + 1}`,
        'aria-pressed': String(index === 0),
        onclick: (event) => {
          main.querySelector('img').src = `/img/${id}/full`
          for (const other of thumbnails) other.setAttribute('aria-pressed', String(other === event.currentTarget))
        },
      },
      h('img', { src: `/img/${id}/card`, alt: '' }),
    ),
  )
  return h('div.gallery', main, h('div.thumbnails', thumbnails))
}

/** /recipe/:id, and /shared/:token for someone who followed a share link. */
export default async function recipePage(root, params, id, token) {
  const recipe = await loadRecipe(id, token)
  const member = state.user && !token // someone who followed a share link only gets to read
  const address = token ? `/shared/${token}` : `/recipe/${recipe.id}`
  document.title = `${recipe.title} | ${state.site.site_name}`

  const written = recipe.servings || 1 // what the amounts in the recipe are for
  let wanted = wantedServings(params, recipe)
  let system = preferredUnits()
  const progress = progressOf(recipe.id) // what is checked off
  const swaps = substitutesOf(recipe, token)
  let opened = null // the ingredient whose substitutes are open
  if (swaps.count()) await swaps.load().catch(() => {}) // offline: then the recipe as it is written

  /* ingredients and method: redrawn when the servings or units change */

  const ingredientList = h('div')
  const stepList = h('ol.steps')
  const checkedLine = h('p.checked-line.no-print')
  const swappedLine = h('p.swapped-line.no-print')

  /** "3 of 12 ready", with a way to start again. Hidden until something is checked off. */
  function drawChecked() {
    const ready = progress.count('ingredients')
    const done = progress.count('steps')
    const clear = () => (progress.clear(), draw())
    checkedLine.hidden = !ready && !done
    fill(
      checkedLine,
      `${ready} of ${recipe.ingredients.length} ready`,
      done > 0 && `, ${done} of ${recipe.steps.length} steps done`,
      h('button.link', { type: 'button', onclick: clear }, 'Clear'),
    )
  }

  /** "2 substitutes used", with a way back to the recipe as it is written. */
  function drawSwapped() {
    const count = swaps.count()
    swappedLine.hidden = !count
    const undo = () => (swaps.clear(), draw())
    fill(
      swappedLine,
      `${plural(count, 'substitute')} used`,
      h('button.link', { type: 'button', onclick: undo }, 'Back to the recipe as written'),
    )
  }

  /** One line of the checklist. If something can be used instead, it ends in a button that opens the choices. */
  function ingredientRow(ingredient, index) {
    const factor = wanted / written
    const { amount, text, hint } = showIngredient(ingredient, factor, system)
    const sub = swaps.at(index)
    const [quantity, name] = sub ? substituteLine(sub, factor, system) : [amount, text]
    const check = (event) => (progress.set('ingredients', index, event.target.checked), drawChecked())
    const line = h(
      'label.ingredient',
      h('input.round', { type: 'checkbox', checked: progress.has('ingredients', index), onchange: check }),
      h('b.amount', quantity),
      ' ',
      h(
        'span',
        name,
        !sub && hint && h('span.soft', ` (${hint} for ${wanted})`),
        sub && h('span.help', `Instead of ${`${amount} ${text}`.trim()}`),
      ),
    )
    if (!swaps.options(index).length) return h('div.with-swap', line)
    const isOpen = opened === index
    const toggle = () => ((opened = isOpen ? null : index), draw())
    const pick = (id) => (swaps.pick(index, id), draw())
    return [
      h('div.with-swap', { class: isOpen ? 'open' : '' }, line, swapButton(ingredient, isOpen, toggle)),
      isOpen && substitutePanel(swaps, index, ingredient, factor, system, pick),
    ]
  }

  /** One step. Its number is a button that marks it as done. */
  function stepRow(step, index, number) {
    const isDone = () => progress.has('steps', index)
    const marker = h('button.step-number', {
      type: 'button',
      onclick: () => (progress.set('steps', index, !isDone()), show(), drawChecked()),
    })
    const row = h(
      'li',
      marker,
      h(
        'div',
        h('p', stepText(convertTemperatures(step.text, system))),
        stepAmounts(step, recipe, wanted / written, system, swaps),
      ),
    )
    /** Shows whether a step is done. */
    function show() {
      row.classList.toggle('done', isDone())
      marker.setAttribute('aria-pressed', String(isDone()))
      marker.setAttribute('aria-label', `Step ${number} done`)
      fill(marker, isDone() ? icon('check') : String(number))
    }
    show()
    return row
  }

  /** Shows the ingredients in the amounts and units that were chosen. */
  function draw() {
    let section = ''
    /** A heading whenever a new group starts. */
    const heading = (row) => {
      if (row.section === section) return null
      section = row.section
      return section && h('h3', section)
    }
    fill(
      ingredientList,
      recipe.ingredients.map((ingredient, index) => [heading(ingredient), ingredientRow(ingredient, index)]),
    )

    section = ''
    fill(
      stepList,
      recipe.steps.map((step, index) => {
        const title = heading(step)
        return [title && h('li.section', title), stepRow(step, index, index + 1)]
      }),
    )
    drawChecked()
    drawSwapped()
    drawNutrition()
  }

  /* substitutes and nutrition */

  const nutritionBox = h('div.nutrition')
  const calories = h('span')
  const nutritionFold =
    recipe.ingredients.length > 0 || recipe.facts?.source
      ? fold('nutrition', 'Nutrition', calories, nutritionBox)
      : null
  nutritionFold?.addEventListener('toggle', () => nutritionFold.open && drawNutrition())

  /** The label, and what every ingredient adds. Only worked out while it can be seen. */
  function drawNutrition() {
    const each = recipe.facts?.source && swaps.apply(recipe.facts.facts).facts.calories
    const about = recipe.facts?.source === 'estimate' ? 'About ' : ''
    if (each > 0) fill(calories, `${about}${rounded('calories', each)} calories in a serving`)
    if (!nutritionFold?.open) return
    const show = () => fill(nutritionBox, nutrition(recipe, swaps, wanted / written, system))
    show()
    swaps.load().then(show, () => {}) // without them there still is the label
  }
  draw()
  if (recipe.ingredients.length && !swaps.count()) swaps.load().then(draw, () => {}) // the buttons follow a moment later

  const changeUnits = (value) => {
    system = value
    saved.set('units', value)
    if (state.user) {
      state.user.prefs.units = value
      api('/api/me', 'PATCH', { prefs: { units: value } }).catch(() => {}) // only a preference: fine to lose
    }
    draw()
  }

  /* actions */

  const asText = () => {
    const ingredient = (item) => {
      const { amount, text } = showIngredient(item, wanted / written, system)
      return `${amount} ${text}`.trim()
    }
    const steps = recipe.steps.map((step, index) => `${index + 1}. ${step.text}`)
    return [recipe.title, '', ...recipe.ingredients.map(ingredient), '', ...steps].join('\n')
  }
  /** Gets what is missing here from the page the recipe came from. When the site asks for a person, there is one now. */
  const fillIn = guard(async () => {
    const address = `/api/recipes/${recipe.id}/fill`
    toast('Opening the page…')
    let answer
    try {
      answer = await api(address, 'POST')
    } catch (error) {
      if (error.code !== 'blocked' || !state.site.browser) throw error
      const page = await openRemote(recipe.source_url)
      if (!page) return
      answer = await api(address, 'POST', { html: page.html })
    }
    toast(answer.changed ? 'Filled in' : 'Its page has nothing that is missing here')
    if (answer.changed) reload()
  })
  const makeCopy = guard(async () => {
    const copy = await api(`/api/recipes/${recipe.id}/copy`, 'POST')
    go(`/recipe/${copy.id}/edit`)
  })
  const remove = guard(async () => {
    const text = `“${recipe.title}” will be removed for everyone. Its place in the calendar's history is kept.`
    if (!(await confirmAction('Delete this recipe?', text, 'Delete'))) return
    await api(`/api/recipes/${recipe.id}`, 'DELETE')
    state.selected.delete(recipe.id)
    toast('Deleted')
    go('/')
  })
  const madeIt = guard(async () => {
    if (!(await recordMade({ ...recipe, servings: wanted }))) return
    progress.clear() // cooked, so the next time starts with a clean list
    reload()
  })

  const actions = h(
    'div.actions',
    recipe.steps.length > 0 &&
      h('a.btn.main', { href: `${address}/cook`, onclick: startCooking }, icon('pot'), 'Start cooking'),
    member && [
      h(
        'button.btn',
        { type: 'button', onclick: guard(() => planRecipes([{ ...recipe, servings: wanted }])) },
        icon('calendar'),
        'Plan',
      ),
      h(
        'button.btn',
        { type: 'button', onclick: guard(() => shopFor([{ ...recipe, wanted }])) },
        icon('basket'),
        'Shop',
      ),
    ],
    h(
      'div.row.nowrap',
      member && [
        favoriteButton(recipe, 'btn square heart-button'),
        h(
          'button.btn.square',
          {
            type: 'button',
            'aria-label': 'Add to a collection',
            title: 'Add to a collection',
            onclick: guard(() => addToCollection([recipe.id])),
          },
          icon('book'),
        ),
      ],
      menu(() => [
        member && menuItem('check', 'I made this', madeIt),
        menuItem('download', 'Download', () =>
          download(
            'Download this recipe',
            { ids: [recipe.id] },
            { one: true, token, servings: wanted !== written && wanted },
          ),
        ),
        member &&
          (state.site.mail || state.user.admin) &&
          menuItem(
            'mail',
            'Email',
            guard(() => emailRecipes([recipe.id], { title: recipe.title, servings: wanted })),
          ),
        menuItem('print', 'Print', () => setTimeout(print, 50)), // after the menu has closed
        menuItem('copy', 'Copy as text', () => copyText(asText())),
        recipe.can_decide && menuItem('link', 'Share a link', () => shareRecipe(recipe)),
        member && menuItem('copy', 'Make my own version', makeCopy),
        recipe.can_edit && [
          menuLink('edit', 'Edit', `/recipe/${recipe.id}/edit`),
          menuItem(
            'leaf',
            'Edit nutrition',
            guard(async () => (await editNutrition(recipe)) && reload()),
          ),
          member &&
            recipe.source_url &&
            !state.site.offline &&
            menuItem('link', 'Get missing data from its website', fillIn),
          member && state.site.ai && menuItem('spark', 'Improve with AI', () => improve(recipe.id, reload)),
          member && menuItem('clock', 'Earlier versions', () => showVersions(recipe.id, reload)),
          recipe.can_decide && menuItem('trash', 'Delete', remove, true),
        ],
      ]),
    ),
  )
  /** Carries the chosen servings over to the cooking view. */
  function startCooking(event) {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return // opening a new tab
    event.preventDefault()
    allowSound()
    go(`${address}/cook?servings=${wanted}`)
  }

  /* page */

  const fact = (value, label) => value && h('div', h('b', value), h('span', label))
  const servingsLabel = recipe.servings ? 'Servings' : 'Batches'
  const tagLink = (tag) => {
    const filter = isFood(tag) ? 'with' : 'tag'
    return h('a.chip', { href: `/?${filter}=${encodeURIComponent(tag.name)}` }, tag.name)
  }
  const tagGroups = [recipe.tags.filter((tag) => !isFood(tag)), recipe.tags.filter(isFood)]

  fill(
    root,
    h(
      'article.recipe',
      h(
        'header.recipe-head',
        h(
          'div.stack',
          h('h1', recipe.title),
          recipe.description && h('p.lead', recipe.description),
          h(
            'div.recipe-facts',
            fact(showMinutes(recipe.prep_min), 'Prep'),
            fact(showMinutes(recipe.cook_min), 'Cook'),
            fact(showMinutes(recipe.total_min), 'Total'),
            fact(
              recipe.rating && rating(recipe.rating),
              plural(recipe.reviews.filter((review) => review.rating).length, 'rating'),
            ),
          ),
          actions,
          summaryLine(recipe, token),
        ),
        gallery(recipe),
      ),
      h(
        'div.recipe-body',
        h(
          'section.ingredients',
          { 'aria-label': 'Ingredients' },
          h(
            'div.row.between',
            h('h2', 'Ingredients'),
            h(
              'div.no-print',
              stepper(wanted, (value) => ((wanted = value), draw()), servingsLabel),
            ),
          ),
          h(
            'div.row.between.units',
            h('span.soft', recipe.yield_text ? `Makes ${recipe.yield_text.replace(/^makes\s+/i, '')}` : servingsLabel),
            h(
              'div.no-print',
              segmented(
                [
                  ['original', 'As written'],
                  ['us', 'US'],
                  ['metric', 'Metric'],
                ],
                system,
                changeUnits,
                'Units',
              ),
            ),
          ),
          swappedLine,
          checkedLine,
          ingredientList,
        ),
        h(
          'div.stack.loose',
          h('section', { 'aria-label': 'Method' }, h('h2', 'Method'), stepList),
          recipe.notes && h('section.stack', h('h2', 'Notes'), h('p.pre', recipe.notes)),
        ),
      ),
      h(
        'div.recipe-more',
        nutritionFold,
        recipe.tags.length > 0 &&
          fold(
            'tags',
            'Tags',
            plural(recipe.tags.length, 'tag'),
            tagGroups.map((tags) => tags.length > 0 && h('div.chips', tags.map(tagLink))),
            (recipe.details?.doubted || []).map((doubt) => {
              const [diet, food] = doubt.split(': ')
              if (diet === 'quick')
                return h(
                  'p.help',
                  `${recipe.source_name || 'The site'} says quick, but it takes ${showMinutes(Number(food))}.`,
                )
              return h(
                'p.help',
                `${recipe.source_name || 'The site'} says ${diet}, but it has ${food}. So it isn’t tagged as that.`,
              )
            }),
          ),
        !token && fold('reviews', 'Ratings and comments', reviewsHint(recipe), reviews(recipe)),
        fold('about', 'About this recipe', recipe.source_name, about(recipe)),
      ),
    ),
  )

  // How tall the list is, so that the style sheet can keep it in view next to the steps
  const list = root.querySelector('.ingredients')
  new ResizeObserver(() => list.style.setProperty('--tall', `${list.offsetHeight}px`)).observe(list)
}

/** Whether a tag comes from the ingredients, rather than saying what kind of dish it is. */
const isFood = (tag) => tag.kind === 'ingredient' || tag.kind === 'staple'

/** What the closed comments section already says. */
const reviewsHint = (recipe) => (recipe.reviews.length ? plural(recipe.reviews.length, 'comment') : 'None yet')

/**
 * The label from the back of a package, and next to it what each ingredient adds. The numbers are the site's, somebody's
 * own, or added up from the ingredients. A substitute that was picked changes them.
 */
function nutrition(recipe, swaps, factor, system) {
  const known = recipe.facts?.source ? recipe.facts : null
  const { facts, unknown } = known ? swaps.apply(known.facts) : { facts: {}, unknown: [] }
  const site = recipe.source_name || 'The site'
  const theirCalories = known?.source === 'estimate' && parseFloat(recipe.nutrition?.calories) === known.facts.calories
  const origin = {
    site,
    ai: 'AI',
    estimate: theirCalories
      ? `${site} for the calories, the rest worked out from the ingredients`
      : 'Estimate from the ingredients, with official food tables. Brands can differ',
  }[known?.source]
  const added = swaps.count() - unknown.length
  const change = known && Math.round(facts.calories - known.facts.calories)
  const table = ingredientFacts(swaps, recipe, factor, system)
  const number = (calories) => rounded('calories', calories).toLocaleString()
  const useIngredients = guard(async () => {
    await api(`/api/recipes/${recipe.id}/nutrition`, 'PUT', { use: 'ingredients' })
    toast('Changed. “Edit nutrition” in the menu goes back to the site’s numbers')
    reload()
  })
  return [
    !known && noNumbers(recipe),
    known &&
      h(
        'div.stack.tight',
        known.counted &&
          h(
            'div.note.warn',
            h(
              'p',
              `These may be wrong. ${site} says ${number(known.facts.calories)} calories, but the ingredients add up to about ${number(known.counted)}.`,
            ),
            recipe.can_edit &&
              h('button.link', { type: 'button', onclick: useIngredients }, 'Use the numbers from the ingredients'),
          ),
        nutritionLabel({ facts }, known.people ? { ...recipe, servings: known.people } : recipe),
        known.people &&
          h(
            'p.help',
            `There is no number for the servings. ${known.basis}, so this is for ${known.people}.`,
            recipe.can_edit && [' ', h('a', { href: `/recipe/${recipe.id}/edit` }, 'Fill in the servings')],
          ),
        known.low !== null &&
          known.low !== undefined &&
          !added &&
          h('p', `Probably ${number(known.low)} to ${number(known.high)} calories.`),
        added > 0 &&
          h(
            'p.help',
            `With ${plural(added, 'substitute')}: ${change ? `${Math.abs(change)} calories ${change > 0 ? 'more' : 'less'} in a serving than the recipe as written.` : 'the same calories as the recipe as written.'}`,
          ),
        unknown.length > 0 && h('p.help', 'One of the substitutes has no known values, so it isn’t counted.'),
        origin && h('p.help', `Source: ${origin}.`),
        known.source === 'site' && h('p.help', 'Most recipe sites have these estimated by a program.'),
        known.source === 'estimate' &&
          known.left_out.length > 0 &&
          h('p.help', `Not counted, because the recipe doesn’t say how much: ${known.left_out.join(', ')}.`),
      ),
    table &&
      h(
        'div.stack.tight',
        h('h3', 'What each ingredient adds'),
        table,
        known?.source === 'site' &&
          h(
            'p.help',
            `The label has the numbers from ${site}. These are worked out from the ingredients, so they can differ.`,
          ),
      ),
  ]
}

/** Stands in place of the label when one serving can't be worked out: why that is, what is known, and what solves it. */
function noNumbers(recipe) {
  const { whole, missing = [] } = recipe.facts || {}
  const edit = (label) => recipe.can_edit && h('div', h('a.btn', { href: `/recipe/${recipe.id}/edit` }, label))
  if (whole)
    return h(
      'div.stack.tight',
      h('div.note', h('p', 'The recipe doesn’t say how many it serves, so these numbers are for all of it together.')),
      edit('Fill in the servings'),
      nutritionLabel({ facts: whole }, { whole: true }),
      h('p.help', 'Source: Estimate from the ingredients, with official food tables. Brands can differ.'),
    )
  const names =
    missing.length > 4 ? `${missing.slice(0, 4).join(', ')} and ${missing.length - 4} more` : missing.join(', ')
  return h(
    'div.stack.tight',
    h(
      'div.note',
      h('p', h('b', 'No nutrition, because it would be wrong.')),
      h(
        'p',
        missing.length
          ? `It can’t be told how much this adds: ${names}. Either the recipe doesn’t say how much goes in, or nothing is known about it.`
          : 'Nothing is known about what goes in.',
      ),
      missing.length > 0 && h('p', `Writing down a weight solves it, such as “${missing[0]} (200 g)”.`),
    ),
    edit('Edit the ingredients'),
  )
}

/** Your own rating and comment, then everyone else's. */
function reviews(recipe) {
  const mine = recipe.reviews.find((review) => review.mine) || { rating: 0, comment: '' }
  const others = recipe.reviews.filter((review) => !review.mine)
  let chosen = mine.rating || 0

  const starRow = h('div.star-row', { role: 'group', 'aria-label': 'Your rating' })
  const drawStars = () => {
    const star = (value) => {
      const press = () => ((chosen = chosen === value ? 0 : value), drawStars()) // pressing the same star again clears it
      return h(
        'button',
        {
          type: 'button',
          'aria-label': plural(value, 'star'),
          'aria-pressed': String(chosen >= value),
          onclick: press,
        },
        icon('star', chosen >= value),
      )
    }
    fill(starRow, [1, 2, 3, 4, 5].map(star))
  }
  drawStars()

  const comment = h('textarea', {
    placeholder: 'What worked? What would you change?',
    'aria-label': 'Your comment',
    value: mine.comment,
  })
  const save = guard(async (event) => {
    event.preventDefault()
    await api(`/api/recipes/${recipe.id}/review`, 'POST', { rating: chosen, comment: comment.value })
    toast('Saved')
    reload()
  })
  const review = (item) =>
    h(
      'div.review',
      h('div.row', h('b', item.name), item.rating && rating(item.rating)),
      item.comment && h('p.pre', item.comment),
    )

  return [
    state.user && h('form.stack.tight', { onsubmit: save }, starRow, comment, h('div', h('button.btn', 'Save'))),
    others.map(review),
    !state.user && !others.length && h('p.soft', 'No ratings yet.'),
  ]
}
