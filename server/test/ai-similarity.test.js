// Near-duplicate recipes (server/ai/similarity.js) and their effect on the slot engine: a recipe too close to one
// already shown in the session, or earlier in the batch, is dropped and its slot regenerated. No server, no model.
import assert from 'node:assert/strict';
import { beforeEach, describe, test } from 'node:test';

import { generateRecipeBatch, resetRecipeSessions } from '../ai/recipeEngine.js';
import { isNearDuplicate, recipeFingerprint } from '../ai/similarity.js';

const ml = (name, amount, abv = 0, extra = {}) => ({ name, amount, unit: 'ml', abv, optional: false, ...extra });
const piece = (name, amount = 1) => ({ name, amount, unit: 'piece', abv: 0, optional: false });
const R = (name, ingredients, extra = {}) => ({
  name, description: 'Fresh.', ingredients, steps: ['Build over ice.'], glass: 'highball', garnish: null,
  method: 'build', isAlcoholic: true, tags: [], language: 'en', estimatedAbv: 0, standardDrinks: 0, aiGenerated: true, ...extra,
});
const near = (a, b) => isNearDuplicate(recipeFingerprint(a), recipeFingerprint(b));

describe('isNearDuplicate: caught', () => {
  test('same ingredients, same method and glass, different name', () => {
    const a = R('Garden G&T', [ml('gin', 40, 40), ml('tonic water', 120)]);
    const b = R('Sapphire Long Drink', [ml('Bombay Sapphire Gin', 25, 40), ml('tonic', 140)], { glass: 'highball glass' });
    assert.equal(near(a, b), true);
  });

  test('same ingredients and a similar name, different method and glass', () => {
    const a = R('Cucumber Gin Cooler', [ml('gin', 40, 40), ml('tonic water', 100), piece('cucumber', 3)]);
    const b = R('Cool Cucumber Gin Cooler', [ml('gin', 30, 40), ml('tonic', 120), piece('cucumber slices', 2)], { method: 'shake', glass: 'coupe' });
    assert.equal(near(a, b), true);
  });

  test('basics, optional ingredients and the garnish do not make two drinks different', () => {
    const a = R('Lime Gin Fizz', [ml('gin', 40, 40), ml('fresh lime juice', 20), ml('soda water', 100)]);
    const b = R('Gin Lime Fizz', [ml('gin', 40, 40), ml('lime juice', 25), ml('club soda', 90), ml('simple syrup', 10),
      piece('ice cubes', 4), ml('orange bitters', 1, 40, { optional: true })], { garnish: 'mint sprig', method: 'shake', glass: 'collins' });
    assert.equal(near(a, b), true);
  });

  test('Romanian names with and without diacritics', () => {
    const a = R('Limonadă cu mentă', [ml('suc de lămâie', 30), ml('apă minerală', 150), piece('frunze de mentă', 6)], { isAlcoholic: false, language: 'ro' });
    const b = R('Limonada clasica cu menta', [ml('lamaie', 25), ml('sifon', 160), piece('menta', 5), ml('zahar', 10)], { isAlcoholic: false, language: 'ro', method: 'muddle', glass: 'pahar inalt' });
    assert.equal(near(a, b), true);
  });

  test('one extra main ingredient on a long list is still a near-duplicate (4 of 5 = 0.8)', () => {
    const base = [ml('white rum', 45, 40), ml('lime juice', 20), piece('mint leaves', 8), ml('soda water', 60)];
    const a = R('Mojito', base, { method: 'muddle' });
    const b = R('Cuban Mojito', [...base, ml('angostura bitters', 2, 40)], { method: 'muddle' });
    assert.equal(near(a, b), true);
  });
});

describe('isNearDuplicate: e2e rc2 H2 (small bar repeats)', () => {
  const M = (name, ingredients, extra) => R(name, ingredients, { isAlcoholic: false, ...extra });
  const cappy = (n = 60) => ml('Cappy Pulpy Piersici', n);
  const highball = M('Pierci Highball', [cappy(), ml('orange juice', 60), ml('soda water', 60), piece('ice', 4), ml('salt', 1)]);
  const sparkle = M('Pierci Sparkle', [ml('orange juice', 60), cappy(), ml('soda water', 60), ml('sugar', 5)], { method: 'stir', glass: 'wine glass' });
  const citrusSip = M('Pierci Citrus Sip', [cappy(80), ml('orange juice', 40), ml('soda water', 80)], { method: 'shake', glass: 'coupe' });
  const refresh = R('Pierci Highball Refresh', [ml('Ursus', 30, 5), ml('orange juice', 60), cappy(), ml('soda water', 40), piece('ice', 4)]);
  const sourSip = R('Pierci Sour Sip', [ml('orange juice', 40), ml('Ursus', 40, 5), ml('soda', 40), cappy(40)], { method: 'shake', glass: 'rocks' });

  test('the same 3+ main ingredients are the same drink, whatever the name, method or glass', () => {
    assert.equal(near(citrusSip, highball), true);
    assert.equal(near(citrusSip, sparkle), true);
    assert.equal(near(sourSip, refresh), true);
  });

  test('a near-copy of a name with half the mains shared is a near-duplicate', () => {
    assert.equal(near(refresh, highball), true);
  });
});

describe('isNearDuplicate: kept apart', () => {
  test('same name words but different ingredients', () => {
    const a = R('Gin Fizz', [ml('gin', 45, 40), ml('lemon juice', 25), ml('soda water', 90)], { method: 'shake' });
    const b = R('Gin Sour', [ml('gin', 45, 40), ml('lemon juice', 25), ml('egg white', 20)], { method: 'shake', glass: 'coupe' });
    assert.equal(near(a, b), false);
  });

  test('a different main ingredient (3 of 4 shared) is a different drink', () => {
    const a = R('Cucumber Gin Cooler', [ml('gin', 40, 40), ml('tonic water', 100), piece('cucumber', 3)]);
    const b = R('Lime Gin Cooler', [ml('gin', 40, 40), ml('tonic water', 100), ml('lime juice', 15)]);
    assert.equal(near(a, b), false);
  });

  test('a product word makes a different ingredient: orange juice is not orange liqueur', () => {
    const a = R('Orange Gin', [ml('gin', 40, 40), ml('orange juice', 100)]);
    const b = R('Orange Gin Highball', [ml('gin', 40, 40), ml('orange liqueur', 15, 25)]);
    assert.equal(near(a, b), false);
  });

  test('same ingredients, different name, method and glass', () => {
    const a = R('Garden G&T', [ml('gin', 40, 40), ml('tonic water', 120)]);
    const b = R('Sapphire Tonic Martini', [ml('gin', 60, 40), ml('tonic water', 20)], { method: 'stir', glass: 'martini' });
    assert.equal(near(a, b), false);
  });

  test('Romanian: a lemonade and a mint cooler with different mains', () => {
    const a = R('Limonadă cu mentă', [ml('suc de lămâie', 30), ml('apă minerală', 150), piece('mentă', 6)], { isAlcoholic: false, language: 'ro' });
    const b = R('Răcoritoare de castraveți', [ml('suc de lămâie', 20), ml('apă tonică', 150), piece('castravete', 3)], { isAlcoholic: false, language: 'ro' });
    assert.equal(near(a, b), false);
  });

  test('a 2-ingredient pair made the same way is a near-duplicate; made another way it is not', () => {
    const a = R('Garden G&T', [ml('gin', 40, 40), ml('tonic water', 120)]);
    assert.equal(near(a, R('Juniper Evening', [ml('gin', 50, 40), ml('tonic', 100)], { glass: 'copa' })), true);
    assert.equal(near(a, R('Sapphire Tonic Martini', [ml('gin', 60, 40), ml('tonic water', 20)], { method: 'stir', glass: 'martini' })), false);
  });

  test('a recipe made only of basics never matches anything', () => {
    const a = R('Sugar Water', [ml('water', 200), ml('sugar', 10)], { isAlcoholic: false });
    assert.equal(near(a, a), false);
  });
});

describe('slot engine: near-duplicates are regenerated', () => {
  beforeEach(() => resetRecipeSessions());

  const INPUTS = [{ name: 'gin' }, { name: 'tonic water' }, { name: 'cucumber' }, { name: 'lime' }];
  const BASICS = ['ice', 'water', 'sugar', 'salt'];
  const GT = R('Garden G&T', [ml('gin', 40, 40), ml('tonic water', 120)]);
  const GT_AGAIN = R('Sapphire Long Drink', [ml('gin', 30, 40), ml('tonic', 140)]);
  const COOLER = R('Cucumber Gin Cooler', [ml('gin', 30, 40), ml('tonic water', 100), piece('cucumber', 2)]);
  const SMASH = R('Lime Gin Smash', [ml('gin', 45, 40), ml('lime juice', 20), ml('simple syrup', 10)], { method: 'shake', glass: 'rocks' });
  const MOCK = R('Cucumber Tonic', [ml('tonic water', 150), piece('cucumber', 3)], { isAlcoholic: false });
  const MOCK_AGAIN = R('Cool Cucumber Tonic', [ml('tonic', 160), piece('cucumber slices', 2)], { isAlcoholic: false });

  const fakeProvider = (regular, mocktail) => {
    const calls = [];
    return {
      calls,
      recipes: async (body) => {
        calls.push(body);
        const next = (body.mocktailsOnly ? mocktail : regular).shift();
        return { recipes: next ? [next] : [] };
      },
    };
  };
  const run = (provider, extra = {}) => {
    const streamed = [];
    return generateRecipeBatch({
      provider, userId: 'sim-user', adult: true, mode: 'smart_bar', language: 'en', inputs: INPUTS, basics: BASICS,
      newSession: true, concurrency: 1, ...extra,
    }, { onRecipe: (r) => streamed.push(r.name) }).then((batch) => ({ ...batch, streamed }));
  };

  test('a near-duplicate inside one batch is dropped and its slot regenerated; the stream still gets 4', async () => {
    const provider = fakeProvider([GT, GT_AGAIN, COOLER, SMASH], [MOCK]);
    const batch = await run(provider);
    assert.deepEqual(batch.streamed.sort(), ['Cucumber Gin Cooler', 'Cucumber Tonic', 'Garden G&T', 'Lime Gin Smash']);
    assert.equal(batch.recipes.length, 4);
    assert.equal(batch.dropped.S12, 1);
    assert.equal(provider.calls.length, 5, 'one extra call for the regenerated slot');
    const retry = provider.calls.find((c, i) => i > 0 && c.excludeNames.includes('Sapphire Long Drink'));
    assert.ok(retry, 'the dropped name is sent to the model as excluded');
  });

  test('a near-duplicate of a recipe shown in an earlier batch is dropped; only near-duplicates means exhausted', async () => {
    await run(fakeProvider([GT, COOLER, SMASH], [MOCK]));
    const provider = fakeProvider([GT_AGAIN, GT_AGAIN, GT_AGAIN, GT_AGAIN, GT_AGAIN, GT_AGAIN], [MOCK_AGAIN, MOCK_AGAIN]);
    const again = await run(provider, { newSession: false });
    assert.ok(['Garden G&T', 'Cucumber Gin Cooler', 'Lime Gin Smash', 'Cucumber Tonic'].every((n) => provider.calls[0].excludeNames.includes(n)));
    assert.deepEqual(again.recipes, []);
    assert.equal(again.exhausted, true);
  });

  test('a new session forgets earlier recipes', async () => {
    await run(fakeProvider([GT, COOLER, SMASH], [MOCK]));
    const fresh = await run(fakeProvider([GT_AGAIN, COOLER, SMASH], [MOCK_AGAIN]));
    assert.equal(fresh.recipes.length, 4);
  });
});
