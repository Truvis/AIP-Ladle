/**
 * Amounts: showing fractions, scaling, US and metric conversion, and finding times and temperatures in steps.
 *
 * Pure functions with no page access, so they can be tested on their own with `node tests/units.test.mjs`.
 *
 * An ingredient comes from the server already split up:
 *   { qty: 1.5, qty_max: null, unit: "cup", rest: "(360 ml) flour, sifted", original: "1 ½ cups (360 ml) flour, sifted" }
 */

/** Fractions people use when cooking, with the character for each. */
const FRACTIONS = [
  [1 / 8, '⅛'],
  [1 / 4, '¼'],
  [1 / 3, '⅓'],
  [3 / 8, '⅜'],
  [1 / 2, '½'],
  [5 / 8, '⅝'],
  [2 / 3, '⅔'],
  [3 / 4, '¾'],
  [7 / 8, '⅞'],
]

const WRITTEN_OUT = { '½': '1/2', '¼': '1/4', '¾': '3/4', '⅓': '1/3', '⅔': '2/3' }

const METRIC = new Set(['g', 'kg', 'mg', 'ml', 'cl', 'dl', 'l'])

/** How many millilitres one of each volume unit holds. */
const MILLILITRES = {
  tsp: 4.929,
  tbsp: 14.787,
  'fl oz': 29.574,
  cup: 236.59,
  pint: 473.18,
  quart: 946.35,
  gallon: 3785.4,
  ml: 1,
  cl: 10,
  dl: 100,
  l: 1000,
}

/** How many grams one of each weight unit weighs. */
const GRAMS = { g: 1, kg: 1000, mg: 0.001, oz: 28.35, lb: 453.59 }

/** Units that count packages. "(14 oz)" after one of these is the package size and must not be scaled. */
const PACKAGES = new Set(['', 'can', 'jar', 'package', 'bag', 'box', 'bottle', 'carton', 'container'])

/** Units written the same for one and for many. */
const NO_PLURAL = new Set(['tsp', 'tbsp', 'fl oz', 'oz', 'lb', ...METRIC])
const PLURALS = {
  bunch: 'bunches',
  box: 'boxes',
  pinch: 'pinches',
  dash: 'dashes',
  spritz: 'spritzes',
  splash: 'splashes',
  inch: 'inches',
}

/** A number the way a cook would write it: 0.333 is "⅓", 2.5 is "2½". Metric amounts stay in decimals. */
export function showNumber(value, unit = '') {
  if (METRIC.has(unit)) return String(value >= 20 ? Math.round(value) : Math.round(value * 10) / 10 || 0.1)
  if (value >= 20) return String(Math.round(value))
  const whole = Math.floor(value + 1e-6)
  const rest = value - whole
  if (rest < 0.04) return String(whole || (value > 0 ? '⅛' : 0)) // never show "0" for a real, tiny amount
  if (rest > 0.96) return String(whole + 1)
  const [nearest, character] = FRACTIONS.reduce((best, next) =>
    Math.abs(next[0] - rest) < Math.abs(best[0] - rest) ? next : best,
  )
  if (Math.abs(nearest - rest) < 0.045) return `${whole || ''}${character}`
  return String(Math.round(value * 100) / 100)
}

/** An amount with its unit: "1½ cups", "3–4 cloves". Empty when there is no amount. */
export function showAmount(quantity, unit, upTo) {
  if (quantity === null || quantity === undefined) return ''
  const range = upTo ? `–${showNumber(upTo, unit)}` : ''
  let word = unit
  if (unit && !NO_PLURAL.has(unit) && (upTo || quantity) > 1) word = PLURALS[unit] || `${unit}s`
  return `${showNumber(quantity, unit)}${range}${word ? ` ${word}` : ''}`
}

/** A shopping list amount, which can have parts that don't add up: "½ cup + 1 bunch". */
export const showAmounts = (amounts) => amounts.map(({ qty, unit }) => showAmount(qty, unit)).join(' + ')

/**
 * Converts between US and metric. Weights become weights and volumes become volumes; cups are never turned
 * into grams, because that depends on the ingredient. Teaspoons and tablespoons are used everywhere, so they stay.
 * @returns {[number, string]} The new amount and unit, or the same ones if there is nothing to convert.
 */
export function convert(quantity, unit, system) {
  const isMetric = METRIC.has(unit)
  if (system === 'metric' && !isMetric) {
    if (unit in GRAMS) {
      const grams = quantity * GRAMS[unit]
      return grams >= 1000 ? [grams / 1000, 'kg'] : [roundToFive(grams), 'g']
    }
    if (unit in MILLILITRES && unit !== 'tsp' && unit !== 'tbsp') {
      const millilitres = quantity * MILLILITRES[unit]
      return millilitres >= 1000 ? [millilitres / 1000, 'l'] : [roundToFive(millilitres), 'ml']
    }
  }
  if (system === 'us' && isMetric) {
    if (unit in GRAMS) {
      const ounces = (quantity * GRAMS[unit]) / GRAMS.oz
      if (ounces >= 16) return [ounces / 16, 'lb']
      return [ounces >= 3 ? Math.round(ounces * 4) / 4 : ounces, 'oz']
    }
    const millilitres = quantity * MILLILITRES[unit]
    if (millilitres < 14) return [millilitres / MILLILITRES.tsp, 'tsp']
    if (millilitres < 55) return [millilitres / MILLILITRES.tbsp, 'tbsp']
    return [millilitres / MILLILITRES.cup, 'cup']
  }
  return [quantity, unit]
}

/** 236 becomes 235. Small amounts are left alone, where 5 would be a big difference. */
const roundToFive = (value) => (value >= 50 ? Math.round(value / 5) * 5 : value)

/** Reads "1 1/2", "3/4", "1.5", "1,5" or "1½". */
function readNumber(text) {
  text = text.replace(/[½¼¾⅓⅔]/, (character) => ` ${WRITTEN_OUT[character]}`).trim()
  if (/\s/.test(text)) return text.split(/\s+/).reduce((sum, part) => sum + readNumber(part), 0)
  if (text.includes('/')) {
    const [top, bottom] = text.split('/')
    return top / bottom
  }
  return parseFloat(text.replace(',', '.'))
}

/** A second measurement right after the amount: "(120 ml) cream" or "/ 7 oz flour". */
const SECOND_MEASURE =
  /^(\s*[(/]\s*(?:about |approx\.? |~)?)(\d+\s+\d+\/\d+|\d+\/\d+|\d+(?:[.,]\d+)?)(\s*-?\s*)(g|kg|ml|l|oz|ounces?|lbs?|pounds?|grams?|cups?|fl oz|tbsp|tsp)\b/i
const SECOND_MEASURE_WHOLE = /^\s*(\([^)]*\)|\/\s*[\d\s/.,]+\s*[a-z]+)\s*/i

/**
 * An ingredient as it should appear on the page.
 * @param {object} ingredient
 * @param {number} [factor] 2 for twice the servings.
 * @param {'original'|'us'|'metric'} [system]
 * @returns {{amount: string, text: string, hint?: string}} The hint is the amount for these servings, when it stands
 *   somewhere inside the text ("a small wedge of cabbage (about 2 cups)") and the text itself is left as it was written.
 */
export function showIngredient(ingredient, factor = 1, system = 'original') {
  if (ingredient.qty === null || ingredient.qty === undefined) {
    const inside = factor !== 1 && ingredient.alt_qty
    const [quantity, unit] = inside ? convert(ingredient.alt_qty * factor, ingredient.alt_unit, system) : []
    const hint = inside ? `${showAmount(quantity, unit)}${unit ? '' : ` ${shortName(ingredient, quantity)}`}` : ''
    return { amount: '', text: ingredient.original, hint }
  }
  const [quantity, unit] = convert(ingredient.qty * factor, ingredient.unit, system)
  let upTo = null
  if (ingredient.qty_max) {
    const [most, mostUnit] = convert(ingredient.qty_max * factor, ingredient.unit, system)
    if (mostUnit === unit) upTo = most // "12–18 oz" could turn into "12 oz – 1.1 lb"; show the lower end then
  }

  let text = ingredient.rest
  const second = !PACKAGES.has(ingredient.unit) && text.match(SECOND_MEASURE)
  if (second && unit !== ingredient.unit) {
    text = text.replace(SECOND_MEASURE_WHOLE, '') // after converting it would only repeat the amount
  } else if (second && factor !== 1) {
    text = text.replace(SECOND_MEASURE, (_, before, number, gap, word) => {
      const metric = /^(g|ml|kg|l|grams?)$/i.test(word)
      return before + showNumber(readNumber(number) * factor, metric ? 'g' : '') + gap + word
    })
  }
  // "1 tbsp sugar + ½ tsp salt": the second one has an amount of its own
  for (const other of ingredient.more || []) {
    if (other.part !== '+') continue
    const second = showIngredient(other, factor, system)
    text += ` + ${second.amount} ${second.text}`
  }
  return { amount: showAmount(quantity, unit, upTo), text }
}

/** Parts of a cup that there are measuring cups for. */
const CUP_PARTS = [0, 1 / 4, 1 / 3, 1 / 2, 2 / 3, 3 / 4, 1]
const SPOONS = 16 // tablespoons in a cup

/**
 * An amount in cups or spoons the way somebody would measure it: 0.5625 cup is "½ cup + 1 tbsp", 4 tsp is "1 tbsp + 1 tsp".
 * Used for amounts that were worked out, not for those that somebody wrote down.
 */
export function showMeasured(quantity, unit) {
  const cups = unit === 'cup' ? quantity : unit === 'tbsp' ? quantity / SPOONS : unit === 'tsp' ? quantity / 48 : 0
  if (!cups) return showAmount(quantity, unit)
  if (cups < 0.99 / SPOONS) return showAmount(cups * 48, 'tsp')
  const whole = Math.floor(cups + 0.001)
  if (cups > 0.235) {
    const near = CUP_PARTS.map((part) => whole + part).reduce((best, next) =>
      Math.abs(next - cups) < Math.abs(best - cups) ? next : best,
    )
    if (Math.abs(near - cups) / cups <= 0.045) return showAmount(near, 'cup')
    // The largest one below it that leaves whole tablespoons: ⅜ cup is "¼ cup + 2 tbsp", not "⅓ cup + 2 tsp"
    const lower = CUP_PARTS.map((part) => whole + part).filter((next) => next < cups)
    const isEven = (part) => Math.abs((cups - part) * SPOONS - Math.round((cups - part) * SPOONS)) < 0.05
    const below = lower.findLast(isEven) || lower.at(-1)
    if (below) return `${showAmount(below, 'cup')} + ${showMeasured(cups - below, 'cup')}`
  }
  const spoons = cups * SPOONS
  const halves = Math.round(spoons * 2) / 2
  if (Math.abs(halves - spoons) / spoons <= 0.05) return showAmount(halves, 'tbsp')
  const rest = Math.round((spoons - Math.floor(spoons)) * 12) / 4 // to a quarter of a teaspoon
  return rest >= 2.75 // "2 tbsp" and not "1 tbsp + 2¾ tsp"
    ? showAmount(Math.ceil(spoons), 'tbsp')
    : `${showAmount(Math.floor(spoons), 'tbsp')} + ${showAmount(rest, 'tsp')}`
}

/**
 * One part of a substitute, ready to show: "½ cup + 1 tbsp honey".
 * @param {{qty: ?number, unit: string, name: string}} part
 */
export const showPart = (part, factor = 1, system = 'original') => splitPart(part, factor, system).join(' ').trim()

/** The same as two texts: the amount, and what it is. */
export function splitPart(part, factor, system) {
  if (!part.qty) return ['', part.name]
  const [quantity, unit] = convert(part.qty * factor, part.unit, system)
  return [showMeasured(quantity, unit), part.unit ? part.name : shortName(part, quantity)]
}

/** The note of a substitute. An amount between { } goes with the amount of the recipe: "Leave out {3 tbsp} of the liquid." */
export const showNote = (note, factor) =>
  note.replace(/\{([\d\s/.]+)\s*([a-z ]*)\}/g, (_, number, unit) =>
    showMeasured(readNumber(number) * factor, unit.trim()),
  )

/** An oven temperature or a range of them: "400°F", "180 degrees C", "350-375°F". */
const temperature = (letter, name) =>
  new RegExp(
    `(?:(\\d{2,3})\\s*°?\\s*${letter}?(\\s*(?:-|–|to)\\s*))?(?<!\\d)(\\d{2,3})\\s*(?:°\\s*|degrees?\\s*)?(?:${letter}\\b|${name})`,
    'gi',
  )

/** Gives oven temperatures in the chosen system. A step that already gives both is left as it is. */
export function convertTemperatures(text, system) {
  const fahrenheit = temperature('F', 'Fahrenheit')
  const celsius = temperature('C', 'Celsius')
  const hasF = text.search(fahrenheit) >= 0
  const hasC = text.search(celsius) >= 0
  /** Replaces what a pattern finds. `convertOne` turns one number into the other system. */
  const replace = (pattern, convertOne, sign) => {
    const show = (degrees) => Math.round(convertOne(degrees) / 5) * 5
    return text.replace(pattern, (_, low, joiner, high) => `${low ? show(low) + joiner : ''}${show(high)}${sign}`)
  }
  if (system === 'metric' && hasF && !hasC) return replace(fahrenheit, (degrees) => (degrees - 32) / 1.8, '°C')
  if (system === 'us' && hasC && !hasF) return replace(celsius, (degrees) => degrees * 1.8 + 32, '°F')
  return text
}

/* ------------------------------------------------------------------- names */

/** These stay as they are after any number: "2 corn", "10 garlic". The same as UNCOUNTED in app/documents.py. */
const UNCOUNTED =
  /(?:s|sh|ch|corn|fish|garlic|rice|ginger|butter|broth|flour|milk|oil|salt|water|cheese|cream|beef|pork|lamb|salmon|shrimp|sauce|vinegar|honey|wine|bacon|spinach|cilantro|parsley|thyme|sage|dill|mint|basil|oregano|lettuce|celery|okra|puree|paste)$/
/** Names that end in "s" and are no plurals. The same as SINGULAR in app/documents.py. */
const SINGULAR =
  /(?:ss|us|chives|oats|grits|molasses|noodles|brussels|swiss|flakes|greens|sprouts|seeds|nuts|leaves|capers|peas)$/

/** A short name to go after an amount: "2 limes", "1 egg", "1 can tomatoes". */
export function shortName(ingredient, quantity = ingredient.qty) {
  let name = ingredient.food || ingredient.name
  if (ingredient.unit === 'can') name = name.replace(/^canned /, '')
  if (ingredient.unit || !quantity) return name
  if (quantity <= 1) {
    if (!name.endsWith('s') || SINGULAR.test(name)) return name
    if (/(potato|tomato|mango|chili)es$/.test(name)) return name.slice(0, -2)
    return /[^aeiou]ies$/.test(name) && !/(cook|brown|smooth|chil|vegg)ies$/.test(name)
      ? name.replace(/ies$/, 'y')
      : name.slice(0, -1)
  }
  if (UNCOUNTED.test(name)) return name
  if (/(potato|tomato|mango)$/.test(name)) return `${name}es`
  if (/[^aeiou]y$/.test(name)) return name.replace(/y$/, 'ies') // cherries, but turkeys
  return /(leaf|loaf)$/.test(name) ? name.replace(/f$/, 'ves') : `${name}s`
}

/* ------------------------------------------------------------------ timers */

/** "2", "1.5", "1 1/2", "1/2", "½" or "1½". */
const COUNT = '(?:\\d+\\s+)?\\d+/\\d+|\\d*[½¼¾⅓⅔]|\\d+(?:[.,]\\d+)?'
const DURATION = new RegExp(
  // not in the middle of another number; an optional end of a range; and minutes that go with the hours
  `(?<![\\d/.,])(${COUNT})(?:\\s*(?:-|–|to|or)\\s*(?:${COUNT}))?[\\s-]*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\\b` +
    `(?:\\s*(?:and\\s*)?(\\d+)\\s*(?:minutes?|mins?)\\b)?`,
  'gi',
)
const SECONDS = { h: 3600, m: 60, s: 1 }

/**
 * Splits a step into plain text and lengths of time that can start a timer.
 *
 *   splitTimes('Bake for 25 minutes.') gives ['Bake for ', { label: '25 minutes', seconds: 1500 }, '.']
 *
 * For a range such as "5 to 10 minutes" the timer uses the shorter time, so the cook looks early rather than late.
 */
export function splitTimes(text) {
  const parts = []
  let position = 0
  for (const match of text.matchAll(DURATION)) {
    const [label, count, unit, extraMinutes] = match
    const isHours = unit[0].toLowerCase() === 'h'
    if (extraMinutes && !isHours) continue // "10 minutes 5 minutes" isn't one length of time
    const seconds = Math.round(
      readNumber(count) * SECONDS[unit[0].toLowerCase()] + (extraMinutes ? extraMinutes * 60 : 0),
    )
    if (!seconds) continue
    parts.push(text.slice(position, match.index), { label, seconds })
    position = match.index + label.length
  }
  parts.push(text.slice(position))
  return parts
}
