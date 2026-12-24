import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isDraftDirty, type CreatePostDraft } from '../createPostDraft.ts';

const DEFAULTS = { rating: 5, isAlcoholic: true };
const EMPTY: CreatePostDraft = {
  photoUri: null,
  drinkName: '',
  description: '',
  location: '',
  rating: 5,
  isAlcoholic: true,
  category: null,
};

test('an untouched form is not dirty', () => {
  assert.equal(isDraftDirty(EMPTY, DEFAULTS), false);
});

test('whitespace-only text is not dirty', () => {
  assert.equal(isDraftDirty({ ...EMPTY, drinkName: '   ', description: '\n', location: ' ' }, DEFAULTS), false);
});

test('each changed field makes the draft dirty', () => {
  const changes: [string, Partial<CreatePostDraft>][] = [
    ['photo', { photoUri: 'file:///photo.jpg' }],
    ['name', { drinkName: 'Negroni' }],
    ['description', { description: 'Bitter' }],
    ['location', { location: 'Cluj' }],
    ['rating', { rating: 3 }],
    ['type', { isAlcoholic: false }],
    ['category', { category: 'wine' }],
  ];
  for (const [label, change] of changes) {
    assert.equal(isDraftDirty({ ...EMPTY, ...change }, DEFAULTS), true, label);
  }
});

test('the defaults decide the type: a user under the age gate starts non-alcoholic', () => {
  const youngDefaults = { rating: 5, isAlcoholic: false };
  assert.equal(isDraftDirty({ ...EMPTY, isAlcoholic: false }, youngDefaults), false);
  assert.equal(isDraftDirty({ ...EMPTY, isAlcoholic: true }, youngDefaults), true);
});

test('a form reset after a successful post is clean again', () => {
  const filled: CreatePostDraft = {
    photoUri: 'file:///photo.jpg', drinkName: 'Negroni', description: 'Bitter', location: 'Cluj',
    rating: 4, isAlcoholic: true, category: 'cocktail',
  };
  assert.equal(isDraftDirty(filled, DEFAULTS), true);
  assert.equal(isDraftDirty({ ...EMPTY }, DEFAULTS), false);
});
