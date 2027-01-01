/**
 * The calendar: what was made and what is coming up, by month or by week.
 * On a phone the month shows dots, and pressing a day opens its week.
 */
import { MEALS, shopFor } from '../actions.js'
import { api, saved, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { addDays, capital, fromDay, relativeDay, showDay, startOfWeek, toDay, today } from '../format.js'
import {
  checkbox,
  dialog,
  field,
  guard,
  iconButton,
  picture,
  segmented,
  select,
  stepper,
  suggestBox,
  toast,
} from '../widgets.js'

/** Whether the screen is as narrow as a phone. The same limit as in app.css. */
const isPhone = () => matchMedia('(max-width: 760px)').matches

/**
 * /calendar
 *
 * `day` and `view` decide what is shown. After any change, load() fetches the entries again and draws, so what is on
 * screen is always what the server has.
 */
export default async function calendarPage(root, params) {
  const asked = params.get('day') || ''
  let day = /^\d{4}-\d\d-\d\d$/.test(asked) ? asked : today() // the day in view; decides which month or week is shown
  let view = params.get('view') || saved.get('calendar-view', isPhone() ? 'week' : 'month')
  if (view !== 'week') view = 'month'
  let entries = []
  let dragged = null
  let request = 0

  const title = h('h1')
  const board = h('div')

  /** First and last day on screen. A month is filled up to whole weeks. */
  function range() {
    if (view === 'week') return [startOfWeek(day), addDays(startOfWeek(day), 6)]
    const date = fromDay(day)
    const first = toDay(new Date(date.getFullYear(), date.getMonth(), 1))
    const last = toDay(new Date(date.getFullYear(), date.getMonth() + 1, 0))
    return [startOfWeek(first), addDays(startOfWeek(last), 6)]
  }

  const load = guard(async () => {
    const mine = ++request
    const [from, to] = range()
    const answer = await api(`/api/plan?from=${from}&to=${to}`)
    if (mine !== request || !params.isOpen()) return
    entries = answer.entries
    history.replaceState(history.state, '', `/calendar?${new URLSearchParams({ day, view })}`)
    draw()
  })

  /** Goes this many weeks or months ahead, or back with a number below zero. */
  function move(by) {
    if (view === 'week') day = addDays(day, 7 * by)
    else {
      const date = fromDay(day)
      day = toDay(new Date(date.getFullYear(), date.getMonth() + by, 1))
    }
    load()
  }
  const show = (nextView) => {
    view = nextView
    saved.set('calendar-view', view)
    load()
  }

  /* changing entries */

  const toggleMade = guard(async (entry) => {
    await api(`/api/plan/${entry.id}`, 'PATCH', { made: !entry.made })
    toast(entry.made ? 'Marked as not made' : 'Marked as made')
    load()
  })

  /** Attributes that let a meal be picked up. */
  const draggable = (entry) => ({
    draggable: 'true',
    ondragstart: (event) => {
      dragged = entry
      event.dataTransfer.effectAllowed = 'move'
      event.dataTransfer.setData('text/plain', entry.title)
    },
    ondragend: () => (dragged = null),
  })
  /** Attributes that let a meal be dropped on a day. */
  const dropTarget = (target) => ({
    ondragover: (event) => {
      if (!dragged) return
      event.preventDefault()
      event.currentTarget.classList.add('over')
    },
    ondragleave: (event) => event.currentTarget.classList.remove('over'),
    ondrop: guard(async (event) => {
      event.preventDefault()
      event.currentTarget.classList.remove('over')
      const entry = dragged
      dragged = null
      if (!entry || entry.day === target) return
      await api(`/api/plan/${entry.id}`, 'PATCH', { day: target })
      toast(`Moved to ${showDay(target)}`)
      load()
    }),
  })

  /**
   * Adds a meal to a day: one of the recipes, a general idea such as "chicken + rice", or anything typed ("Dinner at Mia's").
   * Pieces that are pressed are put together with a plus.
   */
  const addMeal = guard(async (target) => {
    let meal = 'dinner'
    let made = target < today()
    let recipe = null
    const pieces = []
    const ideas = await api('/api/plan/ideas')
    const picked = h('p.picked')
    const search = suggestBox({
      placeholder: 'Search your recipes, or type anything',
      label: 'What to eat',
      source: async (text) => {
        const { recipes } = await api(`/api/recipes?limit=6&q=${encodeURIComponent(text)}`)
        const known = [...ideas.recent, ...ideas.usual].filter((idea) =>
          idea.toLowerCase().includes(text.toLowerCase()),
        )
        return [...recipes.map((found) => ({ label: found.title, recipe: found })), ...known.slice(0, 4)]
      },
      onpick: (choice) => {
        if (choice.recipe) {
          recipe = choice.recipe
          pieces.length = 0
        } else setIdea(choice)
        show()
      },
    })
    const setIdea = (text) => {
      recipe = null
      pieces.splice(0, pieces.length, ...text.split(/\s*\+\s*/).filter(Boolean))
    }
    const buttons = []
    /** @param {() => void} press What pressing it changes. `isOn` tells whether it is part of the choice now. */
    const chipButton = (text, press, isOn) => {
      const button = h('button.chip', { type: 'button', onclick: () => (press(), show()) }, text)
      buttons.push([button, isOn])
      return button
    }
    const idea = (text) =>
      chipButton(
        text,
        () => setIdea(text),
        () => pieces.join(' + ').toLowerCase() === text.toLowerCase(),
      )
    const piece = (text) =>
      chipButton(
        text,
        () => {
          recipe = null
          if (pieces.includes(text)) pieces.splice(pieces.indexOf(text), 1)
          else pieces.push(text)
        },
        () => pieces.includes(text),
      )
    /** Shows what was chosen so far, and whether it can be saved. */
    function show() {
      const chosen = recipe ? recipe.title : pieces.join(' + ')
      fill(picked, chosen && h('span.chip', chosen))
      for (const [button, isOn] of buttons) button.setAttribute('aria-pressed', String(isOn()))
    }
    const body = [
      search,
      picked,
      h(
        'details.ideas',
        { open: true },
        h('summary', 'Ideas without a recipe'),
        h(
          'div.stack.tight',
          ideas.recent.length > 0 && [
            h('p.help', 'You had before'),
            h('div.chips', ideas.recent.slice(0, 8).map(idea)),
          ],
          h('p.help', 'Ready-made'),
          h('div.chips', ideas.usual.map(idea)),
          h('p.help', 'Or put one together'),
          Object.entries(ideas.parts).map(([name, foods]) =>
            h('div.idea-row', h('span.soft', name), h('div.chips', foods.map(piece))),
          ),
        ),
      ),
      segmented(MEALS, meal, (value) => (meal = value), 'Meal'),
      checkbox('Already made', made, (on) => (made = on)),
    ]
    show()
    const done = await dialog(
      showDay(target, { weekday: 'long', month: 'long', day: 'numeric' }),
      () => body,
      (close) =>
        h(
          'button.btn.main',
          {
            type: 'button',
            onclick: guard(async () => {
              const typed = search.input.value.trim()
              const title = typed || pieces.join(' + ') // what is still in the box was typed last
              if (!recipe && !title) throw new Error("Choose a recipe or an idea, or type what you're having.")
              const what =
                typed || !recipe ? { title } : { recipe_id: recipe.id, title: recipe.title, servings: recipe.servings }
              await api('/api/plan', 'POST', { entries: [{ day: target, meal, made, ...what }] })
              close(true)
            }),
          },
          'Add to calendar',
        ),
      { wide: true },
    )
    if (done) load()
  })

  /** Shows one entry, to change, move or remove it. */
  const openEntry = guard(async (entry) => {
    const changes = {
      day: entry.day,
      meal: entry.meal,
      note: entry.note,
      made: Boolean(entry.made),
      servings: entry.servings,
    }
    const title = h('input', { value: entry.title, oninput: (event) => (changes.title = event.target.value) })
    const matching = `/?${(entry.foods || []).map((food) => `with=${encodeURIComponent(food)}`).join('&')}`
    const recipeLink = `/recipe/${entry.recipe_id}${entry.servings ? `?servings=${entry.servings}` : ''}`
    const done = await dialog(
      entry.title,
      () => [
        entry.recipe_id && h('div', h('a.btn', { href: recipeLink }, icon('recipes'), 'Open recipe')),
        !entry.recipe_id && entry.title !== 'Private recipe' && field('What', title),
        entry.foods?.length > 0 &&
          h('div', h('a.btn', { href: matching }, icon('search'), `Recipes with ${entry.foods.join(' and ')}`)),
        h(
          'div.fields',
          field(
            'Date',
            h('input', { type: 'date', value: changes.day, onchange: (event) => (changes.day = event.target.value) }),
          ),
          field(
            'Meal',
            select(MEALS, changes.meal, (value) => (changes.meal = value)),
          ),
        ),
        entry.recipe_id &&
          entry.servings &&
          h(
            'div.row',
            'Servings',
            stepper(entry.servings, (value) => (changes.servings = value)),
          ),
        field('Note', h('input', { value: changes.note, oninput: (event) => (changes.note = event.target.value) })),
        checkbox('Made it', changes.made, (on) => (changes.made = on)),
        entry.by && h('p.help', `Added by ${entry.by}`),
      ],
      (close) => [
        h(
          'button.btn.danger',
          {
            type: 'button',
            onclick: guard(
              async () => (
                await api(`/api/plan/${entry.id}`, 'DELETE'),
                toast('Removed from the calendar'),
                close(true)
              ),
            ),
          },
          'Remove',
        ),
        h(
          'button.btn.main',
          {
            type: 'button',
            onclick: guard(async () => (await api(`/api/plan/${entry.id}`, 'PATCH', changes), close(true))),
          },
          'Save',
        ),
      ],
    )
    if (done) load()
  })

  /** Makes a shopping list for what is still to come this week, or in the week being looked at. */
  const shopForWeek = guard(async () => {
    const sunday = view === 'week' ? startOfWeek(day) : startOfWeek(today())
    const from = sunday < today() ? today() : sunday
    const answer = await api(`/api/plan?from=${from}&to=${addDays(sunday, 6)}`)
    const upcoming = answer.entries.filter((entry) => (entry.recipe_id || entry.foods?.length) && !entry.made)
    if (!upcoming.length) throw new Error('Nothing to shop for is planned for the rest of that week.')
    const recipes = await Promise.all(
      upcoming.map(async (entry) => {
        if (!entry.recipe_id) return { title: entry.title } // "chicken + rice"
        const recipe = await api(`/api/recipes/${entry.recipe_id}`)
        return {
          id: recipe.id,
          title: `${recipe.title} (${relativeDay(entry.day)})`,
          servings: recipe.servings,
          wanted: entry.servings,
        }
      }),
    )
    await shopFor(recipes)
  })

  /* drawing */

  /** Loads the days that are shown and draws them as a month or as a week. */
  function draw() {
    const [from, to] = range()
    const days = []
    for (let next = from; next <= to; next = addDays(next, 1)) days.push(next)
    const short = { month: 'short', day: 'numeric' }
    title.textContent =
      view === 'month'
        ? fromDay(day).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
        : `${showDay(from, short)} to ${showDay(to, short)}`
    fill(board, view === 'month' ? drawMonth(days) : drawWeek(days))
  }

  const mealsOn = (date) => entries.filter((entry) => entry.day === date)
  const addButton = (date) => iconButton('plus', `Add a meal on ${showDay(date)}`, () => addMeal(date), 'small')

  /** A month: a square for each day, with the titles in it. */
  function drawMonth(days) {
    const month = fromDay(day).getMonth()
    const meal = (entry) =>
      h(
        'button.meal',
        {
          type: 'button',
          class: entry.made ? 'made' : '',
          title: `${capital(entry.meal)}: ${entry.title}`,
          onclick: () => openEntry(entry),
          ...draggable(entry),
        },
        entry.made && icon('check'),
        h('span', entry.title),
      )
    const cell = (date) => {
      const outside = fromDay(date).getMonth() !== month
      const openWeek = () => {
        if (!isPhone()) return
        day = date
        viewSwitch.querySelector('[data-value=week]').click()
      }
      return h(
        'div.day',
        {
          class: `${outside ? 'outside' : ''} ${date === today() ? 'today' : ''}`,
          onclick: openWeek,
          ...dropTarget(date),
        },
        h('div.day-head', h('span.date', String(fromDay(date).getDate())), addButton(date)),
        mealsOn(date).map(meal),
        h(
          'div.dots',
          mealsOn(date).map((entry) => h('i', { class: entry.made ? 'made' : '' })),
        ),
      )
    }
    const weekday = (date) => h('div.weekday', showDay(date, { weekday: isPhone() ? 'narrow' : 'short' }))
    return h('div.month', days.slice(0, 7).map(weekday), days.map(cell))
  }

  /** A week: a column for each day, with pictures. */
  function drawWeek(days) {
    const meal = (entry) =>
      h(
        'article.week-meal',
        { class: entry.made ? 'made' : '', ...draggable(entry) },
        picture(entry),
        h(
          'div.grow',
          h('button.name', { type: 'button', onclick: () => openEntry(entry) }, entry.title),
          h('p.help', capital(entry.meal), entry.note && `. ${entry.note}`),
        ),
        h(
          'button.made-button',
          { type: 'button', 'aria-pressed': String(Boolean(entry.made)), onclick: () => toggleMade(entry) },
          icon('check'),
          entry.made ? 'Made' : 'Mark made',
        ),
      )
    const column = (date) =>
      h(
        'section.week-day',
        { class: `${date === today() ? 'today' : ''} ${date < today() ? 'past' : ''}`, ...dropTarget(date) },
        h(
          'div.day-head',
          h('div', h('b', showDay(date, { weekday: 'short' })), h('span.date', String(fromDay(date).getDate()))),
          addButton(date),
        ),
        mealsOn(date).map(meal),
        !mealsOn(date).length && h('p.help.nothing', date < today() ? 'Nothing recorded' : 'Nothing planned'),
      )
    return h('div.week', days.map(column))
  }

  const viewSwitch = segmented(
    [
      ['month', 'Month'],
      ['week', 'Week'],
    ],
    view,
    show,
    'View',
  )
  fill(
    root,
    h(
      'div.page-head',
      title,
      h(
        'div.row',
        h(
          'div.row.joined',
          iconButton('left', 'Earlier', () => move(-1)),
          h('button.btn.quiet', { type: 'button', onclick: () => ((day = today()), load()) }, 'Today'),
          iconButton('right', 'Later', () => move(1)),
        ),
        viewSwitch,
        h('button.btn', { type: 'button', onclick: shopForWeek }, icon('basket'), 'Shop for the week'),
      ),
    ),
    board,
    h(
      'p.help.foot',
      `Shared with everyone in ${state.site.household}. `,
      h('a', { href: '/settings' }, 'Show these meals in your phone’s calendar'),
    ),
  )
  await load()
}
