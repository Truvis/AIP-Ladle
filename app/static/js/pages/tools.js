/** /settings/tools: work on the whole library. See app/tools.py for what each job does. */
import { api, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { dayOf, plural, showDay } from '../format.js'
import { suggestionView } from '../improve.js'
import { checkbox, confirmAction, guard, segmented, toast } from '../widgets.js'
import { layout, section } from './settings.js'

const LOOK_AGAIN = 1000 // milliseconds between looking how far a job is

const JOBS = {
  rebuild: 'Work out tags, nutrition and search again',
  refetch: 'Fill in from the original pages',
  ai: 'Let AI go over the recipes',
  check: 'Check for damage',
}
const STATES = { running: 'Running', done: 'Done', stopped: 'Stopped', failed: 'Failed' }

/** What a finished job did, in words. */
function outcome(job) {
  if (job.note) return job.note
  const did = {
    rebuild: `${plural(job.done, 'recipe')} read again, ${job.changed} changed`,
    refetch: `${plural(job.done, 'page')} opened, ${plural(job.changed, 'recipe')} filled in`,
    ai: `${plural(job.done, 'recipe')} looked at, ${job.changed} with something to change`,
    check: '',
  }[job.kind]
  return `${did}${job.failed ? `, ${job.failed} not possible` : ''}`
}

/** /settings/tools */
export default async function toolsPage(root, params) {
  const counts = h('div')
  const running = h('div')
  const history = h('div')
  const suggestions = h('div.stack')
  let onlyGaps = true
  let apply = false
  let wasRunning = null

  const start = (kind, options = {}) =>
    guard(async () => {
      await api('/api/tools/jobs', 'POST', { kind, ...options })
      await load()
    })

  /** The counts of what could be better. Each leads to where it can be dealt with. */
  function drawCounts({ counts: found, size }) {
    const line = (count, text, ...more) =>
      h('div.line', h('b.count-number', count.toLocaleString()), h('span.grow', text), more)
    const link = (href, text) => h('a', { href }, text)
    fill(
      counts,
      line(found.recipes, `recipes. The database is ${(size / 1_048_576).toFixed(1)} MB, without pictures.`),
      found.no_notes > 0 &&
        line(found.no_notes, 'came from the web and have no notes here. Older versions didn’t read those'),
      found.unclear > 0 &&
        line(found.unclear, 'have steps that leave the cook guessing, such as “mix the sauce ingredients”'),
      found.no_nutrition > 0 &&
        line(found.no_nutrition, 'have no nutrition at all, mostly because the servings or amounts are missing'),
      found.estimated > 0 && line(found.estimated, 'have nutrition that is an estimate'),
      found.no_picture > 0 && line(found.no_picture, 'have no picture'),
      found.no_time > 0 && line(found.no_time, 'don’t say how long they take'),
      found.no_servings > 0 && line(found.no_servings, 'don’t say how many they serve'),
      found.unread > 0 && line(found.unread, 'have a line in which no food was found', link('/settings/names', 'Look')),
      found.learned > 0 &&
        line(found.learned, 'foods were learned from recipes and not checked yet', link('/settings/names', 'Look')),
    )
  }

  function drawJobs({ jobs }) {
    const now = jobs.find((job) => job.state === 'running')
    const stop = (job) => guard(async () => (await api(`/api/tools/jobs/${job.id}`, 'DELETE'), load()))
    if (now) {
      const bar = h('div.progress', h('i'))
      bar.firstChild.style.width = `${(100 * now.done) / (now.total || 1)}%`
      fill(
        running,
        h(
          'section.stack.job',
          { role: 'status' },
          h('h2', JOBS[now.kind]),
          bar,
          h(
            'div.row.between',
            h('span.soft', now.total ? `${now.done} of ${now.total}, ${now.changed} changed` : 'Starting…'),
            h('button.btn', { type: 'button', onclick: stop(now) }, 'Stop'),
          ),
          h('p.help', 'This goes on by itself, also when you leave this page or the server restarts.'),
        ),
      )
    } else fill(running)
    const earlier = jobs.filter((job) => job.state !== 'running')
    fill(
      history,
      earlier.map((job) =>
        h(
          'div.line',
          h('span.grow', h('b', JOBS[job.kind]), h('span.help', outcome(job))),
          h('span.soft', `${STATES[job.state]}, ${showDay(dayOf(job.created_at))}`),
        ),
      ),
      !earlier.length && h('p.soft', 'Nothing has been run yet.'),
    )
    for (const button of root.querySelectorAll('[data-job]')) button.disabled = Boolean(now)
    return now?.id
  }

  /** What AI suggested and nobody has decided about yet. */
  const drawSuggestions = guard(async () => {
    const answer = await api('/api/tools/suggestions')
    if (!answer.total) return fill(suggestions)
    const item = (suggestion) => {
      const use = new Set(
        Object.keys(suggestion.changes).filter((name) => name !== 'steps' || !suggestion.warnings.length),
      )
      const decide = (names) =>
        guard(async () => {
          await api(`/api/recipes/${suggestion.id}/suggestion`, 'PUT', { use: names() })
          await drawSuggestions()
        })
      const kinds = Object.keys(suggestion.changes).length
      return h(
        'details.version',
        h(
          'summary',
          h('b', suggestion.title),
          h('span.help', ` ${plural(kinds, 'change')}${suggestion.warnings.length ? ', needs a careful look' : ''}`),
        ),
        h(
          'div.stack',
          suggestionView(suggestion, use),
          h(
            'div.row',
            kinds > 0 &&
              h('button.btn.main', { type: 'button', onclick: decide(() => [...use]) }, 'Use what is ticked'),
            h('button.btn', { type: 'button', onclick: decide(() => []) }, kinds ? 'Leave it as it is' : 'OK'),
            h('a.btn.quiet', { href: `/recipe/${suggestion.id}` }, 'Open recipe'),
          ),
        ),
      )
    }
    const all = (yes) =>
      guard(async () => {
        const text = yes
          ? 'Every change without a warning is made. How each recipe was is kept under “Earlier versions”.'
          : 'The recipes stay as they are.'
        const title = yes ? 'Use all that passed the checks?' : 'Drop all suggestions?'
        if (!(await confirmAction(title, text, yes ? 'Use them' : 'Drop them', !yes))) return
        const { done } = await api('/api/tools/suggestions', 'POST', { apply: yes })
        toast(yes ? `${plural(done, 'recipe')} changed` : 'Dropped')
        await load()
        await drawSuggestions()
      })
    return fill(
      suggestions,
      h('h2', `${plural(answer.total, 'suggestion')} to look at`),
      h('div', answer.suggestions.map(item)),
      answer.total > answer.suggestions.length && h('p.help', `Showing the first ${answer.suggestions.length}.`),
      h(
        'div.row',
        h('button.btn', { type: 'button', onclick: all(true) }, 'Use all that passed the checks'),
        h('button.btn.danger', { type: 'button', onclick: all(false) }, 'Drop all'),
      ),
    )
  })

  async function load() {
    const answer = await api('/api/tools')
    if (!params.isOpen()) return
    drawCounts(answer)
    const job = drawJobs(answer)
    if (wasRunning && !job) await drawSuggestions() // something just finished
    wasRunning = job
  }

  const browser = h('p.help', 'Looking for the browser…')
  api('/api/tools/browser').then(
    ({ set_up: isSetUp, browser: name }) => {
      browser.textContent = name
        ? `The browser for difficult sites is running: ${name.replace('/', ' ')}.`
        : isSetUp
          ? 'The browser for difficult sites is set up, but it doesn’t answer. Look at the log of its container.'
          : 'No browser for difficult sites is set up. The README says how.'
    },
    () => browser.remove(),
  )

  const jobButton = (kind, label, options) =>
    h('button.btn', { type: 'button', 'data-job': kind, onclick: (event) => start(kind, options?.())(event) }, label)
  layout(
    root,
    '/settings/tools',
    running,
    suggestions,
    section('Your library', null, counts),
    section(
      'Read everything again',
      'After an update, or a change to the standard names, this happens by itself.',
      h(
        'p',
        'Goes through the text of every recipe and works out the foods, tags, cooking style, nutrition and search again. What you typed is never changed.',
      ),
      h('div', jobButton('rebuild', 'Read all recipes again')),
    ),
    !state.site.offline &&
      section(
        'Fill gaps from the web',
        null,
        h(
          'p',
          'Opens the page each recipe came from once more, and fills in what is missing here: a picture, times, servings, nutrition, notes and headings for the ingredients. What you changed yourself stays as it is.',
        ),
        h('div', jobButton('refetch', 'Fill in from the original pages')),
        browser,
      ),
    section(
      'Let AI go over everything',
      state.site.ai ? null : 'AI is off. It can be turned on under Site and AI.',
      h(
        'p',
        'Writes vague steps out in full, puts headings on the ingredients, and fills in descriptions, times, tags and nutrition that are missing. Each answer is compared with the original: a number that got lost or a food that wasn’t there is pointed out.',
      ),
      segmented(
        [
          ['gaps', 'Only recipes with gaps'],
          ['all', 'All recipes'],
        ],
        'gaps',
        (value) => (onlyGaps = value === 'gaps'),
        'Which recipes',
      ),
      checkbox('Use what passes the checks by itself, without asking me', false, (on) => (apply = on)),
      h(
        'p.help',
        'Every recipe is kept as it was, under “Earlier versions” in its menu. Other people’s private recipes are left alone. With a model on your own computer this can take a minute for each recipe.',
      ),
      h(
        'div',
        state.site.ai && jobButton('ai', [icon('spark'), 'Start'], () => ({ only: onlyGaps ? 'gaps' : 'all', apply })),
      ),
    ),
    section(
      'Check for damage',
      null,
      h('p', 'Looks for damage in the database and for pictures that have lost their file.'),
      h('div', jobButton('check', 'Check now')),
    ),
    section('What ran before', null, history),
  )
  await load()
  await drawSuggestions()
  const timer = setInterval(
    () => wasRunning && document.visibilityState === 'visible' && load().catch(() => {}),
    LOOK_AGAIN,
  )
  return () => clearInterval(timer)
}
