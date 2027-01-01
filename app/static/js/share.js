/** Taking recipes and lists out of the site: as a file, or by email. Each opens a dialog. */
import { api, sharedAddress, state } from './api.js'
import { h } from './dom.js'
import { plural } from './format.js'
import { go } from './router.js'
import { checkbox, completing, dialog, field, guard, segmented, toast } from './widgets.js'

/** What a recipe can be downloaded as: the name the server knows, what it is called, and what it is good for. */
const FORMATS = [
  ['pdf', 'PDF', 'To print or send. Looks the same everywhere.'],
  ['docx', 'Word', 'To change it in Word, Google Docs or Pages.'],
  ['html', 'Web page', 'One file that opens in any browser.'],
  ['txt', 'Text', 'Just the words.'],
  ['md', 'Markdown', 'For notes apps such as Obsidian.'],
  ['json', 'Recipe data', 'For other recipe apps, such as Mealie or Tandoor.'],
]

/** Saves a file that a request answered with. */
async function save(path, body) {
  const options = { method: body ? 'POST' : 'GET', headers: { 'X-Ladle': '1', 'Content-Type': 'application/json' } }
  if (body) options.body = JSON.stringify(body)
  const response = await fetch(path, options).catch(() => null)
  if (!response) throw new Error("Can't reach the server. Check your connection.")
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).error || 'The file couldn’t be made.')
  const said = response.headers.get('content-disposition') || ''
  const name = decodeURIComponent(said.match(/filename\*=UTF-8''([^;]+)/)?.[1] || 'recipe')
  const address = URL.createObjectURL(await response.blob())
  h('a', { href: address, download: name }).click()
  setTimeout(() => URL.revokeObjectURL(address), 60_000)
}

/**
 * Asks for a format, and downloads recipes in it.
 * @param {string} title Of the dialog.
 * @param {{ids?: number[], collection?: number, all?: boolean, title?: string}} what Which recipes. With a title, they
 *   become one document with that on the cover.
 * @param {{servings?: number, one?: boolean, token?: string}} [options] `one`: a single recipe, which visitors can
 *   download too. `servings`: for how many the amounts should be. `token`: of a recipe opened with a secret link.
 */
export function download(title, what, { servings, one, token } = {}) {
  let format = 'pdf'
  let pictures = true
  const name = h('input', { value: what.title || '' })
  const choice = ([value, label, help]) =>
    h(
      'label.choice',
      h('input', {
        type: 'radio',
        name: 'format',
        value,
        checked: value === format,
        onchange: () => (format = value),
      }),
      h('span.grow', h('b', label), h('span.help', help)),
    )
  return dialog(
    title,
    () => [
      h('div.choices', { role: 'radiogroup', 'aria-label': 'Format' }, FORMATS.map(choice)),
      !one && field('Title on the cover', name),
      checkbox('With pictures', true, (on) => (pictures = on)),
    ],
    (close) => [
      h('button.btn', { type: 'button', onclick: () => close() }, 'Cancel'),
      h(
        'button.btn.main',
        {
          type: 'button',
          onclick: guard(async (event) => {
            const button = event.currentTarget
            button.disabled = true // a book with many pictures takes a moment
            try {
              if (one) {
                const wanted = new URLSearchParams({ format, pictures: pictures ? '1' : '0' })
                if (servings) wanted.set('servings', servings)
                await save(`${token ? sharedAddress(token) : `/api/recipes/${what.ids[0]}`}/document?${wanted}`)
              } else await save('/api/documents', { ...what, title: name.value, format, pictures })
              close(true)
            } finally {
              button.disabled = false
            }
          }),
        },
        'Download',
      ),
    ],
  )
}

/** Suggests addresses while typing: people in the household, and whom this person mailed before. */
async function addressBox() {
  const { people } = await api('/api/mail/people')
  const input = h('input', { inputmode: 'email', autocapitalize: 'none', placeholder: 'sam@example.com' })
  return completing(input, async (line) => {
    const typed = line.slice(line.lastIndexOf(',') + 1).trim()
    const written = input.value.toLowerCase()
    const fits = (address) => address.toLowerCase().includes(typed.toLowerCase()) && !written.includes(`${address},`)
    return { typed, names: typed ? people.filter(fits).slice(0, 6) : [] }
  })
}

/** Shown when no mail server is set up yet. */
const notSetUp = () =>
  dialog(
    'Email',
    () =>
      h(
        'p',
        state.user.admin
          ? 'Tell this site which mail server to use first.'
          : 'This site can’t send mail yet. Ask an admin to set it up.',
      ),
    (close) =>
      state.user.admin &&
      h('button.btn.main', { type: 'button', onclick: () => (close(), go('/settings/site#mail')) }, 'Set up email'),
  )

/** The dialog for both kinds of mail. `send` gets what was filled in. */
async function mail(title, extra, send) {
  if (!state.site.mail) return notSetUp()
  const to = await addressBox()
  const message = h('textarea', { rows: 3, placeholder: 'Optional' })
  return dialog(
    title,
    () => [field('To', to, 'Several people? Put a comma between them.'), field('Message', message), extra],
    (close) => [
      h('button.btn', { type: 'button', onclick: () => close() }, 'Cancel'),
      h(
        'button.btn.main',
        {
          type: 'button',
          onclick: guard(async (event) => {
            const button = event.currentTarget
            button.disabled = true
            try {
              const { sent, refused } = await send({ to: to.input.value, message: message.value })
              close(true)
              toast(
                refused.length
                  ? `Sent, but ${refused.join(', ')} was refused`
                  : `Sent to ${plural(sent, 'person', 'people')}`,
              )
            } finally {
              button.disabled = false
            }
          }),
        },
        'Send',
      ),
    ],
  )
}

/**
 * Mails recipes. They are in the message itself, and as a file if that is wanted.
 * @param {number[]} ids
 * @param {{title?: string, servings?: number}} [options]
 */
export function emailRecipes(ids, { title, servings } = {}) {
  let attach = 'pdf'
  const kinds = [
    ['pdf', 'PDF'],
    ['docx', 'Word'],
    ['', 'Nothing'],
  ]
  const extra = h(
    'div.field',
    h('span.label', 'Attach'),
    segmented(kinds, attach, (value) => (attach = value), 'Attach'),
    h('span.help', 'The recipe is in the message too.'),
  )
  return mail(title ? `Email “${title}”` : `Email ${plural(ids.length, 'recipe')}`, extra, (values) =>
    api('/api/recipes/email', 'POST', { ids, attach, servings, ...values }),
  )
}

/** Mails what is still to buy on a shopping list. */
export const emailList = (list) =>
  mail(`Email “${list.name}”`, h('p.help', 'Everything that isn’t checked off yet.'), (values) =>
    api(`/api/lists/${list.id}/email`, 'POST', values),
  )
