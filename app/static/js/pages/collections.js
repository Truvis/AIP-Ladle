/** Collections: groups of recipes, such as holiday baking. */
import { api, state } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { plural } from '../format.js'
import { go, reload } from '../router.js'
import { download, emailRecipes } from '../share.js'
import { chooseRecipes } from '../actions.js'
import { confirmAction, dialog, field, guard, menu, menuItem, segmented, toast } from '../widgets.js'
import { drawSelectionBar, recipeCard, selectButton } from './browse.js'

/**
 * Asks for a collection's name, description and visibility. Resolves to its id once saved.
 * @param {object} [collection] The one to change. Without an id a new one is made.
 * @param {number[]} [recipes] Ids of recipes to put in a new one.
 */
function editCollection(collection = {}, recipes = []) {
  let visibility = collection.visibility || 'private'
  const name = h('input', { value: collection.name || '', placeholder: 'Sunday dinners' })
  const description = h('textarea.short', { value: collection.description || '' })
  const choices = [
    ['private', 'Only me'],
    ['public', 'Everyone'],
  ]
  /** Enter in the name saves, like the button. */
  const onEnter = (save) =>
    name.addEventListener('keydown', (event) => event.key === 'Enter' && (event.preventDefault(), save()))
  return dialog(
    collection.id ? 'Change collection' : 'New collection',
    () => [
      recipes.length > 0 && h('p.soft', `The ${plural(recipes.length, 'recipe')} you selected will be in it.`),
      field('Name', name),
      field('Description', description),
      h(
        'div.field',
        h('span.label', 'Who can see it'),
        segmented(choices, visibility, (value) => (visibility = value), 'Who can see it'),
      ),
    ],
    (close) => {
      const save = guard(async () => {
        const values = { name: name.value, description: description.value, visibility }
        if (collection.id) await api(`/api/collections/${collection.id}`, 'PATCH', values)
        close(collection.id || (await api('/api/collections', 'POST', { ...values, add: recipes })).id)
      })
      onEnter(save)
      return h('button.btn.main', { type: 'button', onclick: save }, collection.id ? 'Save' : 'Create collection')
    },
  )
}

/** /collections */
export default async function collectionsPage(root) {
  const { collections } = await api('/api/collections')
  const create = guard(async () => {
    const id = await editCollection({}, [...state.selected.keys()])
    if (!id) return
    state.selected.clear() // they are in it now
    go(`/collections/${id}`)
  })
  const card = (collection) => {
    const photo = (index) => {
      const id = collection.images[index]
      return id ? h('img', { src: `/img/${id}/card`, alt: '', loading: 'lazy' }) : h('span')
    }
    const owner = collection.mine
      ? collection.visibility === 'private'
        ? '. Only you'
        : ''
      : `. By ${collection.owner}`
    return h(
      'a.collection',
      { href: `/collections/${collection.id}` },
      h(
        'div.mosaic',
        { class: collection.images.length ? '' : 'empty' },
        collection.images.length ? [0, 1, 2].map(photo) : icon('book'),
      ),
      h('h3', collection.name),
      h('p.facts', plural(collection.count, 'recipe'), owner),
    )
  }
  const empty = h(
    'div.empty',
    icon('book'),
    h('h2', 'No collections yet'),
    h('p', 'Group recipes you like to keep together, such as holiday baking or quick lunches.'),
  )
  fill(
    root,
    h(
      'div.page-head',
      h('h1', 'Collections'),
      state.user && h('button.btn.main', { type: 'button', onclick: create }, icon('plus'), 'New collection'),
    ),
    collections.length ? h('div.grid.large', collections.map(card)) : empty,
  )
}

/** /collections/:id */
export async function collectionPage(root, params, id) {
  const { collections } = await api('/api/collections')
  const collection = collections.find((other) => other.id === Number(id))
  if (!collection) throw new Error("That collection doesn't exist, or it's private.")
  const recipes = []
  for (let total = 1; recipes.length < total;) {
    const part = await api(`/api/recipes?collection=${id}&limit=200&sort=title&offset=${recipes.length}`)
    recipes.push(...part.recipes)
    total = part.recipes.length ? part.total : 0 // nothing more, even if the count says otherwise
  }

  const addRecipes = guard(async () => {
    const there = new Set(recipes.map((recipe) => recipe.id))
    const ids = await chooseRecipes(`Add to ${collection.name}`, 'Add', there)
    if (!ids?.length) return
    await api(`/api/collections/${id}`, 'PATCH', { add: ids })
    toast(`${plural(ids.length, 'recipe')} added`)
    reload()
  })
  const addButton = (style = '') =>
    collection.mine &&
    h('button.btn', { type: 'button', class: style, onclick: addRecipes }, icon('plus'), 'Add recipes')
  const removeSelected = guard(async () => {
    await api(`/api/collections/${id}`, 'PATCH', { remove: [...state.selected.keys()] })
    state.selected.clear()
    toast('Removed from the collection')
    reload()
  })
  const removeCollection = guard(async () => {
    if (!(await confirmAction('Delete this collection?', 'The recipes in it are kept.', 'Delete'))) return
    await api(`/api/collections/${id}`, 'DELETE')
    go('/collections')
  })
  const actions = () => [
    recipes.length > 0 &&
      menuItem('download', 'Download as a book', () =>
        download('Download this collection', { collection: collection.id, title: collection.name }),
      ),
    recipes.length > 0 &&
      recipes.length <= 50 &&
      (state.site.mail || state.user.admin) &&
      menuItem(
        'mail',
        'Email',
        guard(() => emailRecipes(recipes.map((recipe) => recipe.id))),
      ),
    collection.mine &&
      menuItem(
        'edit',
        'Change',
        guard(async () => (await editCollection(collection)) && reload()),
      ),
    collection.mine && state.selected.size > 0 && menuItem('x', 'Remove selected recipes', removeSelected),
    collection.mine && menuItem('trash', 'Delete', removeCollection, true),
  ]
  const empty = h(
    'div.empty',
    icon('book'),
    h('p', collection.mine ? 'No recipes here yet.' : 'There are no recipes in this collection that you can see.'),
    addButton('main'),
  )
  const drawBar = () => drawSelectionBar(reload)
  fill(
    root,
    h(
      'div.page-head',
      h('div', h('h1', collection.name), collection.description && h('p.soft', collection.description)),
      h(
        'div.row',
        recipes.length > 0 && addButton(),
        state.user && recipes.length > 0 && selectButton(reload),
        state.user && menu(actions),
      ),
    ),
    recipes.length
      ? h(
          'div.grid',
          recipes.map((recipe) => recipeCard(recipe, drawBar)),
        )
      : empty,
  )
  drawBar()
  return () => {
    document.body.classList.remove('selecting')
    fill(document.getElementById('selection'))
  }
}
