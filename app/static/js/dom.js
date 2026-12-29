/**
 * Building blocks for creating page elements without a framework.
 *
 * Everything on screen is made with `h()`. Text is always added as text, never as HTML, so a recipe
 * title such as "<script>" is shown literally and can't run. The only place that sets HTML is `icon()`,
 * which uses the fixed drawings in this file.
 */

/**
 * Creates an element.
 *
 *   h('button.btn.main', { onclick: save }, icon('check'), 'Save')
 *
 * @param {string} selector Tag name with optional classes and id: "a.card#first". The tag defaults to div.
 * @param {...any} children An optional object of attributes first, then any mix of elements, text, arrays,
 *   and empty values. null, undefined, false, '' and 0 are skipped, so `count && element` is safe to write.
 *   Attributes starting with "on" become event listeners. null, undefined and false attributes are left out.
 * @returns {HTMLElement}
 */
export function h(selector, ...children) {
  const [, tag, marks] = selector.match(/^([a-z0-9]*)(.*)$/i)
  const element = document.createElement(tag || 'div')
  for (const [, type, name] of marks.matchAll(/([.#])([\w-]+)/g)) {
    if (type === '.') element.classList.add(name)
    else element.id = name
  }

  const first = children[0]
  const hasAttributes = first && typeof first === 'object' && !(first instanceof Node) && !Array.isArray(first)
  if (hasAttributes) {
    children = children.slice(1)
    for (const [name, value] of Object.entries(first)) setAttribute(element, name, value)
  }
  return append(element, children)
}

/** These describe the current state of a control, so they are set as properties rather than attributes. */
const PROPERTIES = new Set(['value', 'checked', 'disabled', 'selected'])

/** Applies one entry of the attributes object passed to `h()`. */
function setAttribute(element, name, value) {
  if (value === undefined || value === null || value === false) return
  if (name.startsWith('on')) element.addEventListener(name.slice(2), value)
  else if (name === 'class') element.className += ` ${value}`
  else if (PROPERTIES.has(name)) element[name] = value
  else element.setAttribute(name, value === true ? '' : value)
}

/** Adds children to an element, flattening arrays and skipping empty values. Returns the element. */
export function append(element, children) {
  for (const child of [children].flat(Infinity)) {
    const empty = child === null || child === undefined || child === false || child === '' || child === 0
    if (!empty) element.append(child)
  }
  return element
}

/** Replaces everything inside an element. Returns the element. */
export function fill(element, ...children) {
  element.replaceChildren()
  return append(element, children)
}

/** Line drawings on a 24 × 24 grid. */
const ICONS = {
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.300-4.300"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  x: '<path d="M6.500 6.500l11 11M17.500 6.500l-11 11"/>',
  check: '<path d="m5 12.500 4.500 4.500L19 7.500"/>',
  heart:
    '<path d="M12 20s-7.500-4.600-9-9.200C2 7.300 4.200 5 7 5c2 0 3.800 1.100 5 3 1.200-1.900 3-3 5-3 2.800 0 5 2.300 4 5.800C19.500 15.400 12 20 12 20z"/>',
  star: '<path d="m12 3 2.700 5.700 6.300.8-4.600 4.300 1.200 6.200L12 17l-5.600 3 1.200-6.200L3 9.500l6.300-.8z"/>',
  clock: '<circle cx="12" cy="12" r="8.500"/><path d="M12 7.500V12l3 2"/>',
  calendar:
    '<rect x="4" y="5.500" width="16" height="14.500" rx="2.500"/><path d="M4 10.500h16M8.500 3.500v4M15.500 3.500v4"/>',
  basket:
    '<path d="M4 10h16l-1.500 8.200a2 2 0 0 1-2 1.800h-9a2 2 0 0 1-2-1.800zM8.500 10 11 4.500M15.500 10 13 4.500"/>',
  book: '<path d="M5.500 4.500h11a2 2 0 0 1 2 2v13h-11a2 2 0 0 1-2-2z"/><path d="M5.500 17.500a2 2 0 0 1 2-2h11"/>',
  recipes:
    '<path d="M7 3.500v6a2.500 2.500 0 0 0 5 0v-6M9.500 3.500v17M17 20.500v-7M17 13.500c-2 0-2.500-2-2.500-4.500s1-5.500 2.500-5.500z"/>',
  jar: '<path d="M8 7.500h8c1.500 1 2 2 2 4v7a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-7c0-2 .500-3 2-4zM7.500 3.500h9v4h-9zM6 13h12"/>',
  pot: '<path d="M4.500 10h15v6a4 4 0 0 1-4 4h-7a4 4 0 0 1-4-4zM2.500 12.500h2M19.500 12.500h2M9 6.500c0-1.500 1.500-1.500 1.500-3M14 6.500c0-1.500 1.500-1.500 1.500-3"/>',
  user: '<circle cx="12" cy="8.500" r="3.800"/><path d="M4.500 20c1-3.800 4-5.500 7.500-5.500s6.500 1.700 7.500 5.500"/>',
  people:
    '<circle cx="9" cy="8.500" r="3.300"/><path d="M2.500 19.500c.8-3.500 3.300-5 6.500-5s5.700 1.500 6.500 5M16 5.500a3.300 3.300 0 0 1 0 6M18 14.800c2 .6 3 2.200 3.500 4.700"/>',
  lock: '<rect x="5.500" y="11" width="13" height="9" rx="2"/><path d="M8.500 11V8a3.500 3.500 0 0 1 7 0v3"/>',
  dots: '<circle cx="5.500" cy="12" r=".9"/><circle cx="12" cy="12" r=".9"/><circle cx="18.500" cy="12" r=".9"/>',
  edit: '<path d="m4.500 19.500.8-3.800L16 5l3 3L8.300 18.700z"/>',
  trash: '<path d="M4.500 7h15M9.500 7V4.500h5V7M6.500 7l.8 13h9.400l.8-13"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.700 0l3-3a4 4 0 0 0-5.700-5.700l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3a4 4 0 0 0 5.700 5.700l1-1"/>',
  print: '<path d="M7.500 9V4.500h9V9M7.500 16.500h-3V9h15v7.500h-3M7.500 13.500h9v6h-9z"/>',
  mail: '<rect x="3.500" y="6" width="17" height="12.500" rx="2"/><path d="m4.500 7.500 7.500 6 7.500-6"/>',
  copy: '<rect x="8.500" y="8.500" width="11" height="11" rx="2"/><path d="M15.500 8.500v-4h-11v11h4"/>',
  left: '<path d="m14.500 5.500-6.500 6.500 6.500 6.500"/>',
  right: '<path d="m9.500 5.500 6.500 6.500-6.500 6.500"/>',
  swap: '<path d="M4.500 9h14M15 5.500 18.500 9 15 12.500M19.500 15.500h-14M9 12l-3.500 3.500L9 19"/>',
  chevron: '<path d="m7 10 5 5 5-5"/>',
  camera: '<path d="M4 8h3.500l1.500-2.500h6L16.500 8H20v11H4z"/><circle cx="12" cy="13" r="3.300"/>',
  filter: '<path d="M4 7h16M7 12h10M10 17h4"/>',
  spark:
    '<path d="M11 4l1.700 4.800L17.500 10.500l-4.800 1.700L11 17l-1.700-4.800L4.500 10.500l4.800-1.700zM18.500 15.500v4M16.500 17.500h4"/>',
  download: '<path d="M12 4.500v10M7.500 10.500l4.500 4.500 4.500-4.500M5 19.500h14"/>',
  bowl: '<path d="M3.500 11.500h17c0 4.500-3 8-6.500 8h-4c-3.500 0-6.500-3.500-6.500-8zM8 8c0-1.500 1.500-1.500 1.500-3M12.500 8c0-1.500 1.500-1.500 1.500-3"/>',
  leaf: '<path d="M5 19c0-9 5-14 14.500-14C19.500 14 15 19 8 19c-1 0-2-.300-3 0zM5 19c2-4 5-6.500 9-8.500"/>',
  egg: '<path d="M12 3.500c3.500 0 6.500 5.500 6.500 9.800a6.500 6.500 0 0 1-13 0C5.500 9 8.500 3.500 12 3.500z"/><circle cx="12" cy="13.500" r="2.500"/>',
  cake: '<path d="M4.500 12.500h15v7h-15zM4.500 15.500c2.500 2 5-1 7.500 0s5 1.500 7.500 0M12 12.500V8M12 5.500V5"/>',
  glass: '<path d="M6.500 4.500h11l-1.300 15H7.800zM7 10h10"/>',
  ladle: '<path d="M4 12.500a6 6 0 0 0 12 0zM15 12.500 17.300 5a1.800 1.800 0 0 1 3.400 1"/>',
}

/**
 * Returns one of the drawings above.
 * @param {keyof typeof ICONS} name
 * @param {boolean} [solid] Fill the shape in, for example a heart that has been pressed.
 */
export function icon(name, solid = false) {
  const template = document.createElement('template')
  template.innerHTML = `<svg class="icon${solid ? ' solid' : ''}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`
  return template.content.firstChild
}
