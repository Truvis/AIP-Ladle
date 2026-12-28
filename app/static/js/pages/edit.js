/**
 * The recipe form. Used for a new recipe, for changing one, and for checking an import before it is saved.
 *
 * Ingredients and steps are typed as plain text, one per line, because that is quicker than filling in a row
 * of boxes for each. A line ending in a colon starts a group ("For the sauce:").
 */
import { nameList, VISIBILITIES } from '../actions.js'
import { api, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { plural } from '../format.js'
import { go, guardLeaving } from '../router.js'
import { chip, confirmAction, field, guard, picture, segmented, toast } from '../widgets.js'

/** Rows with a section and text, back to the text shown in the form. */
export function rowsToText(rows, separator) {
  let section = ''
  const lines = []
  for (const row of rows) {
    if ((row.section || '') !== section) {
      section = row.section || ''
      if (section) lines.push(`${section}:`)
    }
    lines.push(row.text ?? row.original)
  }
  return lines.join(separator)
}

/** The method as typed, to steps. Leading numbers are dropped, because steps are numbered when shown. */
export function textToSteps(text) {
  let section = ''
  const steps = []
  for (const line of text.split(/\n+/).map((part) => part.trim())) {
    if (!line) continue
    if (/^[^.!?]{1,60}:$/.test(line)) section = line.slice(0, -1)
    else steps.push({ section, text: line.replace(/^(?:step\s*)?\d{1,2}\s*[.):]\s+/i, '') })
  }
  return steps
}

/**
 * Builds the form.
 *
 * @param {object} recipe What to start from. Empty for a new recipe. `auto_tags` are tags that come from the
 *   ingredients, `hidden_tags` are those a person took off, and `unsaved` marks an import nobody has saved yet.
 * @param {object} options
 * @param {(data: object) => Promise<{id: number, notes?: string[]}>} options.onsave
 * @param {string} [options.saveLabel]
 */
export function recipeForm(recipe, { onsave, saveLabel = 'Save recipe' }) {
  let changed = Boolean(recipe.unsaved)
  const touch = () => (changed = true)

  /* plain fields */

  const input = (name, attributes = {}) =>
    h('input', { name, value: recipe[name] ?? '', oninput: touch, ...attributes })
  const area = (name, attributes = {}) =>
    h('textarea', { name, value: recipe[name] ?? '', oninput: touch, ...attributes })
  const minutes = (name) => input(name, { inputmode: 'numeric', placeholder: 'min' })

  const title = input('title', { required: true, maxlength: 200, placeholder: 'Chicken tacos' })
  const description = area('description', { class: 'short' })
  const notes = area('notes', { class: 'short' })
  const simple = {
    servings: input('servings', { inputmode: 'decimal' }),
    yield_text: input('yield_text', { placeholder: '24 cookies' }),
    prep_min: minutes('prep_min'),
    cook_min: minutes('cook_min'),
    total_min: minutes('total_min'),
    source_url: input('source_url', { type: 'url', placeholder: 'https://' }),
    author: input('author'),
  }
  const ingredients = h('textarea.tall', {
    name: 'ingredients',
    value: rowsToText(recipe.ingredients || [], '\n'),
    placeholder: '1 lb chicken thighs\n1/2 cup cilantro, chopped\n\nFor the sauce:\n2 tbsp soy sauce',
    oninput: () => (touch(), recognize()),
  })
  const steps = h('textarea.tall', {
    name: 'steps',
    value: rowsToText(recipe.steps || [], '\n\n'),
    placeholder: 'Season the chicken.\n\nCook for 6 minutes on each side.',
    oninput: touch,
  })

  /* tags */

  const automatic = recipe.auto_tags || []
  const tags = (recipe.tags || []).map((tag) => tag.name ?? tag).filter((name) => !automatic.includes(name))
  let hidden = [...(recipe.hidden_tags || [])]
  let found = [] // tags from the ingredients as they are typed now
  const foundBox = h('div.stack.tight')

  function drawFound() {
    const hide = (name) => () => ((hidden = [...hidden, name]), touch(), drawFound())
    const restore = (name) => () => ((hidden = hidden.filter((other) => other !== name)), touch(), drawFound())
    const kept = found.filter((name) => !hidden.includes(name))
    const left = found.filter((name) => hidden.includes(name))
    fill(
      foundBox,
      found.length > 0 && h('p.help', 'From the ingredients'),
      h(
        'div.chips',
        kept.map((name) => chip(name, { kind: 'plain', onremove: hide(name) })),
      ),
      left.length > 0 &&
        h(
          'p.help',
          'Left out: ',
          left.map((name) => h('button.link', { type: 'button', onclick: restore(name) }, name)),
        ),
    )
  }

  /* recognizing ingredients while typing */

  const recognized = h('details.recognized', { hidden: true })
  let typing
  let request = 0
  function recognize() {
    clearTimeout(typing)
    typing = setTimeout(
      guard(async () => {
        const mine = ++request
        const { items } = await api('/api/parse', 'POST', { lines: ingredients.value.split('\n') })
        if (mine !== request) return
        found = [...new Set(items.map((item) => item.tag).filter(Boolean))]
        drawFound()
        const unknown = items.filter((item) => !item.food)
        const summary = unknown.length
          ? `${unknown.length} of ${items.length} not recognized`
          : `${plural(items.length, 'ingredient')} recognized`
        const row = (item) =>
          h(
            'li',
            h('span.grow', item.original),
            item.food ? h('span.chip.plain', item.food) : h('span.soft', 'not recognized'),
          )
        recognized.hidden = !items.length
        fill(
          recognized,
          h('summary', summary),
          h(
            'p.help',
            'These standard names are used for tags, search and shopping lists. Unrecognized ones are kept as typed.',
          ),
          h('ul', items.map(row)),
        )
      }),
      350,
    )
  }

  /* pictures */

  const images = [...(recipe.images || [])]
  const offered = [...(recipe.more_images || [])] // other photos found on the page an import came from
  const shots = h('div.shots')
  const offers = h('div.stack.tight')
  const chooser = h('input', {
    type: 'file',
    accept: 'image/*',
    multiple: true,
    hidden: true,
    onchange: () => {
      upload([...chooser.files])
      chooser.value = '' // so the same file can be chosen again
    },
  })
  const upload = guard(async (files) => {
    const pictures = files.filter((file) => file.type.startsWith('image/'))
    if (!pictures.length) return
    const form = new FormData()
    for (const file of pictures) form.append('file', file)
    const answer = await api('/api/images', 'POST', form)
    images.push(...answer.ids)
    touch()
    drawShots()
  })
  function drawShots() {
    const makeMain = (id) => () => (images.splice(images.indexOf(id), 1), images.unshift(id), touch(), drawShots())
    const remove = (id) => () => {
      images.splice(images.indexOf(id), 1)
      if (recipe.more_images) offered.push(id) // still there to change your mind, until the import is saved
      touch()
      drawShots()
    }
    const shot = (id, index) =>
      h(
        'div.shot',
        picture({ image: id }),
        h(
          'div.row.between',
          index === 0
            ? h('span.help', 'Main picture')
            : h('button.link', { type: 'button', onclick: makeMain(id) }, 'Make main'),
          h('button.link', { type: 'button', onclick: remove(id) }, 'Remove'),
        ),
      )
    fill(shots, images.map(shot))

    const take = (id) => () => (offered.splice(offered.indexOf(id), 1), images.push(id), touch(), drawShots())
    const offer = (id, index) =>
      h(
        'button.offer',
        {
          type: 'button',
          'aria-label': `Add photo ${index + 1} from the page`,
          title: 'Add this photo',
          onclick: take(id),
        },
        picture({ image: id }),
        icon('plus'),
      )
    fill(
      offers,
      offered.length > 0 && [
        h('p.help', 'Also on the page. Press the ones you want to keep.'),
        h('div.offers', offered.map(offer)),
      ],
    )
  }
  const dropZone = h(
    'div.drop-zone',
    {
      ondragover: (event) => (event.preventDefault(), dropZone.classList.add('over')),
      ondragleave: () => dropZone.classList.remove('over'),
      ondrop: (event) => {
        event.preventDefault()
        dropZone.classList.remove('over')
        upload([...event.dataTransfer.files])
      },
    },
    shots,
    h('button.btn', { type: 'button', onclick: () => chooser.click() }, icon('camera'), 'Add pictures'),
    h('span.help.wide-only', 'or drop them here'),
    chooser,
  )

  /* saving */

  let visibility = recipe.visibility || state.user.prefs.visibility || 'public'
  const release = guardLeaving(() => changed)
  const saveButton = h('button.btn.main', saveLabel)
  const save = guard(async (event) => {
    event.preventDefault()
    saveButton.disabled = true // so a second press can't save it twice
    try {
      const values = Object.fromEntries(Object.entries(simple).map(([name, box]) => [name, box.value.trim()]))
      const answer = await onsave({
        ...values,
        title: title.value,
        description: description.value,
        notes: notes.value,
        ingredients: ingredients.value.split('\n'),
        steps: textToSteps(steps.value),
        tags,
        hidden_tags: hidden,
        images,
        visibility,
        nutrition: recipe.nutrition || {},
        source_name: recipe.source_name || '',
        published: recipe.published || '',
        ...(recipe.details && { details: recipe.details }),
      })
      if (!answer) return // the person decided not to
      release()
      if (answer.notes?.length) toast(answer.notes.join(' '))
      go(`/recipe/${answer.id}`)
    } finally {
      saveButton.disabled = false
    }
  })
  const cancel = () => (history.length > 1 ? history.back() : go('/'))

  drawShots()
  drawFound()
  if (ingredients.value) recognize()

  return h(
    'form.editor',
    { onsubmit: save },
    h(
      'div.stack.loose',
      field('Name', title),
      field('Description', description),
      h(
        'div.stack.tight',
        field('Ingredients', ingredients, 'One on each line. End a line with a colon to start a group.'),
        recognized,
      ),
      field('Method', steps, 'Leave a blank line between steps. End a line with a colon to start a group.'),
      field('Notes', notes),
    ),
    h(
      'aside.stack.loose',
      h('div.field', h('span.label', 'Pictures'), dropZone, offers),
      h('div.fields', field('Prep', simple.prep_min), field('Cook', simple.cook_min), field('Total', simple.total_min)),
      h('div.fields', field('Servings', simple.servings), field('Makes', simple.yield_text)),
      h(
        'div.field',
        h('span.label', 'Tags'),
        nameList(tags, { onchange: touch, placeholder: 'Dinner, Mexican, slow cooker' }),
        foundBox,
      ),
      h(
        'div.field',
        h('span.label', 'Who can see it'),
        segmented(VISIBILITIES, visibility, (value) => ((visibility = value), touch()), 'Who can see it'),
      ),
      field('Source link', simple.source_url),
      field('Author', simple.author),
    ),
    h('div.save-bar', h('button.btn', { type: 'button', onclick: cancel }, 'Cancel'), saveButton),
  )
}

/** /new */
export async function newRecipePage(root) {
  /** Asks before saving something that looks like a recipe that is already here. */
  const onsave = async (data) => {
    const { duplicate } = await api('/api/duplicates/check', 'POST', data)
    const text = `“${duplicate?.title}” is already here, with the same name or mostly the same ingredients.`
    if (duplicate && !(await confirmAction('You may already have this', text, 'Save anyway', false))) return null
    return api('/api/recipes', 'POST', data)
  }
  const form = recipeForm({}, { onsave })
  fill(
    root,
    h('div.page-head', h('h1', 'New recipe'), h('a.btn', { href: '/import' }, icon('link'), 'Add from a link')),
    form,
  )
}

/** /recipe/:id/edit */
export async function editRecipePage(root, params, id) {
  const recipe = await api(`/api/recipes/${id}`)
  if (!recipe.can_edit)
    throw new Error(
      'Only the person who added this recipe can change it. You can make your own version from the recipe’s menu.',
    )
  const fromIngredients = [...new Set(recipe.ingredients.map((ingredient) => ingredient.tag).filter(Boolean))]
  const shown = recipe.tags.map((tag) => tag.name)
  const start = {
    ...recipe,
    auto_tags: fromIngredients,
    hidden_tags: fromIngredients.filter((name) => !shown.includes(name)),
  }
  const form = recipeForm(start, {
    onsave: (data) => api(`/api/recipes/${id}`, 'PUT', data),
    saveLabel: 'Save changes',
  })
  fill(root, h('div.page-head', h('h1', 'Edit recipe')), form)
}
