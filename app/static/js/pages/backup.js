/** /settings/backup: backups of everything or of a part, and putting a part back. See app/backups.py. */
import { api } from '../api.js'
import { append, fill, h, icon } from '../dom.js'
import { plural, showDay, showSize } from '../format.js'
import { go } from '../router.js'
import { checkbox, copyText, field, guard, segmented, select, suggestBox, toast, toggle } from '../widgets.js'
import { GAP_NAMES } from './browse.js'
import { sendFile } from './import.js'
import { layout, section } from './settings.js'

/** What a part can hold: the name the server knows, what it is called, and what is in it. */
const AREAS = {
  recipes: ['Recipes', 'With their notes, tags, nutrition, ratings and who can see them.'],
  collections: ['Collections', 'Yours, the public ones, and those shared with you.'],
  kitchen: ['Calendar, lists and pantry', 'Of the households you are in.'],
  names: [
    'Standard names and nutrition',
    'Foods, tags and spellings, and what was changed about nutrition and substitutes.',
  ],
  settings: ['Settings', 'Without the AI key and the passwords for mail.'],
}
/** Kinds of tag that recipes can be chosen by. */
const KINDS = [
  ['course', 'Course'],
  ['cuisine', 'Cuisine'],
  ['diet', 'Diet'],
]

/** /settings/backup. Filters in the address, as the recipe list has them, choose the recipes. */
export default async function backupPage(root, params) {
  const [
    { keep, pictures: nightlyPictures, backups, before_rebuild: beforeRebuild },
    { households },
    { tags },
    { collections },
  ] = await Promise.all([api('/api/backups'), api('/api/households'), api('/api/tags'), api('/api/collections')])

  /* everything */

  const wholeLink = h('a.btn.main', { download: '' }, icon('download'), 'Download everything')
  const drawWhole = (pictures) => (wholeLink.href = pictures ? '/api/backup' : '/api/backup?pictures=0')
  drawWhole(true)
  const nightly = toggle(
    'Pictures in the nightly backup',
    'Without them it is many times smaller.',
    nightlyPictures,
    (on) =>
      guard(async () => {
        await api('/api/settings', 'PUT', { backup_pictures: on })
        toast('Saved')
      })(),
  )
  const command = 'docker compose run --rm ladle python -m app.restore /data/backups/ladle-2026-01-31.zip'

  /* a part */

  const query = new URLSearchParams([...params].filter(([name]) => !['offset', 'limit', 'sort', 'seed'].includes(name)))
  const areas = new Set(['recipes'])
  let withPictures = true
  let asked = 0
  const summary = h('p', { role: 'status' })
  const partLink = h('a.btn.main', { download: '' }, icon('download'), 'Download this part')
  const filters = h('div.stack')
  const chosen = h('div.chips')

  /** Asks how many recipes fit, and gives the button its address. */
  const update = guard(async () => {
    const mine = ++asked
    filters.hidden = !areas.has('recipes')
    const wanted = new URLSearchParams(areas.has('recipes') ? query : '')
    const found = await api(`/api/backup/count?${wanted}`)
    if (mine !== asked) return
    const parts = [...areas].filter((name) => name !== 'recipes').map((name) => AREAS[name][0].toLowerCase())
    if (areas.has('recipes')) {
      const some =
        found.recipes === found.all
          ? `All ${plural(found.all, 'recipe')}`
          : `${found.recipes} of ${plural(found.all, 'recipe')}`
      const size =
        withPictures && found.pictures
          ? ` with ${plural(found.pictures, 'picture')} (${showSize(found.picture_bytes)})`
          : ''
      parts.unshift(some + size)
    }
    const hidden =
      areas.has('recipes') && found.hidden > 0
        ? ` ${plural(found.hidden, 'recipe')} of other people that you can’t see ${found.hidden === 1 ? 'is' : 'are'} only in a backup of everything.`
        : ''
    const text = parts.join(', ')
    summary.textContent = text ? `${text[0].toUpperCase()}${text.slice(1)}.${hidden}` : 'Choose at least one.'
    const isEmpty = !areas.size || (areas.size === 1 && areas.has('recipes') && !found.recipes)
    partLink.classList.toggle('off', isEmpty)
    if (isEmpty) return partLink.removeAttribute('href')
    wanted.set('areas', [...areas].join(','))
    if (!withPictures) wanted.set('pictures', '0')
    partLink.href = `/api/backup/part?${wanted}`
  })

  const set = (name, value) => {
    if (value) query.set(name, value)
    else query.delete(name)
    drawFilters()
    update()
  }
  /** Filters that hold several values, such as tags. */
  const toggleIn = (name, value, on) => {
    const others = query.getAll(name).filter((other) => other !== value)
    query.delete(name)
    for (const other of on ? [...others, value] : others) query.append(name, other)
    drawFilters()
    update()
  }
  /** What the address can say that has no control of its own here, in words. */
  const saying = {
    q: (value) => `“${value}”`,
    with: (value) => `With ${value}`,
    without: (value) => `No ${value}`,
    tag: (value) => value,
    max_min: (value) => `${value} minutes or less`,
    favorites: () => 'My favorites',
    mine: () => 'Added by me',
    never_made: () => 'Not made yet',
    gap: (value) => GAP_NAMES[value] || value,
  }
  /** Shows by which filters recipes are chosen, in words. */
  function drawFilters() {
    const words = ([name, value]) =>
      saying[name]?.(value) ??
      (/^(min|max)_/.test(name) ? `${name.replace('_', ' ').replaceAll('_', ' ')} ${value}` : null)
    fill(
      chosen,
      [...query].map(([name, value]) => {
        const text = value && words([name, value])
        if (!text) return null
        const remove = { type: 'button', 'aria-label': `Remove ${text}`, onclick: () => toggleIn(name, value, false) }
        return h('span.chip', text, h('button', remove, icon('x')))
      }),
    )
    const tagSelect = ([kind, label]) => {
      const names = tags.filter((tag) => tag.kind === kind && !query.getAll('tag').includes(tag.name))
      const options = [['', 'Any'], ...names.map((tag) => [tag.name, `${tag.name} (${tag.count})`])]
      return (
        names.length > 0 &&
        field(
          label,
          select(options, '', (value) => value && toggleIn('tag', value, true)),
        )
      )
    }
    fill(
      filters,
      h(
        'div.fields.batch-options',
        field(
          'Household',
          select(
            [
              ['', 'All that I can see'],
              ...households.map((home) => [String(home.id), home.name]),
              ['public', 'Public recipes'],
            ],
            query.get('household') || '',
            (value) => set('household', value),
          ),
        ),
        collections.length > 0 &&
          field(
            'Collection',
            select(
              [['', 'Any'], ...collections.map((one) => [String(one.id), one.name])],
              query.get('collection') || '',
              (value) => set('collection', value),
            ),
          ),
        KINDS.map(tagSelect),
        field(
          'Added since',
          h('input', {
            type: 'date',
            value: query.get('since') || '',
            onchange: (event) => set('since', event.target.value),
          }),
        ),
        h(
          'div.field',
          h('span.label', 'Ingredient'),
          suggestBox({
            placeholder: 'Must have',
            kind: 'ingredient',
            onpick: (value) => toggleIn('with', value, true),
          }),
        ),
      ),
      chosen,
      h(
        'p.help',
        'Any other filter works too: search and filter the ',
        h('a', { href: `/?${query}` }, 'recipe list'),
        ', then press “Back up these”.',
      ),
    )
  }
  drawFilters()

  /* putting back */

  const input = h('input', {
    type: 'file',
    accept: '.zip',
    'aria-label': 'Backup',
    onchange: () => take(input.files[0]),
  })
  const inside = h('div.stack')
  const take = guard(async (file) => {
    if (!file) return
    const bar = h('div.progress', h('i'))
    fill(inside, h('p', { role: 'status' }, `Reading ${file.name}…`), bar)
    const show = (sent) => (bar.firstChild.style.width = `${(100 * sent) / (file.size || 1)}%`)
    try {
      drawInside(await sendFile(file, {}, show, '/api/backup/read'))
    } catch (error) {
      fill(inside, h('p.note.bad', { role: 'alert' }, error.message))
    } finally {
      input.value = ''
    }
  })
  /** Shows what is in an opened backup, with a tick at each part that can be put back. */
  function drawInside(found) {
    const names = Object.keys(found.areas)
    // From a backup of everything somebody mostly wants the recipes, and not the settings of that day
    const wanted = new Set(found.everything ? names.filter((name) => name === 'recipes') : names)
    let replace = false
    const counted = (name) =>
      name === 'settings' ? AREAS[name][0] : `${AREAS[name][0]} (${found.areas[name].toLocaleString()})`
    const made = found.made ? `Made on ${showDay(found.made.slice(0, 10))} by version ${found.version}. ` : ''
    const restore = guard(async () => {
      if (!wanted.size) throw new Error('Choose what to restore.')
      await api('/api/backup/restore', 'POST', { areas: [...wanted], replace })
      go('/settings/tools') // where it shows how far it is
    })
    fill(
      inside,
      !names.length && h('p.note.warn', 'There is nothing in it that can be restored.'),
      names.length > 0 && [
        h(
          'p',
          `${made}${found.pictures ? 'It has the pictures.' : 'It has no pictures. Those of recipes from the web can be fetched again under Tools.'}`,
        ),
        found.everything &&
          h(
            'p.help',
            'This is a full backup. Here you can restore parts of it. Accounts and what others keep private are only restored by the command above.',
          ),
        h(
          'div',
          names.map((name) =>
            checkbox(counted(name), wanted.has(name), (on) => (on ? wanted.add(name) : wanted.delete(name))),
          ),
        ),
        segmented(
          [
            ['', 'Only add what is missing'],
            ['1', 'Also replace what is here now'],
          ],
          '',
          (value) => (replace = Boolean(value)),
          'What to do with what is here already',
        ),
        h(
          'p.help',
          'A recipe that is replaced keeps how it is now under “Earlier versions”. Standard names and settings always become those of the backup.',
        ),
        h('div', h('button.btn.main', { type: 'button', onclick: restore }, 'Restore')),
      ],
    )
  }

  layout(
    root,
    '/settings/backup',
    section(
      'Full backup',
      'Recipes, pictures, accounts, households and settings in one file. The AI key and the passwords for mail are left out.',
      checkbox('With pictures', true, drawWhole),
      h('div', wholeLink),
      h(
        'details',
        h('summary', 'How to restore all of it'),
        h(
          'ol.numbered',
          h('li', 'Stop the site: docker compose stop ladle'),
          h('li', h('span', 'Restore the backup: ', h('code.wrap', command))),
          h('li', 'Start it again: docker compose start ladle'),
        ),
        h(
          'div',
          h('button.btn', { type: 'button', onclick: () => copyText(command) }, icon('copy'), 'Copy the command'),
        ),
      ),
    ),
    section(
      'Partial backup',
      'Only what you choose, for example the recipes of one household, or one cuisine.',
      h(
        'div',
        Object.entries(AREAS).map(([name, [label, help]]) => {
          const box = checkbox(label, areas.has(name), (on) => (on ? areas.add(name) : areas.delete(name), update()))
          return append(h('div'), [box, h('p.help.under-box', help)])
        }),
      ),
      filters,
      checkbox('With pictures', true, (on) => ((withPictures = on), update())),
      summary,
      h('div', partLink),
    ),
    section(
      'Restore from a backup',
      'From either kind of file, while the site is running.',
      h('div.field', h('span.label', 'Choose a backup'), input),
      inside,
    ),
    section(
      'Nightly backups',
      keep
        ? `The last ${plural(keep, 'night')} are kept on the same disk as the site, so save one somewhere else now and then.`
        : 'Switched off, with KEEP_BACKUPS=0.',
      keep > 0 && nightly,
      h(
        'div',
        backups.map((one) =>
          h(
            'div.line',
            h('span.grow', showDay(one.day), h('span.help', showSize(one.size))),
            h('a', { href: `/api/backups/${one.name}`, download: '' }, 'Download'),
          ),
        ),
        beforeRebuild &&
          h(
            'div.line',
            h(
              'span.grow',
              showDay(beforeRebuild.day),
              h('span.help', `${showSize(beforeRebuild.size)}, without pictures. Made before the last full rebuild.`),
            ),
            h('a', { href: `/api/backups/${beforeRebuild.name}`, download: '' }, 'Download'),
          ),
        keep > 0 && !backups.length && h('p.soft', 'None yet. The first one is made within an hour.'),
      ),
    ),
  )
  await update()
}
