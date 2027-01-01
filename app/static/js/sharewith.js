/** Sharing a collection: with people, with households, and with a secret link. See app/collecting.py for the rules. */
import { api, state } from './api.js'
import { fill, h, icon } from './dom.js'
import { plural } from './format.js'
import { checkbox, copyText, dialog, guard, menu, menuItem, select, toast } from './widgets.js'

const CAN = [
  ['', 'Can look'],
  ['1', 'Can add and take out recipes'],
]

/**
 * Opens the dialog in which somebody decides with whom their collection is shared. Everything is saved as it is changed.
 * @param {{id: number, name: string, visibility: string}} collection
 * @returns {Promise<boolean>} Whether anything was changed.
 */
export async function shareCollection(collection) {
  const address = `/api/collections/${collection.id}`
  const people = h('div')
  const linkBox = h('div.stack.tight')
  const notes = h('div.stack.tight')
  const adding = h('form.stack.tight')
  let changed = false

  const draw = async () => {
    const answer = await api(`${address}/shares`)
    drawPeople(answer.shares)
    drawLink(answer.token)
    drawNotes(answer)
    return answer
  }
  const change = (path, method, body) =>
    guard(async () => {
      await api(address + path, method, body)
      changed = true
      await draw()
    })

  /** Shows with whom it is shared, each with a menu to change that. */
  function drawPeople(shares) {
    fill(
      people,
      shares.map((share) =>
        h(
          'div.line.person',
          h('span.initial', share.kind === 'home' ? icon('people') : share.name[0].toUpperCase()),
          h(
            'span.grow',
            h('b', share.name),
            h(
              'span.help',
              `${share.kind === 'home' ? 'Everybody in this household. ' : ''}${share.can_edit ? CAN[1][1] : CAN[0][1]}`,
            ),
          ),
          menu(
            () => [
              share.can_edit
                ? menuItem('book', 'Only let them look', change(`/shares/${share.id}`, 'PATCH', { edit: false }))
                : menuItem('edit', 'Let them change it', change(`/shares/${share.id}`, 'PATCH', { edit: true })),
              menuItem('x', 'Stop sharing', change(`/shares/${share.id}`, 'DELETE'), true),
            ],
            { name: `Actions for ${share.name}` },
          ),
        ),
      ),
      !shares.length &&
        h(
          'p.soft',
          collection.visibility === 'public' ? 'Everyone on this site can see it already.' : 'Only you can see it now.',
        ),
    )
  }

  /** Shows the secret link with a button to copy it, or the button that makes one. */
  function drawLink(token) {
    const link = `${location.origin}/shared/c/${token}`
    fill(
      linkBox,
      h('h3', 'For people without an account'),
      token
        ? [
            h('input', { value: link, readonly: true, 'aria-label': 'Link' }),
            h(
              'div.row',
              h('button.btn', { type: 'button', onclick: () => copyText(link) }, icon('copy'), 'Copy link'),
              h(
                'button.btn.danger',
                { type: 'button', onclick: change('/link', 'POST', { on: false }) },
                'Switch off this link',
              ),
            ),
          ]
        : h(
            'div',
            h(
              'button.btn',
              { type: 'button', onclick: change('/link', 'POST', { on: true }) },
              icon('link'),
              'Create link',
            ),
          ),
      h('p.help', 'Anyone with the link can read your recipes in this collection, also private ones.'),
    )
  }

  /** Says what happens to private recipes in it: ours are passed on, those of others aren't. */
  function drawNotes({ passed_on: mine, held_back: others, shares }) {
    fill(
      notes,
      mine > 0 &&
        h(
          'p.help',
          `${plural(mine, 'recipe')} in it ${mine === 1 ? 'is' : 'are'} private. ${shares.length ? 'These people can read' : 'Whoever you share it with can read'} ${mine === 1 ? 'it' : 'them'} here, but not change ${mine === 1 ? 'it' : 'them'}.`,
        ),
      others > 0 &&
        h(
          'p.help',
          `${plural(others, 'recipe')} ${others === 1 ? 'is a private one' : 'are private ones'} that somebody else added. Only ${others === 1 ? 'that person' : 'those people'} can pass ${others === 1 ? 'it' : 'them'} on, so others don’t see ${others === 1 ? 'it' : 'them'} here.`,
        ),
    )
  }

  const first = await draw()
  const homes = first.homes
  const login = h('input', {
    autocapitalize: 'none',
    autocomplete: 'off',
    placeholder: 'User name or email',
    'aria-label': 'User name or email',
  })
  const found = h('div.stack.tight')
  let edit = false
  const share = (who, name) =>
    guard(async () => {
      await api(`${address}/shares`, 'POST', { ...who, edit })
      changed = true
      login.value = ''
      fill(found)
      toast(`Shared with ${name}`)
      await draw()
    })
  const shareButton = (who, name, iconName) =>
    h('button.btn', { type: 'button', onclick: share(who, name) }, icon(iconName), name)

  /** Looks somebody up, and then asks whether it is for them or for everybody in their home. */
  const find = guard(async (event) => {
    event.preventDefault()
    const typed = login.value
    const person = await api('/api/people/find', 'POST', { login: typed })
    fill(
      found,
      h('p', 'Share it with'),
      h(
        'div.row',
        shareButton({ login: typed }, person.name, 'user'),
        person.homes.map((home) => shareButton({ login: typed, household_id: home.id }, home.name, 'people')),
      ),
      h('p.help', 'Choose the person, or their household to share it with everybody in it.'),
    )
  })
  adding.addEventListener('submit', find)
  let home = ''
  fill(
    adding,
    h('div.row', h('div.grow', login), h('button.btn', 'Find')),
    found,
    homes.length > 0 &&
      h(
        'div.row',
        h(
          'div.grow',
          select(
            [
              ['', state.user.admin ? 'Or a household' : 'Or one of your households'],
              ...homes.map((one) => [one.id, one.name]),
            ],
            '',
            (value) => (home = value),
            { 'aria-label': 'Household' },
          ),
        ),
        h(
          'button.btn',
          {
            type: 'button',
            onclick: guard(async (event) => {
              if (!home) throw new Error('Choose a household first.')
              const name = homes.find((one) => one.id === Number(home)).name
              await share({ household_id: Number(home) }, name)(event)
            }),
          },
          'Share',
        ),
      ),
    checkbox('They can also add and take out recipes', false, (on) => (edit = on)),
  )

  await dialog(
    `Share “${collection.name}”`,
    () => [people, h('h3', 'Share with'), adding, notes, linkBox],
    (close) => h('button.btn.main', { type: 'button', onclick: () => close() }, 'Done'),
  )
  return changed
}
