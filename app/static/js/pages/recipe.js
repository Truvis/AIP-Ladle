/**
 * One recipe. The cooking comes first: picture, a checklist of ingredients that scales, and the method step by
 * step. Where it came from and what others thought are below that.
 */
import { addToCollection, favoriteButton, planRecipes, recordMade, shareRecipe, shopFor } from '../actions.js'
import { api, saved, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { dayOf, plural, relativeDay, showDay, showMinutes } from '../format.js'
import { progressOf } from '../progress.js'
import { go, reload } from '../router.js'
import { allowSound, startTimer } from '../timers.js'
import { nutritionLabel } from '../label.js'
import { improve, showVersions } from '../improve.js'
import { convertTemperatures, shortName, showAmount, showIngredient, splitTimes } from '../units.js'
import {
  checkbox,
  confirmAction,
  copyText,
  dialog,
  field,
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
export const loadRecipe = (id, token) => api(token ? `/api/shared/${token}` : `/api/recipes/${id}`)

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
 * worked out which those are (see app/steps.py), also for "mix the sauce ingredients" and "add the remaining spices".
 * @param {(recipe: object) => void} [onconfirm] Called with the changed recipe after somebody said which ones are meant.
 */
export function stepAmounts(step, recipe, factor, system, onconfirm) {
  const { uses, guess, unclear, notes } = step.about
  const said = step.text.toLowerCase()
  const item = (ingredient) => {
    const { amount } = showIngredient(ingredient, factor, system)
    const others = (ingredient.more || []).filter((other) => other.part !== 'or')
    const names = [ingredient, ...others.filter((other) => other.part === '&')]
      .map((other) => shortName(other))
      .join(', ')
    // "juice of 1 lime" and "a small wedge of cabbage (about 2 cups)" have their amount inside the text
    const inside = !amount && ingredient.alt_qty ? showAmount(ingredient.alt_qty * factor, ingredient.alt_unit) : ''
    const parts = [[amount || inside, names]]
    for (const other of others) {
      if (other.part === '+') parts.push([showIngredient(other, factor, system).amount, shortName(other)])
    }
    // "Season with salt": nothing to add when there is no amount and the step names it already
    return parts.filter(([quantity, name]) => quantity || !said.includes(name))
  }
  const parts = uses.flatMap((place) => item(recipe.ingredients[place]))
  const confirm =
    unclear &&
    recipe.can_edit &&
    onconfirm &&
    guard(async () => {
      const changed = await confirmGroup(recipe, unclear, uses)
      if (changed) onconfirm(changed)
    })
  return [
    parts.length > 0 &&
      h(
        'p.uses',
        guess && h('span.probably', unclear ? `Probably the ${unclear}: ` : 'Probably: '),
        parts.map(([amount, name], index) => [index > 0 && ', ', amount && h('b', amount), amount && ' ', name]),
      ),
    unclear && !parts.length && h('p.uses', `The recipe doesn’t say which ingredients are for the ${unclear}.`),
    confirm &&
      h('button.link.no-print', { type: 'button', onclick: confirm }, parts.length ? 'Is this right?' : 'Choose them'),
    notes && h('p.uses.from-notes', h('b', 'From the notes: '), notes.length > 700 ? `${notes.slice(0, 700)}…` : notes),
    notes === null &&
      h(
        'p.uses',
        'The notes weren’t on the page this came from. ',
        recipe.source_url &&
          h('a', { href: recipe.source_url, rel: 'noopener noreferrer', target: '_blank' }, 'Look there'),
      ),
  ]
}

/** Asks which ingredients belong to "the sauce", and gives them that heading. Resolves to the changed recipe. */
function confirmGroup(recipe, name, guessed) {
  const chosen = new Set(guessed)
  const title = h('input', { value: name.charAt(0).toUpperCase() + name.slice(1) })
  const row = (ingredient, place) =>
    checkbox(ingredient.original, chosen.has(place), (on) => (on ? chosen.add(place) : chosen.delete(place)))
  const asked = dialog(
    `What goes into the ${name}?`,
    () => [
      h('p.soft', 'These get a heading of their own in the list, and the step shows their amounts.'),
      field('Heading', title),
      h('div', recipe.ingredients.map(row)),
    ],
    (close) =>
      h(
        'button.btn.main',
        {
          type: 'button',
          onclick: guard(async () => {
            const body = { section: title.value, lines: [...chosen] }
            const changed = await api(`/api/recipes/${recipe.id}/group`, 'POST', body)
            toast('Saved')
            close(changed)
          }),
        },
        'Save',
      ),
  )
  // The guess is often far down a long list
  document.querySelector('dialog[open] .body input:checked')?.closest('label').scrollIntoView({ block: 'center' })
  return asked
}

/** Where a recipe came from, as a link when there is one. */
function sourceLink(recipe) {
  const address = recipe.source_url && URL.canParse(recipe.source_url) ? new URL(recipe.source_url) : null
  const site = recipe.source_name || address?.hostname.replace(/^www\./, '')
  if (!address) return site
  return h('a', { href: recipe.source_url, rel: 'noopener noreferrer', target: '_blank' }, site)
}

/** One quiet line under the buttons: the source, who can see it, and when it was made. */
function summaryLine(recipe) {
  const site = sourceLink(recipe)
  const seenBy = { private: 'Only you can see this. ', members: 'Members only. ' }[recipe.visibility]
  return h(
    'p.soft.small',
    site && ['From ', site, '. '],
    seenBy,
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
  const facts = [
    ['Source', sourceLink(recipe)],
    ['Author', recipe.author],
    ['Published', date(recipe.published)],
    ['Updated there', site.updated !== recipe.published && date(site.updated)],
    ['Rated there', site.rating && `${site.rating}${votes}`],
    ['Category', list(site.category)],
    ['Cuisine', list(site.cuisine)],
    ['Their labels', list([...(site.keywords || []), ...(site.diet || [])].slice(0, 15))],
    ['How it’s cooked', site.method],
    ['Equipment', list(site.equipment)],
    ['Cost', site.cost],
    ['Difficulty', site.difficulty],
    ['Brought over from', site.from_app],
    ['First kept', date(/^\d{4}-\d\d-\d\d$/.test(site.added) && site.added)],
    ['Video', video],
    ['Photo by', site.photo_credit],
    ['Added', `${date(dayOf(recipe.created_at))}${recipe.owner ? `, by ${recipe.owner}` : ''}`],
    ['Last changed', recipe.updated_at !== recipe.created_at && date(dayOf(recipe.updated_at))],
  ]
  const row = ([label, value]) => value && h('div', h('dt', label), h('dd', value))
  return h('section.stack', h('h2', 'About this recipe'), h('dl.about', facts.map(row)))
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

  /* ingredients and method: redrawn when the servings or units change */

  const ingredientList = h('div')
  const stepList = h('ol.steps')
  const checkedLine = h('p.checked-line.no-print')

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

  /** One line of the checklist. */
  function ingredientRow(ingredient, index) {
    const { amount, text, hint } = showIngredient(ingredient, wanted / written, system)
    const check = (event) => (progress.set('ingredients', index, event.target.checked), drawChecked())
    return h(
      'label.ingredient',
      h('input.round', { type: 'checkbox', checked: progress.has('ingredients', index), onchange: check }),
      h('b.amount', amount),
      ' ',
      h('span', text, hint && h('span.soft', ` (${hint} for ${wanted})`)),
    )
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
        stepAmounts(step, recipe, wanted / written, system, member && reload),
      ),
    )
    function show() {
      row.classList.toggle('done', isDone())
      marker.setAttribute('aria-pressed', String(isDone()))
      marker.setAttribute('aria-label', `Step ${number} done`)
      fill(marker, isDone() ? icon('check') : String(number))
    }
    show()
    return row
  }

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
  }
  draw()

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
        menuItem('print', 'Print', () => setTimeout(print, 50)), // after the menu has closed
        menuItem('copy', 'Copy as text', () => copyText(asText())),
        recipe.can_edit && menuItem('link', 'Share a link', () => shareRecipe(recipe)),
        member && menuItem('copy', 'Make my own version', makeCopy),
        recipe.can_edit && [
          menuLink('edit', 'Edit', `/recipe/${recipe.id}/edit`),
          member && state.site.ai && menuItem('spark', 'Improve with AI', () => improve(recipe.id, reload)),
          member && menuItem('clock', 'Earlier versions', () => showVersions(recipe.id, reload)),
          menuItem('trash', 'Delete', remove, true),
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
          summaryLine(recipe),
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
          checkedLine,
          ingredientList,
        ),
        h(
          'div.stack.loose',
          h('section', { 'aria-label': 'Method' }, h('h2', 'Method'), stepList),
          recipe.notes && h('section.stack', h('h2', 'Notes'), h('p.pre', recipe.notes)),
          nutrition(recipe),
          recipe.tags.length > 0 &&
            h(
              'section.stack.no-print',
              h('h2', 'Tags'),
              tagGroups.map((tags) => tags.length > 0 && h('div.chips', tags.map(tagLink))),
            ),
          !token && h('section.stack.no-print', reviews(recipe)),
          about(recipe),
        ),
      ),
    ),
  )
}

/** Whether a tag comes from the ingredients, rather than saying what kind of dish it is. */
const isFood = (tag) => tag.kind === 'ingredient' || tag.kind === 'staple'

/** The label from the back of a package, with a line on where its numbers come from. */
function nutrition(recipe) {
  const known = recipe.facts
  if (!known) return null
  const missing = known.left_out.length > 0 && known.left_out.join(', ')
  if (!known.source) {
    const why = recipe.servings
      ? `Too many ingredients have no usable amount: ${missing}.`
      : 'Say how many servings the recipe makes, and it can be estimated from the ingredients.'
    return recipe.can_edit && h('section.stack.no-print', h('h2', 'Nutrition'), h('p.soft', `Not known. ${why}`))
  }
  const origin = {
    site: `As given by ${recipe.source_name || 'the site it came from'}.`,
    person: 'Entered by hand.',
    ai: 'Estimated by AI.',
    estimate: `Estimated from the ingredients with average values${missing ? `, without ${missing}` : ''}. Brands and cooking change the real numbers.`,
  }[known.source]
  return h(
    'section.stack',
    h('h2', 'Nutrition'),
    nutritionLabel(known, recipe),
    h('p.help', origin, known.source !== 'site' && ' Don’t rely on it for a medical diet.'),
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
    h('h2', 'Ratings and comments'),
    state.user && h('form.stack.tight', { onsubmit: save }, starRow, comment, h('div', h('button.btn', 'Save'))),
    others.map(review),
    !state.user && !others.length && h('p.soft', 'No ratings yet.'),
  ]
}
