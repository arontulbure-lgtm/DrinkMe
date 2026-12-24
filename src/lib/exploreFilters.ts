// Pure helper for Explore's category chips. No React and no react-native, so it runs under node --test.
import type { DrinkCategory } from '../types/api';

// 'all' and 'non-alcoholic' are Explore-only chips; every other chip is a post category the server filters on.
export type ExploreFilterId = 'all' | 'non-alcoholic' | DrinkCategory;

export interface DrinkFilterQuery {
  alcoholic?: 'false';
  category?: DrinkCategory;
}

// The GET /api/drinks query params for a chip. Discover, Trending and the drink search all send these, so
// the server filters before ranking and paging: filtering loaded pages on the client would leave Trending
// with fewer than its top items and the search with half-empty pages. Never both params at once: the server
// refuses alcoholic=false together with an alcoholic category.
export function getDrinkFilterQuery(filter: ExploreFilterId): DrinkFilterQuery {
  if (filter === 'all') return {};
  if (filter === 'non-alcoholic') return { alcoholic: 'false' };
  return { category: filter };
}
