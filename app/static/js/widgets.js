/**
 * Reusable controls: messages, dialogs, menus, switches and text boxes with suggestions.
 * None of them know anything about recipes, apart from the pictures at the end.
 */
import { api } from './api.js'
import { append, fill, h, icon } from './dom.js'

/* ---------------------------------------------------------------- messages */

/**
 * Shows a short message at the bottom of the screen.
 * @param {string} message
 * @param {{label: string, run: Function, stay?: number}} [action] A button inside the message, such as "Open list".
 */
export function toast(message, action) {
  const box = h('div.toast', h('span', message))
  if (action?.label) {
    box.append(h('button.link', { type: 'button', onclick: () => (box.remove(), action.run()) }, action.label))
  }
  document.getElementById('toasts').append(box)
  setTimeout(() => box.remove(), action?.stay ?? (action ? 9000 : 5000))
}

/**
 * Wraps a function so that, if it fails, the person sees why instead of nothing happening.
 * Use it for every click handler that talks to the server.
 */
export const guard =
  (action) =>
  async (...args) => {
    try {
      return await action(...args)
    } catch (error) {
      toast(error.message || 'Something went wrong.')
    }
  }

/** Copies text. Over plain http browsers don't allow that, so the text is shown for copying by hand. */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    toast('Copied')
  } catch {
    const box = h('textarea', { readonly: true, value: text, 'aria-label': 'Text to copy' })
    setTimeout(() => box.select(), 50)
    dialog('Copy this', () => box)
  }
}

/* ----------------------------------------------------------------- dialogs */

/**
 * Opens a dialog and waits for it to close. On a phone it slides up from the bottom.
 *
 * @param {string} title
 * @param {(close: Function) => any} body    Builds the contents.
 * @param {(close: Function) => any} [footer] Builds the buttons.
 * @param {{wide?: boolean}} [options]
 * @returns {Promise<any>} Whatever was passed to close(). undefined when it was dismissed.
 */
export function dialog(title, body, footer, { wide = false } = {}) {
  return new Promise((resolve) => {
    let answer
    const close = (value) => {
      answer = value
      box.close()
    }
    const box = h(
      'dialog',
      { class: wide ? 'wide' : '', 'aria-label': title },
      h(
        'header',
        h('h2', title),
        iconButton('x', 'Close', () => close()),
      ),
      h('div.body', body(close)),
      footer && h('footer', footer(close)),
    )
    box.addEventListener('close', () => {
      box.remove()
      resolve(answer)
    })
    // A press on the dimmed area outside the box closes it. It has to start there too, so that selecting
    // text and letting go outside the box doesn't throw away what was typed.
    let startedOutside = false
    box.addEventListener('pointerdown', (event) => {
      startedOutside = event.target === box && isOutside(event, box)
    })
    box.addEventListener('click', (event) => {
      if (startedOutside && event.target === box && isOutside(event, box)) close()
    })
    document.body.append(box)
    box.showModal()
  })
}

/** Whether a click was outside an element. The dimmed area around a dialog counts as the dialog itself otherwise. */
function isOutside(event, element) {
  const area = element.getBoundingClientRect()
  const { clientX: x, clientY: y } = event
  return y < area.top || y > area.bottom || x < area.left || x > area.right
}

/** Asks a yes or no question. Resolves to true only when the action button is pressed. */
export const confirmAction = (title, text, actionLabel, isDangerous = true) =>
  dialog(
    title,
    () => h('p', text),
    (close) => [
      h('button.btn', { type: 'button', onclick: () => close(false) }, 'Cancel'),
      h(
        'button.btn',
        { type: 'button', class: isDangerous ? 'danger' : 'main', onclick: () => close(true) },
        actionLabel,
      ),
    ],
  )

/**
 * Shows a link that works once, to pass on by hand.
 * @param {string} title
 * @param {string} text
 * @param {string} link Complete, or only the part after the address of this site.
 */
export const showLink = (title, text, link) => {
  const whole = link.startsWith('/') ? location.origin + link : link
  return dialog(
    title,
    () => [h('p', text), h('input', { readonly: true, value: whole, 'aria-label': 'Link' })],
    (close) =>
      h('button.btn.main', { type: 'button', onclick: () => (copyText(whole), close()) }, icon('copy'), 'Copy link'),
  )
}

/* ------------------------------------------------------------ simple inputs */

/** A label above an input, with an optional line of help. */
export const field = (label, input, help) =>
  h('label.field', h('span.label', label), input, help && h('span.help', help))

/** A drop-down list. `options` is a list of [value, text]. */
export const select = (options, value, onchange, attributes = {}) =>
  h(
    'select',
    { ...attributes, onchange: (event) => onchange?.(event.target.value) },
    options.map(([key, text]) => h('option', { value: key, selected: String(key) === String(value) }, text)),
  )

/** A small round-cornered button showing only an icon. The label is read out and shown on hover. */
export const iconButton = (name, label, onclick, extra = '') =>
  h('button.btn.quiet.square', { type: 'button', class: extra, 'aria-label': label, title: label, onclick }, icon(name))

/** Two to four choices side by side, one of them chosen. `options` is a list of [value, text]. */
export function segmented(options, value, onchange, label) {
  const box = h('div.segmented', { role: 'group', 'aria-label': label })
  const press = (chosen) => {
    for (const button of box.children) button.setAttribute('aria-pressed', String(button.dataset.value === chosen))
  }
  append(
    box,
    options.map(([key, text]) =>
      h('button', { type: 'button', 'data-value': key, onclick: () => (press(key), onchange(key)) }, text),
    ),
  )
  press(value)
  return box
}

/** An on/off switch with a title and a line of explanation. */
export const toggle = (title, help, on, onchange) =>
  h(
    'label.toggle',
    h('span.grow', h('b', title), help && h('span.help', help)),
    h('input.switch', {
      type: 'checkbox',
      role: 'switch',
      checked: on,
      onchange: (event) => onchange(event.target.checked),
    }),
  )

/** A tick box with a label. */
export const checkbox = (label, on, onchange) =>
  h(
    'label.check',
    h('input', { type: 'checkbox', checked: on, onchange: (event) => onchange(event.target.checked) }),
    label,
  )

/**
 * A number with − and + buttons. Steps in whole numbers; below 1 it halves, so 1 becomes ½ batch.
 * Typing a number directly works too.
 */
export function stepper(value, onchange, label = 'Servings') {
  const input = h('input', {
    inputmode: 'decimal',
    value: String(value),
    'aria-label': label,
    onchange: () => set(parseFloat(input.value.replace(',', '.'))),
  })
  /** Changes the number, and tells whoever uses it. What isn't a number is ignored. */
  function set(next) {
    if (!(next > 0)) next = value // not a number, or zero: go back to what it was
    value = Math.min(999, Math.max(0.01, Math.round(next * 100) / 100))
    input.value = value
    onchange(value)
  }
  const less = () => set(value > 1 ? Math.ceil(value) - 1 : value / 2)
  const more = () => set(value < 1 ? value * 2 : Math.floor(value) + 1)
  const name = label.toLowerCase()
  return h(
    'div.stepper',
    h('button', { type: 'button', 'aria-label': `Fewer ${name}`, onclick: less }, '−'),
    input,
    h('button', { type: 'button', 'aria-label': `More ${name}`, onclick: more }, '+'),
  )
}

/* ------------------------------------------------------------------- menus */

/**
 * A button that opens a small panel next to it. Closes on Escape or a click elsewhere.
 *
 * @param {any} label What the button shows.
 * @param {(close: Function) => any} build Builds the panel. Called each time it opens, so it is never out of date.
 * @param {{class?: string, menu?: boolean, name?: string}} [options] `menu` closes it after any choice.
 * @returns {HTMLElement} With a `button` property, for changing the label later.
 */
export function popover(label, build, options = {}) {
  const panel = h('div.panel', { hidden: true })
  const button = h(
    'button.btn',
    {
      type: 'button',
      class: options.class,
      'aria-expanded': 'false',
      'aria-label': options.name,
      title: options.name,
      onclick: () => show(panel.hidden),
    },
    label,
  )
  const box = h('div.popover', button, panel)
  const close = () => show(false)
  // Checked against the path of the click: the thing pressed may already have been redrawn and removed.
  const onOutside = (event) => !event.composedPath().includes(box) && close()
  const onEscape = (event) => {
    if (event.key !== 'Escape') return
    close()
    button.focus()
  }

  /** Opens or closes the menu. A click anywhere else, or Escape, closes it again. */
  function show(open) {
    panel.hidden = !open
    button.setAttribute('aria-expanded', String(open))
    const change = open ? 'addEventListener' : 'removeEventListener'
    document[change]('click', onOutside)
    document[change]('keydown', onEscape)
    if (!open) return
    fill(panel, build(close))
    keepOnScreen()
    panel.querySelector('input, button, a, select')?.focus({ preventScroll: true })
  }

  /** Opens to the left or upwards when there isn't room. */
  function keepOnScreen() {
    panel.classList.remove('to-left', 'upwards')
    const area = panel.getBoundingClientRect()
    if (area.right > document.documentElement.clientWidth - 8) panel.classList.add('to-left')
    if (area.bottom > innerHeight - 8 && area.height < button.getBoundingClientRect().top)
      panel.classList.add('upwards')
  }

  if (options.menu) panel.addEventListener('click', close)
  box.button = button
  return box
}

/** A list of actions behind a "more" button. `items` returns the entries; empty ones are skipped. */
export const menu = (items, options = {}) =>
  popover(options.label ?? icon('dots'), () => h('div.menu', items()), {
    menu: true,
    name: options.label ? undefined : options.name || 'More',
    class: options.class ?? 'square',
  })

/** One entry in a menu. */
export const menuItem = (iconName, text, onclick, danger = false) =>
  h('button', { type: 'button', class: danger ? 'danger' : '', onclick }, icon(iconName), text)

/** A menu entry that opens a page. */
export const menuLink = (iconName, text, href) => h('a', { href }, icon(iconName), text)

/* ------------------------------------------------------ suggestions and tags */

/**
 * A text box that suggests names while typing.
 *
 * @param {object} options
 * @param {string} options.placeholder
 * @param {string} [options.label] Read out by screen readers. Defaults to the placeholder.
 * @param {'tag'|'ingredient'|'food'} [options.kind] What the server should suggest.
 * @param {(text: string) => Promise<Array>} [options.source] Use this instead of the server's names. Entries may be
 *   text or {label, ...}.
 * @param {(choice: any) => void} options.onpick Called with the chosen suggestion, or the typed text.
 * @param {boolean} [options.free] Whether typed text that matches nothing is accepted. Defaults to true.
 * @returns {HTMLElement} With an `input` property.
 */
export function suggestBox({ placeholder, label, kind = 'tag', source, onpick, free = true }) {
  let suggestions = []
  let highlighted = -1
  let request = 0 // answers to an older request are ignored, because typing has moved on

  const list = h('ul', { hidden: true, role: 'listbox' })
  const input = h('input', {
    type: 'text',
    placeholder,
    'aria-label': label || placeholder,
    autocomplete: 'off',
    enterkeyhint: 'done',
    role: 'combobox',
    'aria-expanded': 'false',
    oninput: lookUp,
    onkeydown: onKey,
    onblur: () => setTimeout(() => show([]), 180), // after a click on a suggestion has been handled
  })

  const fromServer = async (text) => {
    const answer = await api(`/api/suggest?for=${kind}&q=${encodeURIComponent(text)}`)
    return answer.names
  }

  /** Asks for suggestions. Only the answer to the latest question counts, since answers can overtake each other. */
  async function lookUp() {
    const text = input.value.trim()
    const mine = ++request
    if (!text) return show([])
    await new Promise((resolve) => setTimeout(resolve, 110)) // wait for a pause in typing
    if (mine !== request) return
    const found = await (source || fromServer)(text).catch(() => [])
    if (mine === request && document.activeElement === input) show(found)
  }

  /** Shows suggestions, or nothing for an empty list. */
  function show(items) {
    suggestions = items
    highlighted = -1
    list.hidden = !items.length
    input.setAttribute('aria-expanded', String(items.length > 0))
    fill(
      list,
      items.map((item) => {
        // mousedown rather than click, because the box loses focus and closes the list before a click arrives
        const choose = (event) => (event.preventDefault(), pick(item))
        return h('li', { role: 'option', onmousedown: choose }, item.label ?? item)
      }),
    )
  }

  /** The arrow keys go through the suggestions, Enter takes one, and Escape closes them. */
  function onKey(event) {
    const text = input.value.trim()
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const next = highlighted + (event.key === 'ArrowDown' ? 1 : -1)
      highlighted = Math.max(-1, Math.min(suggestions.length - 1, next))
      for (const [index, row] of [...list.children].entries())
        row.setAttribute('aria-selected', String(index === highlighted))
      list.children[highlighted]?.scrollIntoView({ block: 'nearest' })
    } else if (event.key === 'Enter' || (event.key === ',' && free)) {
      event.preventDefault()
      if (highlighted >= 0) pick(suggestions[highlighted])
      else if (free && text) pick(text)
      else if (suggestions[0]) pick(suggestions[0])
    } else if (event.key === 'Escape' && !list.hidden) {
      event.preventDefault() // close the list, not the dialog around it
      event.stopPropagation()
      show([])
    }
  }

  /** Takes a suggestion and empties the box for the next one. */
  function pick(item) {
    request++
    input.value = ''
    show([])
    onpick(item)
  }

  const box = h('div.suggest', input, list)
  box.input = input
  return box
}

/**
 * Adds suggestions to a text box or area that keeps its text: they finish the word that is being typed.
 *
 * The arrow keys choose, Tab or Enter takes the chosen one, and Tab alone takes the first. Without a choice both keys
 * do what they always do, so nobody gets a suggestion they didn't ask for.
 *
 * @param {HTMLInputElement|HTMLTextAreaElement} input
 * @param {(line: string) => Promise<{typed: string, names: string[]}>} source Gets the line up to the cursor. `typed` is
 *   its last part, which a suggestion replaces.
 * @param {(name: string) => void} [onpick] Called after a suggestion was put in.
 * @returns {HTMLElement} The box to put on the page. It has an `input` property.
 */
export function completing(input, source, onpick) {
  let found = { typed: '', names: [] }
  let highlighted = -1
  let request = 0
  const list = h('ul', { hidden: true, role: 'listbox' })
  const box = h('div.suggest', input, list)
  box.input = input
  for (const [name, value] of Object.entries({ autocomplete: 'off', role: 'combobox', 'aria-expanded': 'false' }))
    input.setAttribute(name, value)

  /** The line the cursor is on, up to the cursor. Null when the cursor is in the middle of a word. */
  function lineSoFar() {
    const { value, selectionStart: end } = input
    if (end !== input.selectionEnd || /^[\p{L}\d]/u.test(value.slice(end))) return null
    return value.slice(value.lastIndexOf('\n', end - 1) + 1, end)
  }

  /** Asks which food names go on from what was typed in this line. */
  async function lookUp() {
    const mine = ++request
    const line = lineSoFar()
    if (!line?.trim()) return show({ typed: '', names: [] })
    await new Promise((resolve) => setTimeout(resolve, 120)) // wait for a pause in typing
    if (mine !== request) return
    const answer = await source(line).catch(() => ({ typed: '', names: [] }))
    const isDone = answer.names.length === 1 && answer.names[0].toLowerCase() === answer.typed.toLowerCase()
    if (mine !== request || document.activeElement !== input) return
    show(isDone ? { typed: '', names: [] } : answer)
  }

  /** Shows the names, or nothing. */
  function show(answer) {
    found = answer
    highlighted = -1
    list.hidden = !answer.names.length
    input.setAttribute('aria-expanded', String(answer.names.length > 0))
    if (!answer.names.length) return fill(list)
    const choose = (name) => (event) => (event.preventDefault(), take(name))
    fill(
      list,
      answer.names.map((name) => h('li', { role: 'option', onmousedown: choose(name) }, name)),
    )
    if (input.tagName === 'TEXTAREA') list.style.top = `${belowCursor(input)}px`
    return list.scrollIntoView({ block: 'nearest' }) // it may open below the edge of the window
  }

  /** Puts the list away, also one that is still on its way. */
  function close() {
    request++
    show({ typed: '', names: [] })
  }

  /** Puts a name in place of what was typed of it. */
  function take(name) {
    const end = input.selectionStart
    const start = end - (input.value.slice(0, end).match(/\s*$/)[0].length + found.typed.length)
    input.setRangeText(name, Math.max(0, start), end, 'end')
    request++
    show({ typed: '', names: [] })
    input.dispatchEvent(new Event('input', { bubbles: true }))
    request++ // the change by a suggestion shouldn't bring up new ones
    onpick?.(name)
  }

  input.addEventListener('input', lookUp)
  input.addEventListener('blur', () => setTimeout(close, 180))
  input.addEventListener(
    'keydown',
    (event) => {
      // Nobody chose a name, so Enter does what it always does, such as adding the line. Names that are still on their way
      // would only cover what comes then
      if (event.key === 'Enter' && highlighted < 0) return close()
      if (list.hidden) return
      const names = found.names
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        highlighted = Math.max(-1, Math.min(names.length - 1, highlighted + (event.key === 'ArrowDown' ? 1 : -1)))
        for (const [index, row] of [...list.children].entries())
          row.setAttribute('aria-selected', String(index === highlighted))
        list.children[highlighted]?.scrollIntoView({ block: 'nearest' })
      } else if (event.key === 'Tab' && !event.shiftKey) take(names[Math.max(0, highlighted)])
      else if (event.key === 'Enter' && highlighted >= 0) take(names[highlighted])
      else if (event.key === 'Escape') close()
      else return
      event.preventDefault()
      event.stopImmediatePropagation() // not also for the form or dialog around it
    },
    true,
  )
  return box
}

/** How far below the top of a text area the line under the cursor is, in pixels. */
function belowCursor(area) {
  const style = getComputedStyle(area)
  const copy = h('div')
  for (const name of ['font', 'letterSpacing', 'padding', 'border', 'boxSizing', 'lineHeight', 'overflowWrap'])
    copy.style[name] = style[name]
  Object.assign(copy.style, {
    position: 'absolute',
    visibility: 'hidden',
    whiteSpace: 'pre-wrap',
    width: `${area.offsetWidth}px`,
  })
  copy.textContent = `${area.value.slice(0, area.selectionStart)}|`
  document.body.append(copy)
  const height = copy.offsetHeight
  copy.remove()
  return Math.min(area.offsetHeight, height - area.scrollTop) + 2
}

/** What completing() can suggest: names from the server for a line of ingredients, or for a whole text box. */
export const lineSource = (line) => api(`/api/suggest?for=line&q=${encodeURIComponent(line)}`)
/** The same for a text box that holds one thing, such as an author: kind says what to look through. */
export const wholeSource = (kind) => async (text) => {
  const { names } = await api(`/api/suggest?for=${kind}&q=${encodeURIComponent(text)}`)
  return { typed: text.trimEnd(), names }
}
/** The same for lists such as "2 lb rice, 3 cans bea": only the part after the last comma counts. */
export const listSource = (line) => lineSource(line.slice(line.lastIndexOf(',') + 1))

/** A small label. With `onremove` it gets an ×. */
export const chip = (text, { onremove, kind = '' } = {}) =>
  h(
    'span.chip',
    { class: kind },
    text,
    onremove && h('button', { type: 'button', 'aria-label': `Remove ${text}`, onclick: onremove }, icon('x')),
  )

/* ---------------------------------------------------------- recipe pictures */

/** Which drawing stands in for a missing photo, by tag. The first match wins. */
const STAND_INS = [
  ['soup', 'bowl'],
  ['salad', 'leaf'],
  ['drink', 'glass'],
  ['dessert', 'cake'],
  ['baking', 'cake'],
  ['breakfast', 'egg'],
  ['vegan', 'leaf'],
]

/**
 * A recipe's picture, or a drawing when it has none.
 * @param {{image?: string, images?: string[], tags?: Array}} recipe
 * @param {'card'|'full'} [size] "card" is 640 pixels wide, "full" is 1600.
 */
export function picture(recipe, size = 'card') {
  const id = recipe.image || recipe.images?.[0]
  if (id) {
    const image = h('img', { src: `/img/${id}/${size}`, alt: '', loading: size === 'card' ? 'lazy' : 'eager' })
    return h('div.photo', image)
  }
  const tags = (recipe.tags || []).map((tag) => tag.name ?? tag)
  const [, drawing] = STAND_INS.find(([tag]) => tags.includes(tag)) || [null, 'recipes']
  return h('div.photo.empty', icon(drawing))
}

/** An average rating, such as ★ 4.5. */
export const rating = (value) =>
  h('span.rating', { 'aria-label': `Rated ${value} out of 5` }, icon('star', true), String(value))
