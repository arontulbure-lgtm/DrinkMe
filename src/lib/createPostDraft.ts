// Pure helper for CreatePost's "discard draft?" prompt. No React and no react-native, so it runs under node --test.

export interface CreatePostDraft {
  photoUri: string | null;
  drinkName: string;
  description: string;
  location: string;
  rating: number;
  isAlcoholic: boolean;
  category: string | null;
}

// What a new, untouched form starts with (the rating default and the Alcoholic toggle's default).
export interface CreatePostDraftDefaults {
  rating: number;
  isAlcoholic: boolean;
}

// True when leaving would lose something the user did: a photo, any non-blank text, or a changed rating,
// type or category. Whitespace-only text counts as empty, as the submit check trims it too.
export function isDraftDirty(draft: CreatePostDraft, defaults: CreatePostDraftDefaults): boolean {
  return (
    draft.photoUri !== null
    || draft.drinkName.trim() !== ''
    || draft.description.trim() !== ''
    || draft.location.trim() !== ''
    || draft.rating !== defaults.rating
    || draft.isAlcoholic !== defaults.isAlcoholic
    || draft.category !== null
  );
}
