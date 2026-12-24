// Near-duplicate recipes: two recipes are "the same drink under another name" when their main ingredients match and
// either their names overlap or they are made the same way in the same glass. Pure and deterministic.
//
//   near-duplicate = mainJaccard >= 0.8 AND (nameJaccard >= 0.5 OR (same method AND same glass))
//
// - Main ingredients: not optional, not a basic (ice, water, sugar, salt and their aliases, en + ro); the garnish is a
//   separate field and never counts. Ingredient names are compared by key words (recipeSafety's keyWords: accents and
//   filler like "fresh"/"juice"/"slices" removed, "tonic water" = "tonic", "club soda" = "soda", light stemming).
//   Two ingredients are the same when one's key words contain the other's and the extra words are not another product:
//   "gin" = "Bombay Sapphire Gin", but "orange" != "orange liqueur".
// - 0.8 on main ingredients means the same set (2/2, 3/3, 4/4) or one extra on a list of 4+ (4 of 5). Sharing 3 of 4
//   (0.6) is a different drink.
// - Name tokens drop only articles/connectors and generic words ("classic", "cocktail", "drink"). Style words such as
//   fizz, sour, spritz, mule, cooler and highball are kept: they name different drink families, and keeping them can
//   only make a name match rarer, never a different drink look the same.
import { isAllowedIngredient, keyWords, PRODUCT_STEMS } from './recipeSafety.js';
import { foldText } from './taxonomy.js';

export const MAIN_JACCARD_MIN = 0.8;
export const NAME_JACCARD_MIN = 0.5;

const BASICS = ['ice', 'water', 'sugar', 'salt', 'gheata', 'apa', 'zahar', 'sare',
  'simple syrup', 'sugar syrup', 'sirop simplu', 'sirop de zahar', 'ice cubes', 'crushed ice', 'cuburi de gheata', 'gheata pisata'];
const NAME_STOP = new Set([
  'the', 'a', 'an', 'of', 'and', 'with', 'in', 'on', 'my', 'classic', 'signature', 'house', 'special', 'original', 'style',
  'cocktail', 'mocktail', 'drink', 'de', 'cu', 'si', 'la', 'din', 'al', 'clasic', 'clasica', 'cocteil', 'coctail', 'bautura',
]);
const GLASS_STOP = new Set(['glass', 'pahar', 'de', 'a', 'an', 'the']);

const nameTokens = (name) => new Set(foldText(name).split(' ').filter((w) => w && !NAME_STOP.has(w)));
const glassKey = (glass) => foldText(glass).split(' ').filter((w) => w && !GLASS_STOP.has(w)).join(' ');

const jaccard = (matched, sizeA, sizeB) => (sizeA + sizeB - matched > 0 ? matched / (sizeA + sizeB - matched) : 0);

const sameIngredient = (a, b) => {
  const [small, large] = a.length <= b.length ? [a, b] : [b, a];
  if (!small.every((w) => large.includes(w))) return false;
  return large.filter((w) => !small.includes(w)).every((w) => !PRODUCT_STEMS.has(w));
};

/** What the comparison needs from a validated recipe. */
export const recipeFingerprint = (recipe) => ({
  name: nameTokens(recipe.name),
  mains: recipe.ingredients
    .filter((i) => !i.optional && !isAllowedIngredient(i.name, BASICS))
    .map((i) => keyWords(i.name))
    .filter((words) => words.length > 0),
  method: recipe.method,
  glass: glassKey(recipe.glass),
});

/** True when fingerprints a and b describe the same drink (see the rule at the top). */
export const isNearDuplicate = (a, b) => {
  const used = new Set();
  let matched = 0;
  for (const ingredient of a.mains) {
    const j = b.mains.findIndex((other, k) => !used.has(k) && sameIngredient(ingredient, other));
    if (j >= 0) { used.add(j); matched++; }
  }
  if (jaccard(matched, a.mains.length, b.mains.length) < MAIN_JACCARD_MIN) return false;
  const sharedNames = [...a.name].filter((w) => b.name.has(w)).length;
  if (jaccard(sharedNames, a.name.size, b.name.size) >= NAME_JACCARD_MIN) return true;
  return a.method === b.method && a.glass !== '' && a.glass === b.glass;
};
