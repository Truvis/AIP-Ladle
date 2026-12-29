/**
 * Households: which one you are in now, and the page where you start one and add people to it.
 * What a household is stands in app/households.py.
 */
import { api, loadSession, state } from '../api.js'
import { h, icon } from '../dom.js'
import { plural } from '../format.js'
import { go, reload } from '../router.js'
import { confirmAction, dialog, field, guard, menu, menuItem, menuLink, toast } from '../widgets.js'
import { layout, section } from './settings.js'

/** Goes to another household. The calendar, the shopping lists and the pantry are then those of that one. */
const switchTo = guard(async (home) => {
  await api('/api/households/here', 'PUT', { id: home.id })
  await loadSession()
  toast(`You’re in ${home.name} now`)
  if (/^\/shopping\/\d/.test(location.pathname))
    go('/shopping') // a list of the other household
  else reload()
})

/**
 * The button in the menus with the household you are in, to go to another one. Nothing for people who have only one.
 * @param {string} style Class names for the button.
 */
export function householdSwitch(style) {
  const { households = [], household_id: here, household } = state.site
  if (!state.user || households.length < 2) return null
  return menu(
    () => [
      ...households.map((home) =>
        home.id === here
          ? h('span.menu-now', { 'aria-current': 'true' }, icon('check'), home.name)
          : menuItem('people', home.name, () => switchTo(home)),
      ),
      menuLink('edit', 'Manage households', '/settings/households'),
    ],
    { label: [icon('people'), h('span', household), icon('chevron')], class: style },
  )
}

/** Asks for a name. Resolves to true once `send` has saved it. */
function askName(title, name, label, send) {
  const input = h('input', { value: name, maxlength: 60 })
  return dialog(
    title,
    () => field('Name', input),
    (close) => [
      h('button.btn', { type: 'button', onclick: () => close() }, 'Cancel'),
      h(
        'button.btn.main',
        { type: 'button', onclick: guard(async () => (await send(input.value), close(true))) },
        label,
      ),
    ],
  )
}

/** Reads everything again after a change: the menus show the names too. */
const refresh = async () => (await loadSession(), reload())

/** One household: its people, and what this person may do with it. */
function householdSection(home, here, isOnly) {
  const address = `/api/households/${home.id}`
  const isHere = home.id === here
  const change = (question, path, method, body) =>
    guard(async () => {
      if (question && !(await confirmAction(...question))) return
      await api(address + path, method, body)
      await refresh()
    })

  const personRow = (person) => {
    const isMe = person.id === state.user.id
    const path = `/people/${person.id}`
    const removal = [
      `Take ${person.name} out of ${home.name}?`,
      'They no longer see its recipes, calendar, lists and pantry. Recipes they added for it stay.',
      'Take out',
    ]
    return h(
      'div.line.person',
      h('span.initial', person.name[0].toUpperCase()),
      h('span.grow', h('b', isMe ? `${person.name} (you)` : person.name), person.manager && h('span.help', 'Manager')),
      home.manager &&
        !isMe &&
        menu(
          () => [
            person.manager
              ? menuItem('user', 'No longer a manager', change(null, path, 'PATCH', { manager: false }))
              : menuItem('user', 'Make a manager', change(null, path, 'PATCH', { manager: true })),
            menuItem('x', 'Take out of the household', change(removal, path, 'DELETE'), true),
          ],
          { name: `Actions for ${person.name}` },
        ),
    )
  }

  const login = h('input', {
    autocapitalize: 'none',
    autocomplete: 'off',
    'aria-label': `Add somebody to ${home.name}`,
  })
  login.placeholder = 'User name or email'
  const add = guard(async (event) => {
    event.preventDefault()
    const { name } = await api(`${address}/people`, 'POST', { login: login.value })
    toast(`${name} is in ${home.name} now`)
    await refresh()
  })

  const leaving = [
    `Leave ${home.name}?`,
    'You no longer see its recipes, calendar, lists and pantry. Recipes you added for it stay there.',
    'Leave',
  ]
  const deleting = [
    `Delete ${home.name}?`,
    'Its calendar, shopping lists and pantry are deleted. Its recipes stay with you, as private ones.',
    'Delete',
  ]
  const isAlone = home.people.length === 1
  const actions = [
    !isHere && h('button.btn', { type: 'button', onclick: () => switchTo(home) }, 'Switch to it'),
    h('a.btn', { href: `/?household=${home.id}` }, icon('recipes'), 'Its recipes'),
    menu(
      () => [
        home.manager &&
          menuItem(
            'edit',
            'Rename',
            guard(async () => {
              const send = (name) => api(address, 'PATCH', { name })
              if (await askName('Rename household', home.name, 'Save', send)) await refresh()
            }),
          ),
        !isAlone && !isOnly && menuItem('x', 'Leave', change(leaving, `/people/${state.user.id}`, 'DELETE'), true),
        isAlone && !isOnly && menuItem('trash', 'Delete', change(deleting, '', 'DELETE'), true),
      ],
      { name: `Actions for ${home.name}` },
    ),
  ]
  return section(
    home.name,
    [
      isHere && 'You are here now.',
      home.recipes > 0 && `${plural(home.recipes, 'recipe')} that only this household sees.`,
    ]
      .filter(Boolean)
      .join(' '),
    h('div', home.people.map(personRow)),
    home.manager && h('form.row', { onsubmit: add }, h('div.grow', login), h('button.btn', 'Add')),
    h('div.row', actions),
  )
}

/** /settings/households */
export default async function householdsPage(root) {
  const { here, households } = await api('/api/households')
  const start = guard(async () => {
    const send = (name) => api('/api/households', 'POST', { name })
    if (await askName('New household', '', 'Create household', send)) await refresh()
  })
  layout(
    root,
    '/settings/households',
    h(
      'section.stack',
      h(
        'div.row.between',
        h('h2', 'Your households'),
        h('button.btn', { type: 'button', onclick: start }, icon('plus'), 'New household'),
      ),
      h(
        'p.soft',
        'The people in a household share a calendar, shopping lists and a pantry, and can have recipes that only they see.',
      ),
    ),
    households.map((home) => householdSection(home, here, households.length < 2)),
  )
}
