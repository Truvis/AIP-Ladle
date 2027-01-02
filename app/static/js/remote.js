/**
 * A web page opened by the browser container, shown here so that a person can click and type in it.
 *
 * It is for sites that ask whether somebody is a person. What is shown is a picture of the page that is replaced all the time,
 * and what the person does to it is passed on (see visit() in app/importing.py).
 */
import { api } from './api.js'
import { h, icon } from './dom.js'
import { dialog, guard, iconButton } from './widgets.js'

const LOOK_AGAIN = 600 // milliseconds between pictures
const PASSED_ON = ['Enter', 'Backspace', 'Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Delete']

/**
 * Shows a page until there is a recipe in it, or the person says that this is the page.
 * @param {string} url
 * @param {{title?: string, canSkip?: boolean}} [options] canSkip: for one of several, with a button to go to the next.
 * @returns {Promise<{url: string, html: string}|'skip'|undefined>} The page as it is then. undefined when it was closed.
 */
export async function openRemote(url, { title = 'Open the page in Ladle', canSkip = false } = {}) {
  const width = Math.max(300, Math.min(632, window.innerWidth - 40))
  const height = Math.max(360, Math.min(900, Math.round(window.innerHeight * 0.5)))
  const say = (what, more = {}) => api('/api/import/visit', 'POST', { id, what, ...more })
  const { id } = await api('/api/import/visit', 'POST', { url, width, height })
  let isOpen = true

  const status = h('p.help', { role: 'status' }, 'Opening the page…')
  const address = h('span.help.wrap', url)
  const screen = h('img.remote', {
    alt: 'The page. Click in it, or type.',
    tabindex: '0',
    width,
    height,
    draggable: 'false',
  })

  /** Passes on one thing that the person did. One after another, so that letters keep their order. */
  let before = Promise.resolve()
  const pass = (what, more) => {
    before = before.then(guard(() => isOpen && say(what, more)))
    return before
  }
  const typing = h('input', {
    'aria-label': 'Type in the page',
    placeholder: 'Click a box in the page, then type here',
    autocomplete: 'off',
  })
  const sendTyped = async (event) => {
    event.preventDefault()
    if (typing.value) await pass('text', { text: typing.value })
    else await pass('key', { key: 'Enter' })
    typing.value = ''
  }

  /* The mouse or finger goes along as it is: some sites want a button to be held for a while, or something to be dragged. */
  const placeOf = (event) => {
    const box = screen.getBoundingClientRect()
    return {
      x: ((event.clientX - box.left) * width) / box.width,
      y: ((event.clientY - box.top) * height) / box.height,
    }
  }
  let isMoving = false // whether a movement is still on its way. The ones in between are left out.
  screen.addEventListener('pointerdown', (event) => {
    if (event.button) return
    event.preventDefault()
    screen.focus({ preventScroll: true })
    screen.setPointerCapture(event.pointerId)
    pass('down', placeOf(event))
  })
  screen.addEventListener('pointermove', (event) => {
    if (isMoving) return
    isMoving = true
    pass('move', placeOf(event)).finally(() => (isMoving = false))
  })
  for (const name of ['pointerup', 'pointercancel'])
    screen.addEventListener(name, (event) => !event.button && pass('up', placeOf(event)))
  screen.addEventListener(
    'wheel',
    (event) => {
      event.preventDefault()
      pass('scroll', { y: event.deltaY })
    },
    { passive: false },
  )
  screen.addEventListener('keydown', (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return
    if (PASSED_ON.includes(event.key)) pass('key', { key: event.key })
    else if (event.key.length === 1) pass('text', { text: event.key })
    else return
    event.preventDefault()
  })

  const answer = await dialog(
    title,
    (close) => {
      const take = guard(async () => {
        const page = await say('take')
        close(page)
      })
      /** Gets the next picture, again and again. */
      const look = async () => {
        while (isOpen) {
          try {
            const seen = await say('look')
            if (!isOpen) return
            screen.src = `data:image/jpeg;base64,${seen.picture}`
            address.textContent = seen.url
            if (seen.recipe) {
              status.textContent = 'There is the recipe. Reading it…'
              return take()
            }
            status.textContent = 'Answer what the site asks. The recipe is read as soon as it shows.'
          } catch (error) {
            status.textContent = error.message
            if (error.code === 'closed') return
          }
          await new Promise((resolve) => setTimeout(resolve, LOOK_AGAIN))
        }
      }
      look()
      return h(
        'div.stack',
        status,
        h(
          'div.remote-bar',
          iconButton('left', 'Back', () => pass('back')),
          iconButton('swap', 'Load again', () => pass('reload')),
          address,
        ),
        screen,
        h(
          'form.row.nowrap',
          { onsubmit: sendTyped },
          typing,
          h('button.btn', { type: 'submit' }, 'Type'),
          iconButton('chevron', 'Scroll up', () => pass('scroll', { y: -height * 0.7 }), 'flipped'),
          iconButton('chevron', 'Scroll down', () => pass('scroll', { y: height * 0.7 })),
        ),
        h(
          'p.help',
          'What you do and type goes through this server to the site. It keeps the site’s cookies, so you usually answer only once.',
        ),
        h(
          'div.row',
          h('button.btn', { type: 'button', onclick: take }, icon('check'), 'Use the page as it is'),
          canSkip && h('button.btn.quiet', { type: 'button', onclick: () => close('skip') }, 'Skip this site'),
        ),
      )
    },
    undefined,
    { wide: true },
  )
  isOpen = false
  say('end').catch(() => {}) // it closes by itself too
  return answer
}
