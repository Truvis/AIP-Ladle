/** /duplicates: recipes in the library that look like the same one, side by side, to keep the best of. */
import { api } from '../api.js'
import { fill, h, icon } from '../dom.js'
import { dayOf, plural, showDay } from '../format.js'
import { reload } from '../router.js'
import { confirmAction, guard, picture, rating, toast } from '../widgets.js'

/** Draws the groups. Deleting one, or keeping all, asks the server for the groups again. */
export default async function duplicatesPage(root) {
  const { groups } = await api('/api/duplicates')

  const remove = (recipe) =>
    guard(async () => {
      const text = `“${recipe.title}” from ${recipe.source_name || recipe.owner} will be removed for everyone.`
      if (!(await confirmAction('Delete this one?', text, 'Delete'))) return
      await api(`/api/recipes/${recipe.id}`, 'DELETE')
      toast('Deleted')
      reload()
    })
  const keepAll = (group) =>
    guard(async () => {
      await api('/api/duplicates/different', 'POST', { ids: group.map((recipe) => recipe.id) })
      toast("Kept. These won't be shown together again.")
      reload()
    })

  const card = (recipe) =>
    h(
      'article.twin',
      picture(recipe),
      h(
        'div.stack.tight.grow',
        h('h3', h('a', { href: `/recipe/${recipe.id}` }, recipe.title)),
        h('p.help', `${plural(recipe.ingredients, 'ingredient')}, ${plural(recipe.steps, 'step')}`),
        h(
          'p.help',
          `Added ${showDay(dayOf(recipe.created_at))} by ${recipe.owner}${recipe.source_name ? `, from ${recipe.source_name}` : ''}`,
        ),
        h(
          'p.help',
          recipe.times_made > 0 && `Made ${plural(recipe.times_made, 'time')}. `,
          recipe.favorite && 'A favorite of yours. ',
          recipe.rating && rating(recipe.rating),
        ),
        recipe.can_decide &&
          h('div', h('button.link.bad', { type: 'button', onclick: remove(recipe) }, 'Delete this one')),
      ),
    )
  const group = (recipes) =>
    h(
      'section.twins',
      h('div.twin-row', recipes.map(card)),
      h('div', h('button.btn.slim', { type: 'button', onclick: keepAll(recipes) }, 'Keep all, they’re different')),
    )

  fill(
    root,
    h('div.page-head', h('h1', 'Duplicates')),
    groups.length
      ? h(
          'div.stack.loose',
          h('p.soft', 'These come from the same page, or have nearly the same name and ingredients.'),
          groups.map(group),
        )
      : h('div.empty', icon('check'), h('h2', 'No duplicates'), h('p', 'Every recipe you can see is there once.')),
  )
}
