/** /settings/tools: work on the whole library. See app/tools.py for what each job does. */
import { api, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { dayOf, plural, showDay, showSize } from '../format.js'
import { suggestionView } from '../improve.js'
import { openRemote } from '../remote.js'
import { checkbox, confirmAction, guard, segmented, toast, toggle } from '../widgets.js'
import { layout, section } from './settings.js'

const LOOK_AGAIN = 1000 // milliseconds between looking how far a job is

const JOBS = {
  rebuild: 'Full rebuild',
  refetch: 'Get missing data from the original websites',
  ai: 'Improve recipes with AI',
  check: 'Check for damage',
  restore: 'Restore from a backup',
}
const CHECK_NAMES = '/settings/names?show=check'
/** Whether there is anything that a job could fill in. */
const hasGaps = (found) => ['unclear', 'no_nutrition', 'no_servings', 'no_time'].some((name) => found[name] > 0)
const STATES = { running: 'Running', done: 'Done', stopped: 'Stopped', failed: 'Failed' }

/** What a finished job did, in words. */
function outcome(job) {
  if (job.note) return job.note
  const did = {
    rebuild: `${plural(job.done, 'recipe')} worked out again, ${job.changed.toLocaleString()} changed`,
    refetch: `${plural(job.done, 'website page')} opened, ${plural(job.changed, 'recipe')} improved`,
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
  let again = false
  let onlyGaps = true
  let apply = false
  let wasRunning = null
  const problemLists = new Map() // job -> its list, kept so that redrawing doesn't close one that is being read
  const fillText = h('p.help')
  const fillButton = h(
    'div.stack.tight',
    { hidden: true },
    h(
      'div',
      h(
        'button.btn.main',
        {
          type: 'button',
          'data-job': 'fill',
          onclick: (event) =>
            start(fillButton.dataset.kind, {
              ...(fillButton.dataset.kind === 'refetch' && state.site.ai && { then: 'ai' }),
            })(event),
        },
        'Fix these automatically',
      ),
    ),
    fillText,
  )

  const start = (kind, options = {}) =>
    guard(async () => {
      await api('/api/tools/jobs', 'POST', { kind, ...options })
      await load()
      running.scrollIntoView({ block: 'center' }) // how far it is stands at the top, and the button may be far below
    })

  /** The counts of what could be better. Each opens the recipes it is about, and says what fixes it. */
  function drawCounts({ counts: found, size }) {
    const line = (count, text, help, href, why) =>
      count > 0 &&
      h(
        'div.line.count-line',
        h('b.count-number', count.toLocaleString()),
        h('span.grow', text, help && h('span.help', help)),
        why && h('a', { href: why }, 'Why, and how to fix it'),
        href && h('a', { href }, href === CHECK_NAMES ? 'Check the names' : 'Show recipes'),
      )
    const gap = (name, text, help) => line(found[name], text, help, `/?gap=${name}`, `/settings/tools/why/${name}`)
    const online = !state.site.offline
    fill(
      counts,
      line(found.recipes, `recipes. The database is ${(size / 1_048_576).toFixed(1)} MB, without pictures.`),
      online &&
        gap(
          'no_notes',
          'came from a website that hasn’t been opened for notes yet',
          'Many pages have none. Once a page was opened, it no longer counts here.',
        ),
      gap('unclear', 'have unclear steps, such as “mix the sauce ingredients” without saying which those are'),
      gap(
        'no_nutrition',
        'have no nutrition at all',
        'Because their servings or an amount that matters is missing. A guess would be wrong too often, so their page says what to fill in.',
      ),
      gap(
        'odd_nutrition',
        'have nutrition from their site that looks wrong',
        'The ingredients add up to less than half or more than twice as many calories.',
      ),
      gap(
        'no_servings',
        'don’t say how many they serve',
        'Their nutrition is shown for the whole recipe until that is filled in.',
      ),
      gap('odd_servings', 'probably say the wrong servings', 'One of them would have over 1,400 calories.'),
      gap('no_time', 'don’t say how long they take'),
      gap('no_picture', 'have no picture'),
      gap('no_steps', 'have no steps'),
      line(
        found.unread,
        'have an ingredient that Ladle doesn’t recognize',
        'Say which food it is, or that it isn’t a food.',
        CHECK_NAMES,
      ),
      line(
        found.learned,
        'new foods were added from recipes, and nobody has checked their names yet',
        'You can approve them all at once.',
        CHECK_NAMES,
      ),
      gap(
        'estimated',
        'have nutrition that is an estimate',
        'Nothing is wrong with these. The site gave no numbers, so they were added up from the ingredients.',
      ),
    )
    const pages = online ? found.not_looked : 0
    const byAi = 'AI goes over what is still missing, and lists its suggestions here for you to approve.'
    fillButton.hidden = !pages && !(state.site.ai && hasGaps(found))
    fillButton.dataset.kind = pages ? 'refetch' : 'ai'
    fillText.textContent = pages
      ? `Opens the original website of ${plural(pages, 'recipe')} and gets what is missing. ${state.site.ai ? `Then ${byAi}` : ''}`
      : byAi
  }

  /** Shows the job that is running and those before it. Returns the id of the one that is running. */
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
            h(
              'span.soft',
              now.note ||
                (now.total
                  ? `${now.done.toLocaleString()} of ${now.total.toLocaleString()}, ${now.changed.toLocaleString()} changed`
                  : 'Starting…'),
            ),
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
          h('span.grow', h('b', JOBS[job.kind]), h('span.help', outcome(job)), job.problems > 0 && problemsOf(job)),
          h('span.soft', `${STATES[job.state]}, ${showDay(dayOf(job.created_at))}`),
        ),
      ),
      !earlier.length && h('p.soft', 'Nothing has been run yet.'),
    )
    for (const button of root.querySelectorAll('[data-job]')) button.disabled = Boolean(now)
    return now?.id
  }

  /** The recipes that a job could do nothing for, by reason, with what can still be done. Read when it is opened. */
  function problemsOf(job) {
    if (problemLists.has(job.id)) return problemLists.get(job.id)
    const list = h('div')
    const draw = guard(async () => {
      const { problems } = await api(`/api/tools/jobs/${job.id}/problems`)
      const row = (one) =>
        h(
          'div.line',
          h(
            'span.grow.wrap',
            h('a', { href: `/recipe/${one.id}` }, one.title),
            h('span.help', [one.source_name, one.note].filter(Boolean).join(': ')),
          ),
          job.kind === 'refetch' &&
            ['blocked', 'busy', 'no_recipe'].includes(one.code) &&
            state.site.browser &&
            h(
              'button.link',
              {
                type: 'button',
                onclick: guard(async () => {
                  const page = await openRemote(one.source_url)
                  if (!page) return
                  const { changed } = await api(`/api/recipes/${one.id}/fill`, 'POST', { html: page.html })
                  toast(changed ? 'Filled in' : 'The page has nothing more')
                  await draw()
                }),
              },
              'Open in Ladle',
            ),
          one.source_url &&
            h('a', { href: one.source_url, target: '_blank', rel: 'noopener noreferrer' }, 'Original page'),
        )
      fill(
        list,
        problems.slice(0, 200).map(row),
        problems.length > 200 && h('p.help', `And ${problems.length - 200} more.`),
        !problems.length && h('p.help', 'All of them have been dealt with.'),
      )
    })
    const ontoggle = () => box.open && !list.childElementCount && draw()
    const box = h('details', { ontoggle }, h('summary', 'Which ones, and why'), list)
    problemLists.set(job.id, box)
    return box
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
        const title = yes ? 'Accept all that passed the checks?' : 'Reject all suggestions?'
        if (!(await confirmAction(title, text, yes ? 'Accept them' : 'Reject them', !yes))) return
        const { done } = await api('/api/tools/suggestions', 'POST', { apply: yes })
        toast(yes ? `${plural(done, 'recipe')} changed` : 'Rejected')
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
        h('button.btn', { type: 'button', onclick: all(true) }, 'Accept all that passed the checks'),
        h('button.btn.danger', { type: 'button', onclick: all(false) }, 'Reject all'),
      ),
    )
  })

  /** Gets the counts and jobs again, unless another page was opened meanwhile. */
  async function load() {
    const answer = await api('/api/tools')
    if (!params.isOpen()) return
    drawCounts(answer)
    const job = drawJobs(answer)
    const hasEnded = wasRunning && !job
    wasRunning = job // before waiting for anything, or a job that starts meanwhile would be forgotten
    if (hasEnded) {
      await drawSuggestions()
      drawCare(await api('/api/care')) // a full rebuild also makes a backup and looks for damage
    }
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

  /* how the site itself is doing */

  const trouble = h('div')
  const careBox = h('div')
  const drawCare = (care) => {
    fill(
      trouble,
      care.problems.length > 0 &&
        h(
          'section.stack.trouble',
          { role: 'alert' },
          h('h2', 'Needs your attention'),
          care.problems.map((one) => h('p', one)),
          care.problems.some((one) => one.includes('lost their file')) &&
            !state.site.offline &&
            h('div', h('button.btn', { type: 'button', onclick: getPictures }, 'Get them from the web again')),
        ),
    )
    const line = (label, text) => h('div.line', h('span.grow', label), h('span.soft', text))
    fill(
      careBox,
      line(
        'Last check',
        care.at ? `${showDay(care.at.slice(0, 10))}, ${care.problems.length ? 'see above' : 'all is well'}` : 'Not yet',
      ),
      line(
        'Latest backup',
        care.backup
          ? `${showDay(care.backup.day)}, ${showSize(care.backup.size)}`
          : care.keep
            ? 'None yet'
            : 'Switched off',
      ),
      line('Database', showSize(care.size)),
      line('Free on the disk', showSize(care.free)),
    )
  }
  const getPictures = guard(async () => {
    const { forgotten } = await api('/api/care/pictures', 'POST')
    drawCare(await api('/api/care'))
    await api('/api/tools/jobs', 'POST', { kind: 'refetch', gap: 'no_picture' })
    toast(`Looking for ${plural(forgotten, 'picture')} on the pages they came from`)
    await load()
  })
  const lookNow = guard(async (event) => {
    const button = event.currentTarget
    button.disabled = true // with many pictures this takes a moment
    try {
      const care = await api('/api/care', 'POST')
      drawCare(care)
      toast(care.problems.length ? 'Something needs your attention' : 'All is well')
    } finally {
      button.disabled = false
    }
  })
  const [care, { settings }] = await Promise.all([api('/api/care'), api('/api/settings')])
  drawCare(care)
  const mailToggle = toggle(
    'Mail admins when something is wrong',
    'Once for each problem.',
    settings.mail_problems,
    (on) =>
      guard(async () => {
        await api('/api/settings', 'PUT', { mail_problems: on })
        toast('Saved')
      })(),
  )

  const jobButton = (kind, label, options) =>
    h('button.btn', { type: 'button', 'data-job': kind, onclick: (event) => start(kind, options?.())(event) }, label)
  layout(
    root,
    '/settings/tools',
    running,
    trouble,
    suggestions,
    section('Your library', 'What could be better, and what helps.', counts, fillButton),
    !state.site.offline &&
      section(
        'Get missing data from the original websites',
        'For recipes that came from a website. Use this to get better data after an update.',
        h(
          'p',
          'Opens the page that each recipe came from, and adds what is missing here: a picture, times, servings, nutrition, notes and headings for the ingredients. A list that is only half of what the page has is completed. What you changed yourself stays as it is.',
        ),
        checkbox(
          'Open the page of every recipe, also those that were opened before or seem complete',
          false,
          (on) => (again = on),
        ),
        h(
          'div',
          jobButton('refetch', 'Get missing data from the original websites', () => ({ again })),
        ),
        browser,
      ),
    section(
      'Improve recipes with AI',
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
      checkbox('Accept changes that pass the checks automatically, without asking me', false, (on) => (apply = on)),
      h(
        'p.help',
        'Every recipe is kept as it was, under “Earlier versions” in its menu. Other people’s private recipes are left alone. With a model on your own computer this can take a minute for each recipe.',
      ),
      h(
        'div',
        state.site.ai &&
          jobButton('ai', [icon('spark'), 'Improve recipes with AI'], () => ({
            only: onlyGaps ? 'gaps' : 'all',
            apply,
          })),
      ),
    ),
    section(
      'Full rebuild',
      'Works everything out again from what is saved here. It doesn’t open any websites.',
      h(
        'p',
        'Makes a backup first. Then it goes over every recipe with the newest rules: ingredients, standard names, tags, nutrition and unclear steps. At the end it makes the search again, mends small pictures and looks for damage. You can keep using the site meanwhile.',
      ),
      h(
        'p.help',
        'After an update that needs it, the recipes are done by themselves. What people typed isn’t changed. When something in a recipe from a website is put right, how it was is under “Earlier versions”.',
      ),
      h(
        'div',
        jobButton('rebuild', 'Full rebuild', () => ({ full: true })),
      ),
    ),
    section(
      'Maintenance',
      'This happens by itself every night.',
      h(
        'p',
        'Ladle makes a backup and tries it out, looks for damage and lost pictures, keeps the database quick, and throws away what has run out, such as old sign-ins.',
      ),
      careBox,
      h('div', h('button.btn', { type: 'button', onclick: lookNow }, 'Run maintenance now')),
      state.site.mail && mailToggle,
    ),
    section('Earlier runs', null, history),
  )
  await load()
  await drawSuggestions()
  const timer = setInterval(
    () => wasRunning && document.visibilityState === 'visible' && load().catch(() => {}),
    LOOK_AGAIN,
  )
  return () => clearInterval(timer)
}
