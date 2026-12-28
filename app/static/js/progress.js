/**
 * Remembers how far someone is with a recipe: which ingredients are out on the counter and which steps are done.
 * Kept in this browser for each recipe, so a reload or a locked phone doesn't lose it. Shared by the recipe page
 * and the cooking view.
 */
import { saved } from './api.js'

const FORGET_AFTER = 18 * 3600 * 1000 // milliseconds. Tomorrow's cooking starts with a clean list.

/**
 * @param {number} recipeId
 * @returns {{has: Function, set: Function, count: Function, clear: Function}}
 */
export function progressOf(recipeId) {
  const key = `checks-recipe-${recipeId}`
  const stored = saved.get(key, null)
  const isFresh = stored && Date.now() - stored.changed < FORGET_AFTER
  const done = {
    ingredients: new Set(isFresh ? stored.ingredients : []),
    steps: new Set(isFresh ? stored.steps : []),
  }
  const save = () => saved.set(key, { ingredients: [...done.ingredients], steps: [...done.steps], changed: Date.now() })

  return {
    /** Whether something is checked off. @param {'ingredients'|'steps'} kind @param {number} index Its place in the recipe. */
    has: (kind, index) => done[kind].has(index),
    /** Checks something off, or back on. */
    set(kind, index, on) {
      if (on) done[kind].add(index)
      else done[kind].delete(index)
      save()
    },
    /** How many are checked off. */
    count: (kind) => done[kind].size,
    /** Starts again. */
    clear() {
      done.ingredients.clear()
      done.steps.clear()
      save()
    },
  }
}
