import assert from 'node:assert/strict';
import { test } from 'node:test';

import { getDrinkFilterQuery } from '../exploreFilters.ts';

test('All sends no filter', () => {
  assert.deepEqual(getDrinkFilterQuery('all'), {});
});

test('Non-alcoholic sends alcoholic=false only', () => {
  assert.deepEqual(getDrinkFilterQuery('non-alcoholic'), { alcoholic: 'false' });
});

test('every category chip sends its category only, never alcoholic=false', () => {
  const categories = ['cocktail', 'wine', 'beer', 'spirits', 'mocktail', 'coffee', 'tea', 'other'] as const;
  for (const category of categories) {
    assert.deepEqual(getDrinkFilterQuery(category), { category }, category);
  }
});
