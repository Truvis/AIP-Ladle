/** Signing in, creating an account, and setting up a new site. */
import { api, loadSession, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { go } from '../router.js'
import { field } from '../widgets.js'

/** A centred form. Problems are shown inside it, where the person is looking, rather than as a passing message. */
function card(title, intro, fields, button, send, extra) {
  const problem = h('div', { role: 'alert' })
  const submit = h('button.btn.main', button)
  const onsubmit = async (event) => {
    event.preventDefault()
    submit.disabled = true
    fill(problem)
    try {
      await send()
    } catch (error) {
      fill(problem, h('p.note.bad', error.message))
    } finally {
      submit.disabled = false
    }
  }
  return h(
    'div.sign-in',
    h(
      'form.stack',
      { onsubmit },
      h('div.mark', icon('ladle')),
      h('h1', title),
      intro && h('p.soft', intro),
      fields,
      problem,
      submit,
      extra,
    ),
  )
}

/**
 * /login, and shown in place of a page that needs an account.
 * Afterwards the person ends up where they were going.
 */
export async function signInPage(root) {
  // At /login itself there is nowhere to go back to. Anywhere else, the address bar already has the right page.
  const target = location.pathname === '/login' ? '/' : location.pathname + location.search
  const username = h('input', { name: 'username', autocomplete: 'username', autocapitalize: 'none', required: true })
  const password = h('input', { name: 'password', type: 'password', required: true })
  const name = h('input', { autocomplete: 'name' })
  let creating = false

  /** Shows the form, for signing in or for a new account. */
  function draw() {
    password.autocomplete = creating ? 'new-password' : 'current-password'
    const send = async () => {
      const values = { username: username.value, password: password.value, name: name.value }
      await api(creating ? '/api/register' : '/api/login', 'POST', values)
      await loadSession()
      go(target, { replace: true })
    }
    const title = creating ? 'Create an account' : 'Sign in'
    const other = creating ? 'I already have an account' : 'Create an account'
    fill(
      root,
      card(
        title,
        null,
        [
          creating && field('Your name', name),
          field(creating ? 'User name' : 'User name or email', username),
          field('Password', password, creating && 'At least 8 characters.'),
        ],
        creating ? 'Create account' : 'Sign in',
        send,
        [
          state.site.open_registration &&
            h('button.link', { type: 'button', onclick: () => ((creating = !creating), draw()) }, other),
          !creating &&
            (state.site.can_reset
              ? h('button.link', { type: 'button', onclick: forgot }, 'Forgot your password?')
              : h('p.help', 'Forgot your password? Ask the person who runs this site for a new one.')),
        ],
      ),
    )
  }

  /** Asks for a link to choose a new password with. The answer is the same whether or not the account exists. */
  function forgot() {
    const login = h('input', {
      value: username.value,
      autocomplete: 'username',
      autocapitalize: 'none',
      required: true,
    })
    const back = () => h('button.link', { type: 'button', onclick: draw }, 'Back to signing in')
    const send = async () => {
      await api('/api/forgot', 'POST', { login: login.value })
      const text =
        'If there is an account with that name and an email address, a link is on its way. It works for two hours. Look in your junk mail too.'
      fill(
        root,
        h(
          'div.sign-in',
          h('div.stack', h('div.mark', icon('mail')), h('h1', 'Check your email'), h('p', text), back()),
        ),
      )
    }
    const intro = 'You get a link by email with which you can choose a new one.'
    fill(root, card('Forgot your password?', intro, field('User name or email', login), 'Send the link', send, back()))
  }
  draw()
}

/** /join/:token and /reset/:token: a link that works once, to make an account or choose a new password. */
export async function linkPage(root, params, token) {
  const link = await api(`/api/links/${token}`)
  const joining = link.kind === 'invite'
  const name = h('input', { autocomplete: 'name' })
  const username = h('input', {
    autocomplete: 'username',
    autocapitalize: 'none',
    required: true,
    value: link.username,
  })
  const password = h('input', { type: 'password', autocomplete: 'new-password', required: true })
  const send = async () => {
    await api(`/api/links/${token}`, 'POST', { username: username.value, name: name.value, password: password.value })
    await loadSession()
    go('/', { replace: true })
  }
  username.readOnly = !joining
  fill(
    root,
    card(
      joining ? `Join ${state.site.site_name}` : 'Choose a new password',
      joining && link.email ? `For ${link.email}` : null,
      [
        joining && field('Your name', name),
        field('User name', username, joining && 'What you type to sign in. Letters and numbers, no spaces.'),
        field('Password', password, 'At least 8 characters.'),
      ],
      joining ? 'Create account' : 'Save and sign in',
      send,
    ),
  )
}

/** Shown on a brand-new site, whatever the address, until the first account exists. */
export async function setUpPage(root) {
  const name = h('input', { autocomplete: 'name' })
  const username = h('input', { autocomplete: 'username', autocapitalize: 'none', required: true })
  const password = h('input', { type: 'password', autocomplete: 'new-password', required: true })
  const send = async () => {
    await api('/api/setup', 'POST', { username: username.value, name: name.value, password: password.value })
    await loadSession()
    go('/', { replace: true })
  }
  const fields = [
    field('Your name', name),
    field('User name', username),
    field('Password', password, 'At least 8 characters.'),
  ]
  fill(
    root,
    card('Set up your recipe site', 'Create the first account. It will be the admin.', fields, 'Create account', send),
  )
}
