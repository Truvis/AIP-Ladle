/** Settings, People: accounts, invitations and households. For admins. */
import { api, state } from '../api.js'
import { h, icon } from '../dom.js'
import { dayOf, plural, relativeDay } from '../format.js'
import { reload } from '../router.js'
import { checkbox, copyText, dialog, field, guard, menu, menuItem, select, toast } from '../widgets.js'
import { layout, section } from './settings.js'

/** A dialog with a form and one button. `send` runs when it is pressed, and its answer is passed on. */
const form = (title, body, label, send) =>
  dialog(
    title,
    () => body,
    (close) => [
      h('button.btn', { type: 'button', onclick: () => close() }, 'Cancel'),
      h('button.btn.main', { type: 'button', onclick: guard(async () => close((await send()) || true)) }, label),
    ],
  )

/** Shows a link that works once, to pass on yourself. */
const showLink = (title, text, link) =>
  dialog(
    title,
    () => [h('p', text), h('input', { readonly: true, value: link, 'aria-label': 'Link' })],
    (close) =>
      h('button.btn.main', { type: 'button', onclick: () => (copyText(link), close()) }, icon('copy'), 'Copy link'),
  )

/** /settings/people */
export default async function peoplePage(root) {
  const { users, households, invites } = await api('/api/users')
  const homes = households.map((home) => [home.id, home.name])
  const nameBox = () => h('input', { autocomplete: 'off' })
  const emailBox = (value = '') => h('input', { type: 'email', autocomplete: 'off', value })

  const invite = guard(async () => {
    const email = emailBox()
    const home = select(homes, state.site.household_id ?? homes[0][0])
    let admin = false
    const help = state.site.mail
      ? 'They get a link by email. Leave this empty to only get the link, and pass it on yourself.'
      : 'You get a link to pass on. This site can’t send mail yet.'
    const answer = await form(
      'Invite somebody',
      [
        h('p.soft', 'They choose their own name and password. An invitation works for a week.'),
        field('Email', email, help),
        homes.length > 1 && field('Household', home),
        checkbox('Admin', false, (on) => (admin = on)),
      ],
      'Invite',
      () => api('/api/invites', 'POST', { email: email.value, household_id: Number(home.value), admin }),
    )
    if (!answer) return
    if (answer.mailed) toast(`Invitation sent to ${email.value}`)
    else await showLink('Invitation', 'Whoever opens this link can make one account. It works for a week.', answer.link)
    reload()
  })

  const add = guard(async () => {
    const [username, name, password, email] = [
      h('input', { autocapitalize: 'none', autocomplete: 'off' }),
      nameBox(),
      nameBox(),
      emailBox(),
    ]
    const home = select(homes, state.site.household_id)
    let admin = false
    const done = await form(
      'Add a person',
      [
        field('User name', username, 'What they type to sign in.'),
        field('Name', name),
        field('Email (optional)', email, 'For signing in, and for a new password when they forget theirs.'),
        field('Password', password, 'At least 8 characters. They can change it later.'),
        homes.length > 1 && field('Household', home),
        checkbox('Admin', false, (on) => (admin = on)),
      ],
      'Add person',
      () =>
        api('/api/users', 'POST', {
          username: username.value,
          name: name.value,
          email: email.value,
          password: password.value,
          household_id: Number(home.value),
          admin,
        }),
    )
    if (done) reload()
  })

  const edit = guard(async (user) => {
    const [name, username, email] = [
      h('input', { value: user.name }),
      h('input', { value: user.username, autocapitalize: 'none' }),
      emailBox(user.email),
    ]
    const inside = new Set(user.households)
    const values = { admin: Boolean(user.admin), active: Boolean(user.active) }
    const done = await form(
      user.name,
      [
        field('Name', name),
        field('User name', username, 'What they type to sign in.'),
        field('Email', email),
        homes.length > 1 &&
          h(
            'fieldset.field',
            h('legend.label', 'Households'),
            homes.map(([id, name]) =>
              checkbox(name, inside.has(id), (on) => (on ? inside.add(id) : inside.delete(id))),
            ),
          ),
        checkbox('Admin: can change settings, people and every recipe', values.admin, (on) => (values.admin = on)),
        checkbox('Can sign in', values.active, (on) => (values.active = on)),
      ],
      'Save',
      () =>
        api(`/api/users/${user.id}`, 'PATCH', {
          ...values,
          name: name.value,
          username: username.value,
          email: email.value,
          households: [...inside],
        }),
    )
    if (done) (toast('Saved'), reload())
  })

  const setPassword = guard(async (user) => {
    const password = nameBox()
    const done = await form(
      `New password for ${user.name}`,
      field('Password', password, 'At least 8 characters. They will be signed out everywhere.'),
      'Set password',
      () => api(`/api/users/${user.id}`, 'PATCH', { password: password.value }),
    )
    if (done) toast('Password set')
  })
  const resetLink = guard(async (user, send) => {
    const answer = await api(`/api/users/${user.id}/reset`, 'POST', { send })
    if (send) toast(`Sent to ${user.email}`)
    else
      await showLink(
        `New password for ${user.name}`,
        'With this link they can choose a new password. It works once, for three days.',
        answer.link,
      )
  })
  const signOut = guard(async (user) => {
    await api(`/api/users/${user.id}`, 'PATCH', { sign_out: true })
    toast(`${user.name} was signed out everywhere`)
    reload()
  })
  const remove = guard(async (user) => {
    const others = users.filter((other) => other.id !== user.id).map((other) => [other.id, other.name])
    const heir = select(others, state.user.id)
    const done = await form(
      `Delete ${user.name}'s account?`,
      [
        h('p', 'Their private recipes and lists are deleted. This can’t be undone, except from a backup.'),
        user.recipes > 0 && field('Recipes that others can see go to', heir),
      ],
      'Delete account',
      () => api(`/api/users/${user.id}`, 'DELETE', { to: Number(heir.value) }),
    )
    if (done) (toast('Account deleted'), reload())
  })

  const actions = (user) => () => [
    menuItem('edit', 'Change', () => edit(user)),
    menuItem('lock', 'Set a password', () => setPassword(user)),
    menuItem('link', 'Link for a new password', () => resetLink(user, false)),
    user.email && state.site.mail && menuItem('mail', 'Mail them that link', () => resetLink(user, true)),
    user.devices > 0 && menuItem('x', 'Sign out everywhere', () => signOut(user)),
    user.id !== state.user.id && menuItem('trash', 'Delete account', () => remove(user), true),
  ]
  const row = (user) => {
    const facts = [
      homes.length > 1 &&
        homes
          .filter(([id]) => user.households.includes(id))
          .map(([, name]) => name)
          .join(', '),
      plural(user.recipes, 'recipe'),
      user.last_seen && `Last here ${relativeDay(dayOf(user.last_seen))}`,
    ]
    return h(
      'div.line.person',
      { class: user.active ? '' : 'off' },
      h('span.initial', user.name[0].toUpperCase()),
      h(
        'span.grow',
        h(
          'span.row.tight',
          h('b', user.name),
          user.admin ? h('span.chip.plain', 'Admin') : null,
          !user.active && h('span.chip.plain', 'Can’t sign in'),
        ),
        h('span.help', [user.username, user.email].filter(Boolean).join(', ')),
        h('span.help', facts.filter(Boolean).join('. ')),
      ),
      menu(actions(user), { name: `Actions for ${user.name}` }),
    )
  }

  const inviteRow = (one) =>
    h(
      'div.line',
      h(
        'span.grow',
        h('b', one.email || 'Link without an address'),
        h('span.help', `Works until ${new Date(one.expires_at * 1000).toLocaleDateString()}`),
      ),
      h(
        'button.link.bad',
        {
          type: 'button',
          onclick: guard(async () => (await api(`/api/invites/${one.id}`, 'DELETE'), reload())),
        },
        'Take back',
      ),
    )

  const household = guard(async (home) => {
    const name = h('input', { value: home?.name || '' })
    const done = await form(
      home ? 'Rename household' : 'New household',
      field('Name', name),
      home ? 'Save' : 'Create household',
      () =>
        api(home ? `/api/households/${home.id}` : '/api/households', home ? 'PATCH' : 'POST', {
          name: name.value,
          join: false,
        }),
    )
    if (done) reload()
  })
  const removeHousehold = guard(async (home) => {
    const text = 'Its calendar, shopping lists and pantry are deleted too.'
    if (
      !(await form(`Delete ${home.name}?`, h('p', text), 'Delete', () => api(`/api/households/${home.id}`, 'DELETE')))
    )
      return
    reload()
  })

  layout(
    root,
    '/settings/people',
    h(
      'section.stack',
      h(
        'div.row.between',
        h('h2', 'People'),
        h(
          'div.row',
          h('button.btn', { type: 'button', onclick: add }, icon('plus'), 'Add a person'),
          h('button.btn.main', { type: 'button', onclick: invite }, icon('mail'), 'Invite'),
        ),
      ),
      h('div', users.map(row)),
    ),
    invites.length > 0 && section('Invitations', 'Not used yet.', h('div', invites.map(inviteRow))),
    section(
      'Households',
      'The people in a household share a calendar, shopping lists and a pantry. They can also manage their own households.',
      h(
        'div',
        households.map((home) =>
          h(
            'div.line',
            h('span.grow', h('b', home.name), h('span.help', plural(home.people, 'person', 'people'))),
            menu(
              () => [
                menuItem('edit', 'Rename', () => household(home)),
                !home.people && households.length > 1 && menuItem('trash', 'Delete', () => removeHousehold(home), true),
              ],
              { name: `Actions for ${home.name}` },
            ),
          ),
        ),
      ),
      h('div', h('button.btn', { type: 'button', onclick: () => household() }, 'New household')),
    ),
  )
}
