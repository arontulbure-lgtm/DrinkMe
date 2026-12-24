// Loaded with `node --import` by `npm run test:client`. The root package.json says "type": "commonjs" (for
// babel.config.js, metro.config.js and friends), so Node would read the app's .ts files as CommonJS and fail
// on their import/export. This hook loads every .ts file under src/ as an ES module with its types stripped.
import { register } from 'node:module';

register('./hooks.mjs', import.meta.url);
