/** /settings/about: which version this is, what is installed, and what changed. See app/about.py. */
import { api, state } from '../api.js'
import { h } from '../dom.js'
import { plural, showDay } from '../format.js'
import { copyText, guard, toast } from '../widgets.js'
import { layout, section } from './settings.js'

const LONG_DATE = { day: 'numeric', month: 'long', year: 'numeric' }
const AI = { ollama: 'Ollama', openai: 'OpenAI or compatible', anthropic: 'Claude' }

/** The lines about this installation, as [label, value]. Only admins get these. */
function installedLines(found) {
  const browser = found.browser === 'off' ? 'Set up, but it doesn’t answer' : found.browser
  return [
    ['Recipes', found.recipes.toLocaleString()],
    ['Database', `${(found.database / 1_048_576).toFixed(1)} MB, without pictures`],
    ['Site readers', found.site_readers ? `recipe-scrapers ${found.site_readers}` : 'Built-in readers only'],
    ['Photo reader', found.photo_reader ? `Tesseract ${found.photo_reader}` : 'Not installed'],
    ['Browser for difficult sites', browser || 'Not set up'],
    ['AI', AI[found.ai] || 'Off'],
    ['Email', found.mail ? 'Set up' : 'Not set up'],
    [
      'At the same time',
      `${plural(found.workers.pages, 'web page')} and ${plural(found.workers.files, 'file')}, for ${plural(found.workers.cores, 'processor')}`,
    ],
    ['Python', found.python],
    ['SQLite', found.sqlite],
  ]
}

/** Whose work this is, where the code is and where to report a bug. Nothing is opened until somebody follows a link. */
function ownerLines({ owner, years, contact, repository, issues }) {
  const link = (href, text) => h('a', { href, target: '_blank', rel: 'noopener noreferrer' }, text)
  return h(
    'div',
    h('p', `© ${years} ${owner}`),
    h('p', h('a', { href: `mailto:${contact}` }, contact)),
    repository && h('p', link(repository, 'Source code'), ' · ', link(issues, 'Report a bug')),
  )
}

/** /settings/about */
export default async function aboutPage(root) {
  const { version, releases, installed, copyright } = await api('/api/about')
  const now = releases.find((release) => release.version === version)
  const lines = installed ? installedLines(installed) : []
  const copy = guard(async () => {
    await copyText([`Ladle ${version}`, ...lines.map((line) => line.join(': '))].join('\n'))
    toast('Copied')
  })
  const changes = (release) =>
    h(
      'ul.changes',
      release.changes.map((change) => h('li', change)),
    )

  layout(
    root,
    '/settings/about',
    section(
      'Version',
      '',
      h(
        'div',
        h('p.app-version', `Ladle ${version}`),
        now && h('p.soft', `Released ${showDay(now.date, LONG_DATE)}`),
        state.user.admin &&
          h('p.help', 'Ladle doesn’t look for new versions by itself. The README says how to update.'),
      ),
    ),
    section('Copyright', '', ownerLines(copyright)),
    installed &&
      section(
        'This installation',
        'Useful to send along when you ask for help.',
        h(
          'dl.about.wide',
          lines.map(([label, value]) => h('div', h('dt', label), h('dd', value))),
        ),
        h('div', h('button.btn', { type: 'button', onclick: copy }, 'Copy details')),
      ),
    section(
      'What changed',
      '',
      now && changes(now),
      releases
        .filter((release) => release !== now)
        .map((release) =>
          h('details', h('summary', `${release.version}, ${showDay(release.date, LONG_DATE)}`), changes(release)),
        ),
    ),
  )
}
